"""Generation jobs with the mock engine: slots, staleness, takes, queue behaviour, export."""

from __future__ import annotations

import asyncio
import json

import pytest
from core_fixtures import settle, with_storyboard

from solostudio import media
from solostudio.jobs import priority
from solostudio.models import Job
from solostudio.ops import OpError


def states(view, slot="still"):
    return [getattr(view.status.shots[s.id], slot).state for s in view.film.storyboard.shots]


async def test_generate_stills_ready_then_stale_then_undo(studio):
    pid = with_storyboard(studio)
    view = studio.view(pid)
    assert states(view) == ["missing"] * 3
    jobs = await studio.generate(pid, "stills")
    assert [j.kind for j in jobs] == ["still"] * 3
    await settle(studio)
    view = studio.view(pid)
    assert states(view) == ["ready"] * 3
    assert all(j.status == "done" and j.asset_id for j in jobs)
    shot = view.film.storyboard.shots[0]
    asset = view.assets[shot.still]
    assert asset.id.startswith("st_") and asset.elapsed_s is not None
    assert (studio.project_dir(pid) / asset.file).is_file()
    assert asset.meta == {"width": 1280, "height": 720}  # stills are painted larger than the clips
    assert studio.list_projects()[0].poster == asset.file
    # selecting results is a system op: no undo step for it
    rev = view.rev

    studio.apply(pid, "update_shot", {"id": shot.id, "keyframe_prompt": "A different lighthouse"})
    view = studio.view(pid)
    assert view.rev == rev + 1
    assert view.status.shots[shot.id].still.state == "stale"
    assert view.status.shots[shot.id].still.asset_id == asset.id  # still used for playback

    view = studio.undo(pid)
    assert view.status.shots[shot.id].still.state == "ready"
    assert studio.jobs.active() == []  # no job needed

    # nothing is missing: generate is a no-op
    assert await studio.generate(pid, "stills") == []
    log = (studio.project_dir(pid) / "cache" / "jobs.log").read_text().splitlines()
    assert len(log) == 3 and json.loads(log[0])["status"] == "done"


async def test_reroll_makes_new_take_and_old_is_reselectable(studio):
    pid = with_storyboard(studio)
    sid = studio.view(pid).film.storyboard.shots[1].id
    await studio.generate(pid, "stills", ids=[sid])
    await settle(studio)
    v = studio.view(pid)
    old = v.assets[v.film.shot(sid).still]
    old_seed = v.film.shot(sid).seed

    jobs = await studio.generate(pid, "stills", ids=[sid], force=True)
    assert len(jobs) == 1
    await settle(studio)
    v = studio.view(pid)
    new_id = v.film.shot(sid).still
    assert new_id != old.id and v.film.shot(sid).seed != old_seed
    assert v.status.shots[sid].still.state == "ready"
    stills = [a for a in v.assets.values() if a.kind == "still" and a.owner == sid]
    assert {a.id for a in stills} == {old.id, new_id}

    v = studio.apply(pid, "select_take", {"id": sid, "slot": "still", "asset_id": old.id, "seed": old.params["seed"]})[0]
    assert v.status.shots[sid].still == v.status.shots[sid].still.model_copy(update={"state": "ready"})
    assert v.status.shots[sid].still.asset_id == old.id


async def test_clips_queue_still_first_and_music_and_refs(studio):
    pid = with_storyboard(studio)
    jobs = await studio.generate(pid, "clips")
    assert [j.kind for j in jobs] == ["still", "clip"] * 3
    await settle(studio)
    v = studio.view(pid)
    assert states(v, "draft") == ["ready"] * 3
    assert states(v, "final") == ["missing"] * 3
    clip = v.assets[v.film.storyboard.shots[0].draft]
    assert clip.id.startswith("cd_") and clip.quality == "draft"
    info = media.probe_sync(studio.project_dir(pid) / clip.file)
    assert (info["width"], info["height"]) == (576, 320)
    assert info["frames"] == v.timeline.shots[0].frames and info["has_audio"]

    # a new still makes the clips stale
    sid = v.film.storyboard.shots[0].id
    await studio.generate(pid, "stills", ids=[sid], force=True)
    await settle(studio)
    assert studio.view(pid).status.shots[sid].draft.state == "stale"

    # music
    with pytest.raises(OpError):
        await studio.generate(pid, "music")
    studio.apply(pid, "set_soundtrack", {"prompt": "slow piano", "bpm": 90})
    await studio.generate(pid, "music")
    await settle(studio)
    v = studio.view(pid)
    assert v.status.music.state == "ready"
    music = v.assets[v.film.soundtrack.take]
    assert music.meta["bpm"] == 90 and v.timeline.bpm == 90 and v.timeline.beats_per_bar == 4
    assert (studio.project_dir(pid) / "music" / f"{music.id}.peaks.json").exists()
    peaks = await studio.peaks(pid, music.id)
    assert 1000 <= len(peaks["peaks"]) <= 1500 and max(peaks["peaks"]) == 1.0
    # retiming does not make music stale
    studio.apply(pid, "update_shot", {"id": sid, "duration_s": 3})
    assert studio.view(pid).status.music.state == "ready"

    # refs
    studio.apply(pid, "upsert_cast", {"name": "Mara", "description": "old keeper, yellow raincoat"})
    studio.apply(pid, "upsert_cast", {"name": "Nobody"})  # no description → not rendered
    jobs = await studio.generate(pid, "refs")
    assert [j.target for j in jobs] == ["mara"]
    await settle(studio)
    v = studio.view(pid)
    assert v.status.cast["mara"].state == "ready" and v.status.cast["nobody"].state == "missing"
    # a shot listing Mara now conditions on her ref → its still is stale
    studio.apply(pid, "update_shot", {"id": sid, "cast": ["mara"]})
    assert studio.view(pid).status.shots[sid].still.state == "stale"


async def test_instant_cache_hit(studio):
    pid = with_storyboard(studio)
    sid = studio.view(pid).film.storyboard.shots[0].id
    await studio.generate(pid, "stills", ids=[sid])
    await settle(studio)
    first = studio.view(pid).film.shot(sid).still
    jobs = await studio.generate(pid, "stills", ids=[sid])  # explicit ids → queued anyway
    await settle(studio)
    assert jobs[0].status == "done" and jobs[0].asset_id == first
    assert jobs[0].message == "Already rendered"
    assert len([a for a in studio.view(pid).assets.values() if a.kind == "still"]) == 1


async def test_priorities_coalescing_and_cancel(studio, monkeypatch):
    assert priority("still", None) < priority("music", None) < priority("clip", "draft")
    assert priority("clip", "draft") < priority("clip", "final") < priority("export", "final")

    pid = with_storyboard(studio)
    shots = [s.id for s in studio.view(pid).film.storyboard.shots]
    studio.apply(pid, "set_soundtrack", {"prompt": "drums"})
    await studio.generate(pid, "stills", ids=[shots[0]])
    await settle(studio)

    order: list[str] = []
    real_runner = studio.jobs.runner

    async def spy(job, ctx):
        order.append(f"{job.kind}:{job.quality or ''}:{job.target or ''}")
        await real_runner(job, ctx)

    studio.jobs.runner = spy
    monkeypatch.setenv("SOLOSTUDIO_MOCK_DELAY", "0.6")
    # a still of shot 3 starts right away; everything else queues behind it
    blocker = await studio.generate(pid, "stills", ids=[shots[2]])
    await asyncio.sleep(0.05)
    assert blocker[0].status == "running"
    clip_final = await studio.generate(pid, "clips", ids=[shots[0]], quality="final")
    music = await studio.generate(pid, "music")
    clip_draft = await studio.generate(pid, "clips", ids=[shots[0]])
    still2 = await studio.generate(pid, "stills", ids=[shots[1]])
    again = await studio.generate(pid, "stills", ids=[shots[1]])
    assert again[0] is still2[0]  # coalesced
    assert [j.kind for j in clip_final] == ["clip"]  # shot 1 has a still: no still job first
    assert len(studio.jobs.active(pid)) == 5
    assert [j.id for j in studio.jobs.list()[:5]] == [
        blocker[0].id, still2[0].id, music[0].id, clip_draft[0].id, clip_final[0].id
    ]

    # cancel a queued job and the running one
    assert studio.jobs.cancel(clip_draft[0].id).status == "cancelled"
    studio.jobs.cancel(blocker[0].id)
    monkeypatch.setenv("SOLOSTUDIO_MOCK_DELAY", "0")
    await settle(studio)
    assert blocker[0].status == "cancelled" and clip_draft[0].status == "cancelled"
    assert order == [f"still::{shots[2]}", f"still::{shots[1]}", "music::", f"clip:final:{shots[0]}"]
    assert all(j.status == "done" for j in (still2[0], music[0], clip_final[0]))
    v = studio.view(pid)
    assert v.status.shots[shots[2]].still.state == "missing"
    assert v.status.shots[shots[0]].final.state == "ready"


async def test_clip_without_still_fails_with_message(studio):
    pid = with_storyboard(studio)
    sid = studio.view(pid).film.storyboard.shots[0].id
    job = studio.jobs.submit(Job(project_id=pid, kind="clip", target=sid, quality="draft"))
    await settle(studio)
    assert job.status == "failed" and "still" in job.error


async def test_cancel_all_and_running_job_is_killed(studio, monkeypatch):
    monkeypatch.setenv("SOLOSTUDIO_MOCK_DELAY", "5")
    pid = with_storyboard(studio)
    jobs = await studio.generate(pid, "stills")
    await asyncio.sleep(0.2)
    assert jobs[0].status == "running" and jobs[0].eta_s is not None
    assert studio.jobs.cancel_all(pid) == 3
    await settle(studio, 5)
    assert [j.status for j in jobs] == ["cancelled"] * 3
    assert not any((studio.project_dir(pid) / "stills").rglob("*.png"))


async def test_produce_and_exports(studio):
    pid = with_storyboard(studio)
    studio.apply(pid, "set_soundtrack", {"prompt": "ambient", "bpm": 100})
    studio.apply(pid, "add_title", {"text": "LIGHTHOUSE", "kind": "title", "start_s": 0.5, "duration_s": 2})
    # a still-only draft export first
    await studio.generate(pid, "stills")
    await settle(studio)
    job = await studio.export(pid, "draft")
    await settle(studio)
    assert job.status == "done", job.error
    v = studio.view(pid)
    ex = v.assets[job.asset_id]
    assert ex.kind == "export" and ex.file.startswith("exports/lighthouse-draft-")
    info = media.probe_sync(studio.project_dir(pid) / ex.file)
    assert (info["width"], info["height"]) == (576, 320) and info["has_audio"]
    assert abs(info["duration_s"] - v.timeline.duration_s) <= 1 / 24 + 0.03

    jobs = await studio.produce(pid)
    kinds = [j.kind for j in jobs]
    assert kinds.count("clip") == 3 and kinds.count("music") == 1 and kinds[-1] == "export"
    assert "still" not in kinds  # stills are ready
    await settle(studio, 120)
    assert all(j.status == "done" for j in jobs), [(j.kind, j.error) for j in jobs]
    v = studio.view(pid)
    assert states(v, "final") == ["ready"] * 3
    ex = v.assets[jobs[-1].asset_id]
    info = media.probe_sync(studio.project_dir(pid) / ex.file)
    assert (info["width"], info["height"]) == (768, 448) and info["fps"] == 24
    assert abs(info["duration_s"] - v.timeline.duration_s) <= 1 / 24 + 0.03

    # deleting a take removes file and selection
    clip = v.film.storyboard.shots[0].final
    path = studio.project_dir(pid) / v.assets[clip].file
    v = studio.delete_asset(pid, clip)
    assert not path.exists() and clip not in v.assets and v.film.storyboard.shots[0].final is None
    assert v.status.shots[v.film.storyboard.shots[0].id].final.state == "missing"


async def test_stills_render_missing_cast_references_first(studio):
    pid = with_storyboard(studio)
    studio.apply(pid, "upsert_cast", {"name": "Mara", "description": "old keeper, yellow raincoat"})
    studio.apply(pid, "upsert_cast", {"name": "Unused", "description": "never in a shot"})
    shots = studio.view(pid).film.storyboard.shots
    studio.apply(pid, "update_shot", {"id": shots[2].id, "cast": ["mara"]})

    jobs = await studio.generate(pid, "stills")
    assert (jobs[0].kind, jobs[0].target) == ("ref", "mara")
    assert [j.kind for j in jobs] == ["ref", "still", "still", "still"]
    await settle(studio)
    v = studio.view(pid)
    assert v.status.cast["mara"].state == "ready" and v.status.cast["unused"].state == "missing"
    # the still was made with the reference, so it is up to date (not stale)
    assert states(v) == ["ready"] * 3
    still = v.assets[v.film.storyboard.shots[2].still]
    assert v.film.cast_member("mara").ref in json.dumps(still.model_dump())
    # a project folder can be moved: nothing in its records points at this machine's paths
    await studio.generate(pid, "clips", ids=[v.film.storyboard.shots[2].id])
    await settle(studio)
    assert str(studio.project_dir(pid).parent) not in (studio.project_dir(pid) / "assets.json").read_text()
    # nothing more to do
    assert await studio.generate(pid, "stills") == []


async def test_queue_hold_defers_new_jobs(studio):
    """While the assistant holds the queue, queued jobs wait; they run on release."""
    pid = with_storyboard(studio)
    with studio.jobs.hold():
        jobs = await studio.generate(pid, "stills")
        await asyncio.sleep(0.3)
        assert [j.status for j in jobs] == ["queued"] * 3
        with studio.jobs.hold():  # nested holds count
            pass
        await asyncio.sleep(0.1)
        assert [j.status for j in jobs] == ["queued"] * 3
    await settle(studio)
    assert states(studio.view(pid)) == ["ready"] * 3


async def test_an_older_take_made_from_other_inputs_can_be_chosen_and_kept(studio):
    pid = with_storyboard(studio)
    sid = studio.view(pid).film.storyboard.shots[0].id
    await studio.generate(pid, "clips", ids=[sid])
    await settle(studio)
    first = studio.view(pid).status.shots[sid].draft.asset_id
    studio.apply(pid, "update_shot", {"id": sid, "motion_prompt": "She turns and runs back down the stairs."})
    await studio.generate(pid, "clips", ids=[sid])
    await settle(studio)
    v = studio.view(pid)
    second = v.status.shots[sid].draft.asset_id
    assert second != first and v.status.shots[sid].draft.state == "ready"

    # Picking the older take makes it the shot's draft, and it is not out of date,
    # although the take that matches the current prompt still exists.
    seed = v.film.storyboard.shots[0].motion_seed
    old_seed = v.assets[first].params["seed"]
    v = studio.apply(pid, "select_take", {"id": sid, "slot": "draft", "asset_id": first, "seed": old_seed})[0]
    assert (v.status.shots[sid].draft.asset_id, v.status.shots[sid].draft.state) == (first, "ready")
    assert v.film.storyboard.shots[0].motion_seed == seed  # the shot itself is untouched
    jobs = await studio.generate(pid, "clips")  # nothing to render for this shot: its draft is not out of date
    assert all(j.target != sid for j in jobs)
    await settle(studio)

    # Going back to the newer take works the ordinary way.
    v = studio.apply(pid, "select_take", {"id": sid, "slot": "draft", "asset_id": second})[0]
    assert (v.status.shots[sid].draft.asset_id, v.status.shots[sid].draft.state) == (second, "ready")

    # A kept take stops being kept when the shot changes again.
    studio.apply(pid, "select_take", {"id": sid, "slot": "draft", "asset_id": first})
    v = studio.apply(pid, "update_shot", {"id": sid, "motion_prompt": "She stops and listens."})[0]
    assert (v.status.shots[sid].draft.asset_id, v.status.shots[sid].draft.state) == (first, "stale")
