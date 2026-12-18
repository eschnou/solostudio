"""Offline tests of the assistant turn loop, context building and tools, with a scripted model."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from PIL import Image

from solostudio.agent import chat
from solostudio.agent.context import conversation, film_yaml
from solostudio.agent.llm import LLMError
from solostudio.agent.testing import FakeStudio, ScriptedLLM, tool_call
from solostudio.config import Settings

SHOTS = [
    {"title": "Dark tower", "keyframe_prompt": "Wide shot of the lighthouse at night", "motion_prompt":
     "Waves crash; the camera holds still.", "sound": "wind, surf", "duration_s": 5, "cast": ["Elias"]},
    {"title": "The stair", "keyframe_prompt": "Elias climbs the spiral stair", "motion_prompt":
     "Elias climbs; the camera tilts up.", "duration_s": 5, "cast": ["Elias"]},
    {"title": "Relit", "keyframe_prompt": "The lamp flares", "motion_prompt": "The beam sweeps out.",
     "duration_s": 5},
]


@pytest.fixture
def studio(tmp_path: Path) -> FakeStudio:
    s = FakeStudio(tmp_path)
    s.create("film", idea="A lighthouse keeper in a storm", duration_s=15, style="moody")
    return s


@pytest.fixture
def settings() -> Settings:
    return Settings()


def script(monkeypatch, responses) -> ScriptedLLM:
    llm = ScriptedLLM(responses)
    monkeypatch.setattr(chat, "make_llm", lambda settings: llm)
    return llm


async def collect(studio, settings, message, focus=None) -> list[dict]:
    return [ev async for ev in chat.run_turn(studio, settings, "film", message, focus)]


def with_storyboard(studio: FakeStudio) -> None:
    studio.apply("film", "upsert_cast", {"name": "Elias", "description": "old keeper, grey beard, oilskin"})
    studio.apply("film", "write_storyboard", {"logline": "x", "shots": SHOTS})


# ───────────────────────────── the loop ─────────────────────────────


async def test_first_draft_turn_events_and_persistence(studio, settings, monkeypatch):
    llm = script(monkeypatch, [
        {"thinking": "Plan the film.", "tool_calls": [
            tool_call("rename_film", {"title": "The Keeper"}, "c1"),
            tool_call("set_look", {"style_prompt": "35mm, teal grade"}, "c2"),
            tool_call("upsert_cast", {"name": "Elias", "description": "old keeper"}, "c3"),
        ]},
        {"tool_calls": [tool_call("write_storyboard", {"logline": "A keeper relights the lamp.", "shots": SHOTS}),
                        tool_call("set_soundtrack", {"prompt": "slow strings"})]},
        {"text": "Drafted three shots. Next: review, then generate the stills."},
    ])
    events = await collect(studio, settings, "A lighthouse keeper in a storm (15 s)")
    kinds = [e["event"] for e in events]
    assert kinds[0] == "start" and kinds[-1] == "done"
    assert "thinking" in kinds
    tool_events = [e["data"] for e in events if e["event"] == "tool"]
    assert [t["status"] for t in tool_events] == ["running", "ok"] * 5
    assert tool_events[0] == {"id": "c1", "name": "rename_film", "args": {"title": "The Keeper"}, "status": "running"}
    text = "".join(e["data"]["delta"] for e in events if e["event"] == "text")
    assert text == "Drafted three shots. Next: review, then generate the stills."

    film = studio.films["film"]
    assert film.title == "The Keeper"
    assert len(film.storyboard.shots) == 3
    assert film.storyboard.shots[0].cast == ["elias"]
    assert all(src == "agent" for _, _, src in studio.applied[-5:])
    assert studio.generated == []

    # The tool result fed back to the model carries the new shot ids, not the film.
    tool_msgs = [m for m in llm.requests[2]["messages"] if m["role"] == "tool"]
    sb = next(m for m in tool_msgs if "Storyboard written" in m["content"])
    assert film.storyboard.shots[1].id in sb["content"]
    # First draft gets the first-draft instructions and a big enough output budget.
    assert "First draft" in llm.requests[0]["messages"][0]["content"]
    assert llm.requests[0]["options"].max_tokens == settings.llm.max_tokens

    history = chat.load_history(studio.project_dir("film"))
    assert [m["role"] for m in history] == ["user", "assistant"]
    assistant = history[1]
    assert assistant["text"] == text
    assert assistant["thinking"] == "Plan the film."
    assert [t["name"] for t in assistant["tools"]] == ["rename_film", "set_look", "upsert_cast", "write_storyboard",
                                                       "set_soundtrack"]
    assert all(t["ok"] for t in assistant["tools"])
    assert events[-1]["data"]["message"] == assistant


async def test_op_error_is_returned_to_the_model(studio, settings, monkeypatch):
    with_storyboard(studio)
    llm = script(monkeypatch, [
        {"tool_calls": [tool_call("update_shot", {"id": "s_nope", "duration_s": 3})]},
        {"tool_calls": [tool_call("update_shot", {"id": "2", "duration_s": 3})]},
        {"text": "Shot 2 is now 3 s."},
    ])
    events = await collect(studio, settings, "make shot 2 shorter")
    statuses = [e["data"]["status"] for e in events if e["event"] == "tool" and e["data"]["status"] != "running"]
    assert statuses == ["error", "ok"]
    err = next(m for m in llm.requests[1]["messages"] if m["role"] == "tool")
    assert err["content"].startswith("Error: No shot with id 's_nope'")
    assert studio.films["film"].storyboard.shots[1].duration_s == 3


async def test_malformed_arguments_are_repaired_or_reported(studio, settings, monkeypatch):
    with_storyboard(studio)
    llm = script(monkeypatch, [
        {"tool_calls": [tool_call("rename_film", "{'title': 'Night Watch',}"),
                        tool_call("set_logline", "logline = nope")]},
        {"text": "Renamed."},
    ])
    events = await collect(studio, settings, "rename it")
    done = [e["data"] for e in events if e["event"] == "tool" and e["data"]["status"] != "running"]
    assert [d["status"] for d in done] == ["ok", "error"]
    assert studio.films["film"].title == "Night Watch"
    # The assistant message replayed to the model contains valid JSON arguments.
    assistant = next(m for m in llm.requests[1]["messages"] if m.get("tool_calls"))
    for c in assistant["tool_calls"]:
        json.loads(c["function"]["arguments"])
    bad = [m for m in llm.requests[1]["messages"] if m["role"] == "tool"][1]
    assert "not valid JSON" in bad["content"] or "not a JSON object" in bad["content"]


async def test_whole_storyboard_rewrite_is_held_back_once(studio, settings, monkeypatch):
    with_storyboard(studio)
    ids_before = [s.id for s in studio.films["film"].storyboard.shots]
    script(monkeypatch, [
        {"tool_calls": [tool_call("write_storyboard", {"logline": "y", "shots": SHOTS[:2]})]},
        {"tool_calls": [tool_call("update_shot", {"id": ids_before[0], "title": "Black tower"})]},
        {"text": "Renamed shot 1."},
    ])
    await collect(studio, settings, "call the first shot Black tower")
    film = studio.films["film"]
    assert [s.id for s in film.storyboard.shots] == ids_before
    assert film.storyboard.shots[0].title == "Black tower"


async def test_explicit_rewrite_goes_through_on_second_call(studio, settings, monkeypatch):
    with_storyboard(studio)
    script(monkeypatch, [
        {"tool_calls": [tool_call("write_storyboard", {"logline": "y", "shots": SHOTS[:2]})]},
        {"tool_calls": [tool_call("write_storyboard", {"logline": "y", "shots": SHOTS[:2]})]},
        {"text": "Rewritten."},
    ])
    await collect(studio, settings, "start over completely with two shots")
    assert len(studio.films["film"].storyboard.shots) == 2


async def test_studio_tools_queue_and_summarise(studio, settings, monkeypatch):
    with_storyboard(studio)
    script(monkeypatch, [
        {"tool_calls": [tool_call("generate_stills", {}), tool_call("render_clips", {"shot_ids": ["1"],
                                                                                     "quality": "draft"})]},
        {"text": "Queued."},
    ])
    events = await collect(studio, settings, "generate the stills and a draft of shot 1")
    summaries = [e["data"]["summary"] for e in events if e["event"] == "tool" and e["data"]["status"] == "ok"]
    assert summaries[0].startswith("Queued 3 stills (~")
    assert summaries[1].startswith("Queued 1 still, 1 draft clip")
    first = studio.films["film"].storyboard.shots[0].id
    assert studio.generated == [
        {"kind": "stills", "ids": None, "quality": "draft", "force": False},
        {"kind": "clips", "ids": [first], "quality": "draft", "force": False},
    ]


async def test_look_at_sends_images_in_a_user_message(studio, settings, monkeypatch, tmp_path):
    with_storyboard(studio)
    img = tmp_path / "still.png"
    Image.new("RGB", (1600, 900), (40, 60, 90)).save(img)
    shot = studio.films["film"].storyboard.shots[1]
    studio.add_still("film", shot.id, img)
    llm = script(monkeypatch, [
        {"tool_calls": [tool_call("look_at", {"shot_ids": [shot.id, "1"]})]},
        {"text": "The stair still is too dark."},
    ])
    events = await collect(studio, settings, "what do you think of the stills?")
    done = next(e["data"] for e in events if e["event"] == "tool" and e["data"]["status"] == "ok")
    assert done["summary"] == "Looked at 1 image"
    msgs = llm.requests[1]["messages"]
    tool_msg = next(m for m in msgs if m["role"] == "tool")
    assert "attached below" in tool_msg["content"] and "Not available" in tool_msg["content"]
    image_msg = msgs[-1]
    assert image_msg["role"] == "user"
    urls = [p["image_url"]["url"] for p in image_msg["content"] if p["type"] == "image_url"]
    assert len(urls) == 1 and urls[0].startswith("data:image/jpeg;base64,")
    # The image is not persisted into the chat history.
    assert "base64" not in (studio.project_dir("film") / "chat.jsonl").read_text()


async def test_server_error_becomes_error_event_and_is_persisted(studio, settings, monkeypatch):
    script(monkeypatch, [LLMError("The local model server is not reachable at http://x/v1.")])
    events = await collect(studio, settings, "hello")
    assert [e["event"] for e in events] == ["start", "error"]
    assert "not reachable" in events[-1]["data"]["message"]
    history = chat.load_history(studio.project_dir("film"))
    assert history[-1]["role"] == "assistant" and "not reachable" in history[-1]["error"]


async def test_aborted_round_is_retried(studio, settings, monkeypatch):
    monkeypatch.setattr(chat, "ABORT_RETRY_DELAYS_S", (0.0, 0.0))
    llm = script(monkeypatch, [
        {"text": '[{"title": "half a storyboa', "finish_reason": "cancelled"},
        {"tool_calls": [tool_call("rename_film", {"title": "Keeper"})]},
        {"text": "Renamed."},
    ])
    llm.piece = 1000  # the server flushes leaked markup in one chunk right before the abort
    events = await collect(studio, settings, "rename")
    assert shown(events) == "Renamed."
    assert studio.films["film"].title == "Keeper"


def shown(events) -> str:
    """The prose a client ends up showing: deltas appended, `replace` taking over."""
    text = ""
    for e in events:
        if e["event"] == "text":
            text = e["data"]["replace"] if "replace" in e["data"] else text + e["data"]["delta"]
    return text


async def test_aborted_prose_is_taken_back_before_the_retry(studio, settings, monkeypatch):
    monkeypatch.setattr(chat, "ABORT_RETRY_DELAYS_S", (0.0, 0.0))
    script(monkeypatch, [
        {"text": "I renamed the film and", "finish_reason": "cancelled"},
        {"text": "I renamed nothing yet."},
    ])
    events = await collect(studio, settings, "rename")
    assert any(e["event"] == "text" and "replace" in e["data"] for e in events)
    assert shown(events) == "I renamed nothing yet." == events[-1]["data"]["message"]["text"]


async def test_empty_answer_gets_one_nudge_then_fallback(studio, settings, monkeypatch):
    llm = script(monkeypatch, [
        {"tool_calls": [tool_call("rename_film", {"title": "Keeper"})]},
        {"text": ""},
        {"text": ""},
    ])
    events = await collect(studio, settings, "rename")
    assert events[-1]["event"] == "done"
    assert events[-1]["data"]["message"]["text"].startswith("Done: Title → “Keeper”")
    assert llm.requests[2]["options"].tool_choice == "none"


async def test_round_cap_forces_an_answer(studio, settings, monkeypatch):
    monkeypatch.setattr(chat, "MAX_ROUNDS", 3)
    llm = script(monkeypatch, [
        {"tool_calls": [tool_call("get_status", {})]},
        {"tool_calls": [tool_call("get_status", {})]},
        {"text": "Status checked."},
    ])
    events = await collect(studio, settings, "status?")
    assert events[-1]["event"] == "done"
    assert llm.requests[-1]["options"].tool_choice == "none"


async def test_cancellation_persists_partial_turn(studio, settings, monkeypatch):
    llm = ScriptedLLM([{"text": "Working on it, this is a long answer " * 5}], piece=3, delay=0.01)
    monkeypatch.setattr(chat, "make_llm", lambda settings: llm)
    seen: list[dict] = []

    async def consume():
        async for ev in chat.run_turn(studio, settings, "film", "go"):
            seen.append(ev)

    task = asyncio.create_task(consume())
    while not any(e["event"] == "text" for e in seen):
        await asyncio.sleep(0.005)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    history = chat.load_history(studio.project_dir("film"))
    assert [m["role"] for m in history] == ["user", "assistant"]
    assert history[1]["error"] == "stopped"
    assert history[1]["text"] and "Working on it".startswith(history[1]["text"][:13])


async def test_focus_and_history_reach_the_prompt(studio, settings, monkeypatch):
    with_storyboard(studio)
    shot = studio.films["film"].storyboard.shots[2]
    llm = script(monkeypatch, [{"text": "First."}, {"text": "Second."}])
    await collect(studio, settings, "hello")
    await collect(studio, settings, "make this shot longer", {"stage": "story", "shot_id": shot.id})
    msgs = llm.requests[1]["messages"]
    assert f"shot 3 ({shot.id}" in msgs[0]["content"]
    assert [m["role"] for m in msgs[1:]] == ["user", "assistant", "user"]
    assert msgs[2]["content"] == "First."
    assert msgs[3]["content"] == (f"[selected in the UI: shot 3 ({shot.id}, “Relit”); “this shot”/“this one”/“here” "
                                  "means it]\n\nmake this shot longer")
    # Only the user's own words are persisted.
    assert chat.load_history(studio.project_dir("film"))[-2]["text"] == "make this shot longer"
    assert "First draft" not in msgs[0]["content"]


def test_clear_history(studio):
    d = studio.project_dir("film")
    (d / "chat.jsonl").write_text('{"role": "user", "text": "x"}\nnot json\n')
    assert len(chat.load_history(d)) == 1
    chat.clear_history(d)
    assert chat.load_history(d) == []
    chat.clear_history(d)


# ───────────────────────────── context ─────────────────────────────


def test_film_yaml_is_compact(studio):
    with_storyboard(studio)
    text = film_yaml(studio.view("film"))
    film = studio.films["film"]
    assert "seed" not in text and "created_at" not in text and "motion_seed" not in text
    assert film.storyboard.shots[0].id in text
    assert "# Shot 2 · 5–10s" in text
    assert "elias" in text and "old keeper" in text
    assert "15s total (target 15s)" in text
    assert "transition" not in text  # default values are dropped
    assert "mix" not in text


def test_history_trimming_keeps_compact_tool_calls():
    history = []
    for i in range(40):
        history.append({"role": "user", "text": f"request {i} " + "x" * 400})
        history.append({"role": "assistant", "text": f"answer {i}",
                        "tools": [{"id": "c", "name": "update_shot", "ok": True, "summary": f"Shot {i}: duration",
                                   "args": {"id": "s_1", "duration_s": 3, "keyframe_prompt": "k" * 2000}}]})
    msgs = conversation(history, "next please", budget_tokens=1500)
    assert msgs[0]["role"] == "user"
    assert msgs[-1] == {"role": "user", "content": "next please"}
    call_msg, tool_msg, reply = msgs[-4], msgs[-3], msgs[-2]
    assert call_msg["role"] == "assistant" and call_msg["tool_calls"][0]["function"]["name"] == "update_shot"
    args = json.loads(call_msg["tool_calls"][0]["function"]["arguments"])
    assert args["duration_s"] == 3 and len(args["keyframe_prompt"]) < 500
    assert tool_msg == {"role": "tool", "tool_call_id": call_msg["tool_calls"][0]["id"], "content": "Shot 39: duration"}
    assert reply == {"role": "assistant", "content": "answer 39"}
    assert sum(len(json.dumps(m)) for m in msgs) < 1500 * 4
    assert len(msgs) < 20


def test_conversation_compacts_storyboard_and_marks_stopped():
    history = [
        {"role": "user", "text": "brief"},
        {"role": "assistant", "text": "Drafted.", "tools": [
            {"name": "write_storyboard", "ok": True, "summary": "Storyboard written: 3 shots, 15.0s",
             "args": {"logline": "L", "shots": SHOTS}}]},
        {"role": "user", "text": "go"},
        {"role": "assistant", "text": "Work", "error": "stopped"},
        {"role": "user", "text": "orphan"},
    ]
    msgs = conversation(history, "again")
    args = json.loads(msgs[1]["tool_calls"][0]["function"]["arguments"])
    assert args == {"logline": "L", "shots": [{"title": "Dark tower", "duration_s": 5},
                                              {"title": "The stair", "duration_s": 5},
                                              {"title": "Relit", "duration_s": 5}]}
    assert msgs[-2] == {"role": "assistant", "content": "Work …(stopped by the user)"}
    assert msgs[-1] == {"role": "user", "content": "orphan\n\nagain"}


async def test_narrated_tool_use_is_corrected(studio, settings, monkeypatch):
    llm = script(monkeypatch, [
        {"text": "[tools used: rename_film]\nRenamed to Keeper."},
        {"tool_calls": [tool_call("rename_film", {"title": "Keeper"})]},
        {"text": "Renamed to Keeper."},
    ])
    events = await collect(studio, settings, "rename it Keeper")
    assert studio.films["film"].title == "Keeper"
    assert events[-1]["data"]["message"]["text"] == "Renamed to Keeper."
    assert "nothing was changed" in llm.requests[1]["messages"][-1]["content"]


async def test_llm_health_never_raises_and_caches():
    s = Settings(engine="mock")
    s.llm.base_url = "http://127.0.0.1:9/v1"
    info = await chat.llm_health(s)
    assert info["ok"] is False
    assert info["base_url"] == "http://127.0.0.1:9/v1"
    assert set(info) == {"ok", "detail", "model", "base_url", "vision"}
    assert "Not reachable" in info["detail"]
    assert await chat.llm_health(s) == info


async def test_a_model_the_app_runs_itself_is_asleep_not_offline():
    s = Settings()  # real engine
    s.llm.base_url = "http://127.0.0.1:9/v1"
    s.llm.managed = True
    s.llm.start_command = ["python3", "-c", "pass"]
    info = await chat.llm_health(s)
    assert info["ok"] is True and info["asleep"] is True and "wakes when you chat" in info["detail"]
    assert "rendering" not in info["detail"]  # it may simply not have been started yet
    s.llm.start_command = ["no-such-model-server"]
    s.llm.base_url = "http://127.0.0.1:9/v2"
    assert (await chat.llm_health(s))["ok"] is False  # it could not be started either
    s.llm.managed = False
    s.llm.base_url = "http://127.0.0.1:9/v3"
    assert (await chat.llm_health(s))["ok"] is False


async def test_unreachable_server_gives_clear_error(studio, monkeypatch):
    s = Settings()
    s.llm.base_url = "http://127.0.0.1:9/v1"
    events = [ev async for ev in chat.run_turn(studio, s, "film", "hello")]
    assert events[-1]["event"] == "error"
    assert "not reachable at http://127.0.0.1:9/v1" in events[-1]["data"]["message"]


async def test_noop_move_is_reported(studio, settings, monkeypatch):
    with_storyboard(studio)
    ids = [s.id for s in studio.films["film"].storyboard.shots]
    llm = script(monkeypatch, [
        {"tool_calls": [tool_call("move_shot", {"id": ids[2], "after": ids[1]})]},
        {"tool_calls": [tool_call("move_shot", {"id": ids[1], "after": ids[2]})]},
        {"text": "Swapped."},
    ])
    events = await collect(studio, settings, "swap shots 2 and 3")
    statuses = [e["data"]["status"] for e in events if e["event"] == "tool" and e["data"]["status"] != "running"]
    assert statuses == ["error", "ok"]
    assert "No change" in next(m for m in llm.requests[1]["messages"] if m["role"] == "tool")["content"]
    assert [s.id for s in studio.films["film"].storyboard.shots] == [ids[0], ids[2], ids[1]]
