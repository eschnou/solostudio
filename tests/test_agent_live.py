"""Live checks of the assistant against the running local model (opt-in):

    SOLOSTUDIO_LIVE_LLM=1 uv run pytest tests/test_agent_live.py -v

They check mechanical guarantees, not taste: the first draft fills every field with
durations on target, edits are minimal, studio actions are queued, look_at sees images.
Set SOLOSTUDIO_LIVE_STILL=/path/to/image.png to choose the image look_at is tested with.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

import pytest

from solostudio.agent import chat
from solostudio.agent.testing import FakeStudio
from solostudio.config import load_settings

pytestmark = pytest.mark.skipif(not os.environ.get("SOLOSTUDIO_LIVE_LLM"), reason="set SOLOSTUDIO_LIVE_LLM=1")

BRIEF = {"idea": "A lighthouse keeper discovers the light has gone out during a storm", "duration_s": 30,
         "aspect": "16:9", "style": "cinematic", "mood": "moody"}
STILL = Path(os.environ["SOLOSTUDIO_LIVE_STILL"]) if os.environ.get("SOLOSTUDIO_LIVE_STILL") else None


def run(studio: FakeStudio, message: str, focus: dict | None = None) -> list[dict]:
    async def go():
        return [ev async for ev in chat.run_turn(studio, load_settings(), "film", message, focus)]

    return asyncio.run(go())


def ops_of(studio: FakeStudio, since: int) -> list[str]:
    return [op for op, _, _ in studio.applied[since:]]


def assert_turn_ok(events: list[dict]) -> dict:
    assert events[-1]["event"] == "done", events[-1]
    return events[-1]["data"]["message"]


@pytest.fixture(scope="module")
def drafted(tmp_path_factory) -> tuple[FakeStudio, dict]:
    studio = FakeStudio(tmp_path_factory.mktemp("live"))
    studio.create("film", **BRIEF)
    events = run(studio, "A lighthouse keeper discovers the light has gone out during a storm "
                         "(30 s, 16:9, cinematic, moody)")
    return studio, assert_turn_ok(events)


def test_health():
    info = asyncio.run(chat.llm_health(load_settings()))
    assert info["ok"], info
    assert info["model"] and info["base_url"]


def test_first_draft_is_complete(drafted):
    studio, message = drafted
    film = studio.films["film"]
    assert film.title and film.title != "Untitled"
    assert film.look.style_prompt.strip()
    assert film.soundtrack.prompt.strip()
    shots = film.storyboard.shots
    assert film.storyboard.logline.strip()
    assert 4 <= len(shots) <= 14
    total = sum(s.duration_s for s in shots)
    assert abs(total - 30) <= 3.0, f"total {total}s"
    for s in shots:
        assert 1 <= s.duration_s <= 10
        assert s.title.strip() and s.keyframe_prompt.strip() and s.motion_prompt.strip(), s
        assert s.sound.strip(), s
    cast_ids = {c.id for c in film.cast}
    assert cast_ids, "the keeper should be a cast member"
    assert all(c.description.strip() for c in film.cast)
    assert all(cid in cast_ids for s in shots for cid in s.cast)
    assert any(s.cast for s in shots)
    # Nothing queued in the first turn; the reply is short.
    assert studio.generated == []
    assert message["text"].strip() and len(message["text"]) < 900
    assert "write_storyboard" in [t["name"] for t in message["tools"]]


def test_local_edit_is_minimal(drafted):
    studio, _ = drafted
    film = studio.films["film"]
    before = {s.id: s.model_copy() for s in film.storyboard.shots}
    target = film.storyboard.shots[2]
    since = len(studio.applied)
    assert_turn_ok(run(studio, "make shot 3 shorter and moodier"))
    after = studio.films["film"]
    assert "write_storyboard" not in ops_of(studio, since)
    assert [s.id for s in after.storyboard.shots] == list(before)
    changed = after.shot(target.id)
    assert changed.duration_s < target.duration_s
    others = [s for s in after.storyboard.shots if s.id != target.id]
    assert all(s.model_dump() == before[s.id].model_dump() for s in others)


def test_swap_uses_move(drafted):
    studio, _ = drafted
    ids = [s.id for s in studio.films["film"].storyboard.shots]
    since = len(studio.applied)
    message = assert_turn_ok(run(studio, "swap shots 2 and 3"))
    new = [s.id for s in studio.films["film"].storyboard.shots]
    assert new[1] == ids[2] and new[2] == ids[1], (ids, new, message)
    assert set(ops_of(studio, since)) <= {"move_shot"}


def test_focus_means_this_shot(drafted):
    studio, _ = drafted
    shot = studio.films["film"].storyboard.shots[0]
    since = len(studio.applied)
    message = assert_turn_ok(run(studio, "make this one 6 seconds", {"stage": "story", "shot_id": shot.id}))
    assert studio.films["film"].shot(shot.id).duration_s == 6, (shot.id, message)
    assert ops_of(studio, since) == ["update_shot"], message


def test_character_change_edits_cast(drafted):
    studio, _ = drafted
    since = len(studio.applied)
    assert_turn_ok(run(studio, "the keeper should be older, in his seventies"))
    applied = studio.applied[since:]
    assert any(op == "upsert_cast" for op, _, _ in applied)
    assert "write_storyboard" not in ops_of(studio, since)
    assert any("seventies" in c.description.lower() or "70" in c.description for c in studio.films["film"].cast)


def test_add_title_and_generate(drafted):
    studio, _ = drafted
    since = len(studio.applied)
    assert_turn_ok(run(studio, "add a closing title with the film's name"))
    assert "add_title" in ops_of(studio, since)
    assert any(t.text.lower() == studio.films["film"].title.lower() for t in studio.films["film"].titles)
    message = assert_turn_ok(run(studio, "generate the stills"))
    assert studio.generated and studio.generated[-1]["kind"] == "stills"
    assert "Queued" in " ".join(t["summary"] for t in message["tools"])


@pytest.mark.skipif(STILL is None or not STILL.exists(), reason="set SOLOSTUDIO_LIVE_STILL=/path/to/image.png")
def test_look_at_sees_the_still(drafted):
    studio, _ = drafted
    shot = studio.films["film"].storyboard.shots[1]
    studio.add_still("film", shot.id, STILL)
    message = assert_turn_ok(run(studio, "what do you think of the still for shot 2?"))
    assert any(t["name"] == "look_at" and t["ok"] for t in message["tools"])
    text = message["text"].lower()
    assert any(w in text for w in ("stair", "lantern", "lamp", "lighthouse", "railing", "hat", "dusk", "climb")), text


def test_vague_brief_still_gets_a_draft(tmp_path):
    studio = FakeStudio(tmp_path)
    studio.create("film", idea="something about autumn", duration_s=15)
    assert_turn_ok(run(studio, "something about autumn (15 s, 16:9)"))
    film = studio.films["film"]
    assert film.storyboard.shots
    assert abs(sum(s.duration_s for s in film.storyboard.shots) - 15) <= 1.5
    assert studio.generated == []
