"""Progress parsing and command construction of the real engine, from captured
tool output (tests/fixtures/engine). No GPU, no model, no service needed."""

from __future__ import annotations

import itertools
import json
from pathlib import Path

import pytest

from solostudio.config import Settings
from solostudio.engine import acemusic, calibration, ltx, mflux
from solostudio.engine.base import ClipRequest, MusicRequest, StillRequest
from solostudio.engine.proc import split_chunks
from solostudio.engine.progress import Phase, PhaseProgress
from solostudio.engine.real import RealEngine

FIX = Path(__file__).parent / "fixtures" / "engine"


def lines_of(name: str) -> list[str]:
    raw = (FIX / name).read_text(encoding="utf-8")
    lines, rest = split_chunks(raw)
    return [ln.rstrip() for ln in [*lines, rest] if ln.strip()]


class FakeClock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


class Recorder:
    def __init__(self) -> None:
        self.calls: list[tuple[float, str]] = []

    def __call__(self, fraction: float, message: str) -> None:
        self.calls.append((fraction, message))

    @property
    def fractions(self) -> list[float]:
        return [f for f, _ in self.calls]

    @property
    def messages(self) -> list[str]:
        return [m for _, m in self.calls]


def assert_monotonic(values: list[float]) -> None:
    assert all(b >= a for a, b in itertools.pairwise(values)), values
    assert all(0.0 <= v <= 1.0 for v in values)


# ---------------------------------------------------------------- splitting


def test_split_chunks_handles_cr_and_lf() -> None:
    lines, rest = split_chunks("a\rb\r\nc\nd")
    assert lines == ["a", "b", "c"]
    assert rest == "d"


# ---------------------------------------------------------------- mflux


def test_mflux_parses_tqdm_steps_and_save() -> None:
    events = [e for e in (mflux.parse_line(ln) for ln in lines_of("mflux_still.log")) if e]
    steps = [e for e in events if e.kind == "step"]
    assert steps[0].done == 0 and steps[0].total == 16
    assert steps[-1].done == 16
    assert any(e.unit_s and abs(e.unit_s - 1 / 1.64) < 0.01 for e in steps)  # it/s converted to s/it
    assert any(e.kind == "saved" for e in events)
    peak = [e.value for e in events if e.kind == "peak"]
    assert peak == [6.14]


def test_mflux_edit_log_parses() -> None:
    steps = [e for e in (mflux.parse_line(ln) for ln in lines_of("mflux_edit.log")) if e and e.kind == "step"]
    assert steps[-1].done == steps[-1].total == 16
    assert steps[1].unit_s == pytest.approx(1.86)


def test_mflux_ignores_hf_fetch_bars() -> None:
    assert mflux.parse_line("Fetching 28 files: 100%|██████████| 28/28 [00:00<00:00, 22046.28it/s]") is None


def test_mflux_command_text_to_image(tmp_path: Path) -> None:
    s = Settings().image
    req = StillRequest(prompt="A fox", negative_prompt="blurry", width=768, height=448, seed=3, model=s.model)
    cmd = mflux.build_command(s, req, tmp_path / "x.png")
    assert cmd[0] == "mflux-generate-flux3"
    assert cmd[cmd.index("--model") + 1] == s.model
    assert cmd[cmd.index("--base-model") + 1] == "flux3-image-klein"
    assert cmd[cmd.index("--width") + 1] == "768" and cmd[cmd.index("--height") + 1] == "448"
    assert cmd[cmd.index("--seed") + 1] == "3"
    assert "--negative-prompt" not in cmd  # Klein refuses it
    assert "--image-paths" not in cmd
    assert cmd[-2:] == ["--output", str(tmp_path / "x.png")]


def test_mflux_command_with_references(tmp_path: Path) -> None:
    s = Settings().image
    refs = [tmp_path / "a.png", tmp_path / "b.png"]
    req = StillRequest(prompt="Two friends on a pier", width=768, height=448, seed=1, model=s.model,
                       ref_ids=["rf_a", "rf_b"], ref_paths=refs)
    cmd = mflux.build_command(s, req, tmp_path / "x.png")
    assert cmd[0] == "mflux-generate-flux3-edit"
    i = cmd.index("--image-paths")
    assert cmd[i + 1 : i + 3] == [str(p) for p in refs]
    prompt = cmd[cmd.index("--prompt") + 1]
    assert prompt == "Two friends on a pier"  # the caption itself names the references


def test_mflux_temp_output_is_fresh_and_hidden(tmp_path: Path) -> None:
    out = tmp_path / "st_123.png"
    a, b = mflux.temp_output(out), mflux.temp_output(out)
    assert a != b and a.parent == out.parent and a.name.startswith(".") and a.suffix == ".png"


async def test_mflux_progress_replay_is_monotonic() -> None:
    clock, rec = FakeClock(), Recorder()
    e = calibration.still_phases_s(768, 448)
    phases = [Phase("load", e["load"], "Loading"), Phase("denoise", e["denoise"], "Painting"),
              Phase("save", e["save"], "Saving")]
    pp = PhaseProgress(phases, rec, clock=clock)
    for ln in lines_of("mflux_still.log"):
        clock.t += 0.3
        ev = mflux.parse_line(ln)
        if ev and ev.kind == "step":
            await pp.units("denoise", ev.done, ev.total, f"Painting {ev.done}/{ev.total}", ev.unit_s)
        elif ev and ev.kind == "saved":
            await pp.enter("save")
    await pp.finish()
    assert_monotonic(rec.fractions)
    assert "Painting 8/16" in rec.messages
    assert rec.fractions[-1] == 1.0


# ---------------------------------------------------------------- LTX


def replay_ltx(name: str) -> tuple[list, list[tuple[float, str]]]:
    parser = ltx.LtxParser()
    events = [e for e in (parser.feed(ln) for ln in lines_of(name)) if e]
    return events, []


def test_ltx_parser_two_stages_from_draft_log() -> None:
    events, _ = replay_ltx("ltx_draft_512x256x49.log")
    phases = [e.phase for e in events if e.kind == "phase"]
    assert phases == ["start", "encode", "load", "decode", "decode"]
    stages = [(e.stage, e.total, e.tokens) for e in events if e.kind == "stage"]
    assert stages == [(1, 8, 224), (2, 3, 896)]
    s1 = [e for e in events if e.kind == "step" and e.stage == 1]
    s2 = [e for e in events if e.kind == "step" and e.stage == 2]
    assert max(e.done for e in s1) == 7 and s1[0].total == 8
    assert max(e.done for e in s2) == 2 and s2[0].total == 3
    assert any(e.unit_s == pytest.approx(2.11) for e in s1)
    assert [e.text for e in events if e.kind == "snap"] == ["512x256"]
    assert [e.text for e in events if e.kind == "saved"] == ["draft.mp4"]


def test_ltx_parser_one_step_refine() -> None:
    events, _ = replay_ltx("ltx_draft_4plus1.log")
    stages = [(e.stage, e.total, e.tokens) for e in events if e.kind == "stage"]
    assert stages == [(1, 4, 585), (2, 1, 2340)]
    assert all(e.stage == 2 for e in events if e.kind == "step" and e.total == 1)


def test_ltx_parser_counts_stages_without_banners() -> None:
    p = ltx.LtxParser()
    seq = ["Denoising (ancestral):   0%|   | 0/8 [00:00<?, ?it/s]",
           "Denoising (ancestral):  88%|   | 7/8 [00:13<00:01,  1.97s/it]",
           "Denoising (ancestral):   0%|   | 0/3 [00:00<?, ?it/s]",
           "Denoising (ancestral):  33%|   | 1/3 [00:03<00:06,  3.12s/it]"]
    stages = [p.feed(s).stage for s in seq]
    assert stages == [1, 1, 2, 2]


@pytest.mark.parametrize("name", ["ltx_draft_512x256x49.log", "ltx_final_768x448x121.log", "ltx_draft_4plus1.log"])
async def test_ltx_progress_replay(name: str) -> None:
    clock, rec = FakeClock(), Recorder()
    e = calibration.ltx_phases_s(768, 448, 121, 8, 3)
    phases = [Phase(k, v, k) for k, v in e.items()]
    pp = PhaseProgress(phases, rec, clock=clock)
    parser = ltx.LtxParser()
    for ln in lines_of(name):
        clock.t += 0.5
        ev = parser.feed(ln)
        if ev is None:
            continue
        if ev.kind == "phase":
            await pp.enter(ev.phase)
        elif ev.kind in ("stage", "step"):
            key = "stage1" if ev.stage <= 1 else "stage2"
            label = "Denoising" if key == "stage1" else "Refining"
            if ev.kind == "stage":
                await pp.enter(key, f"{label} 0/{ev.total}")
            else:
                await pp.units(key, ev.done, ev.total, f"{label} {ev.done}/{ev.total}", ev.unit_s)
    before_finish = rec.fractions[-1]
    await pp.finish()
    assert_monotonic(rec.fractions)
    assert before_finish > 0.8  # the decode phase was reached
    assert any(m.startswith("Denoising ") for m in rec.messages)
    assert any(m.startswith("Refining ") for m in rec.messages)


def clip_req(tmp_path: Path, model: str, **kw) -> ClipRequest:
    still = tmp_path / "still.png"
    still.write_bytes(b"png")
    base = {"prompt": "She smiles", "still_id": "st_1", "still_path": still, "width": 576, "height": 320, "frames": 97, "fps": 24,
                "seed": 5, "model": model}
    return ClipRequest(**{**base, **kw})


def test_ltx_command_draft_and_final(tmp_path: Path) -> None:
    v = Settings().video
    draft = ltx.build_command(v, clip_req(tmp_path, v.draft_model), tmp_path / "o.mp4")
    assert draft[:4] == ["uv", "run", "--project", str(Path(v.repo).expanduser())]
    assert draft[4:7] == ["ltx-2-mlx", "generate", "--distilled"]
    i = draft.index("--image")
    assert draft[i + 1 : i + 4] == [str(tmp_path / "still.png"), "0", "1.0"]
    assert draft[draft.index("--frames") + 1] == "97"
    assert draft[draft.index("--frame-rate") + 1] == "24"
    assert "--low-ram" in draft and "--no-audio" not in draft
    assert "--nag" not in draft
    # The still can also be the last frame or the midpoint of the clip.
    for where, frame in (("end", "last"), ("middle", "48"), ("start", "0")):
        cmd = ltx.build_command(v, clip_req(tmp_path, v.draft_model, still_at=where), tmp_path / "o.mp4")
        i = cmd.index("--image")
        assert cmd[i + 1 : i + 4] == [str(tmp_path / "still.png"), frame, "1.0"], where
    # ... and a clip made before that option existed is still the same clip.
    assert "still_at" not in clip_req(tmp_path, v.draft_model).hash_fields()
    assert clip_req(tmp_path, v.draft_model, still_at="end").input_hash != clip_req(tmp_path, v.draft_model).input_hash
    held = ltx.build_command(v, clip_req(tmp_path, v.final_model, negative_prompt="camera movement"), tmp_path / "o.mp4")
    i = held.index("--nag")
    assert held[i : i + 3] == ["--nag", "--negative-prompt", "camera movement"]
    for flag in ltx.DRAFT_FLAGS:
        assert flag in draft
    assert draft[-2:] == ["-o", str(tmp_path / "o.mp4")]

    final = ltx.build_command(v, clip_req(tmp_path, v.final_model, width=768, height=448, audio=False),
                              tmp_path / "o.mp4")
    assert final[final.index("--model") + 1] == v.final_model
    assert "--no-audio" in final
    assert "--stage2-steps" not in final


@pytest.mark.parametrize(("kw", "needle"), [
    ({"width": 600}, "multiples of 64"),
    ({"frames": 100}, r"8k\+1"),
])
def test_ltx_validate_rejects_bad_requests(tmp_path: Path, kw: dict, needle: str) -> None:
    from solostudio.engine.base import EngineError

    with pytest.raises(EngineError, match=needle):
        ltx.validate(clip_req(tmp_path, "m", **kw))


def test_ltx_validate_missing_still(tmp_path: Path) -> None:
    from solostudio.engine.base import EngineError

    req = clip_req(tmp_path, "m")
    req.still_path.unlink()
    with pytest.raises(EngineError, match="keyframe still is missing"):
        ltx.validate(req)


# ---------------------------------------------------------------- ACE Music


def ace_events() -> list[dict]:
    return [json.loads(ln) for ln in (FIX / "ace_events_20s.jsonl").read_text().splitlines() if ln.strip()]


async def test_ace_follower_replay() -> None:
    clock, rec = FakeClock(), Recorder()
    pp = PhaseProgress(acemusic.music_phases(20.0), rec, clock=clock)
    f = acemusic.SongFollower(pp, 20.0)
    last_t = 0.0
    for item in ace_events():
        clock.t = item.get("t", last_t)
        last_t = clock.t
        if "poll_status" in item:
            await f.snapshot(item.get("progress"))
        else:
            await f.event(item)
    await pp.finish()
    assert_monotonic(rec.fractions)
    assert f.status == "complete" and f.samples == 960000
    assert f.metadata["bpm"] == 73 and f.metadata["keyscale"] == "A major"
    assert f.metadata["language"] == "zxx"  # instrumental: no linguistic content
    res = acemusic.result_from(f.metadata, 20.0)
    assert res.bpm == 73 and res.key == "A major" and res.beats_per_bar == 4 and res.duration_s == 20.0
    assert any(m == "Writing the score" for m in rec.messages)


def test_ace_session_body_instrumental_and_vocal() -> None:
    inst = acemusic.session_body(MusicRequest(prompt="Warm jazz piano, brushed drums", duration_s=31.0, seed=4,
                                              bpm=92.4))
    assert inst["caption"] == "Warm jazz piano, brushed drums, instrumental"
    assert inst["lyrics"] == "" and inst["duration"] == 31.0 and inst["seed"] == 4 and inst["bpm"] == 92
    assert inst["plan_caption"] == inst["caption"]
    vocal = acemusic.session_body(MusicRequest(prompt="Synth pop, female vocal", lyrics="[Verse]\nHello",
                                               duration_s=20, seed=1), workspace="ws1")
    assert vocal["caption"] == "Synth pop, female vocal" and "bpm" not in vocal and vocal["workspace"] == "ws1"
    already = acemusic.session_body(MusicRequest(prompt="Ambient instrumental pads", duration_s=10, seed=1))
    assert already["caption"] == "Ambient instrumental pads"


def test_ace_phases_add_service_start_when_cold() -> None:
    warm = [p.key for p in acemusic.music_phases(20)]
    cold = [p.key for p in acemusic.music_phases(20, service_start=True)]
    assert warm[0] == "start" and cold[:2] == ["service", "start"]
    assert cold[1:] == warm


def test_ace_result_parses_time_signature() -> None:
    assert acemusic.result_from({"timesignature": "3"}, 10).beats_per_bar == 3
    assert acemusic.result_from({"timesignature": "6/8"}, 10).beats_per_bar == 6
    assert acemusic.result_from({"timesignature": "x"}, 10).beats_per_bar == 4


def test_ace_resolve_start_command_keeps_paths(tmp_path: Path) -> None:
    exe = tmp_path / "acemusic"
    exe.write_text("#!/bin/sh\n")
    exe.chmod(0o755)
    assert acemusic.resolve_start_command([str(exe), "service", "start"])[0] == str(exe)
    assert acemusic.start_command_available([str(exe), "service", "start"])
    assert not acemusic.start_command_available([str(tmp_path / "nope"), "service", "start"])


# ---------------------------------------------------------------- estimates


def test_estimates_follow_measurements(tmp_path: Path) -> None:
    eng = RealEngine(Settings())
    s = Settings()
    still = eng.estimate_s(StillRequest(prompt="x", width=768, height=448, seed=1, model=s.image.model))
    assert 12 <= still <= 22  # measured 15.7-18.5 s
    ref = eng.estimate_s(StillRequest(prompt="x", width=768, height=448, seed=1, model=s.image.model,
                                      ref_ids=["a"], ref_paths=[tmp_path / "a.png"]))
    assert 22 <= ref <= 38  # measured 26.7-33.6 s
    draft = eng.estimate_s(clip_req(tmp_path, s.video.draft_model))
    assert 24 <= draft <= 38  # measured 28.2 s (4+1 recipe)
    final = eng.estimate_s(clip_req(tmp_path, s.video.final_model, width=768, height=448, frames=121))
    assert 90 <= final <= 130  # measured 110 s
    music = eng.estimate_s(MusicRequest(prompt="x", duration_s=20, seed=1))
    assert 25 <= music <= 42  # measured 33 s


def test_memory_guard_refuses_a_render_that_does_not_fit(tmp_path: Path) -> None:
    from solostudio.engine import memory

    vm_stat = (
        "Mach Virtual Memory Statistics: (page size of 16384 bytes)\n"
        "Pages free:                                8058.\n"
        "Pages active:                            343753.\n"
        "Pages inactive:                          407499.\n"
        "Pages speculative:                          925.\n"
        "Pages wired down:                       1794565.\n"
        "Pages purgeable:                           5289.\n"
    )
    free = memory.parse_available_gb(vm_stat)
    assert 6.4 < free < 6.5  # free + inactive + speculative + purgeable
    v = Settings().video
    draft_7s = clip_req(tmp_path, v.draft_model, width=576, height=320, frames=169)
    final_5s = clip_req(tmp_path, v.final_model, width=768, height=448, frames=121)
    assert 14 < memory.clip_need_gb(draft_7s) < 17 and 17 < memory.clip_need_gb(final_5s) < 20
    why = memory.refusal(free, memory.clip_need_gb(draft_7s), "this clip")
    assert "needs about 16 GB and 6 GB is free" in why
    assert memory.refusal(33.0, memory.clip_need_gb(final_5s), "this clip") is None
    # A long shot at the high tier: measured flat past 5 s (14.5 GB at 73 frames, 15.0 at 121),
    # so it must fit in the 29 GB a 48 GB Mac has once the language model is stopped.
    high_7s = final_5s.model_copy(update={"width": 1024, "height": 576, "frames": 177})
    high_10s = high_7s.model_copy(update={"frames": 241})
    assert 19 < memory.clip_need_gb(high_7s) < 23 and memory.clip_need_gb(high_10s) < 25
    assert memory.refusal(29.0, memory.clip_need_gb(high_10s), "this clip") is None
    assert memory.refusal(None, 20, "this clip") is None  # cannot tell: do not block


def test_the_app_runs_the_model_server_only_with_the_real_engine_on_a_small_mac(monkeypatch) -> None:
    from solostudio import llmhost

    s = Settings()
    monkeypatch.setattr(llmhost, "physical_gb", lambda: 48.0)
    assert llmhost.managed(s) and llmhost.swaps(s)
    monkeypatch.setattr(llmhost, "physical_gb", lambda: 128.0)
    assert llmhost.managed(s) and not llmhost.swaps(s)  # starts it, never stops it for a render
    s.llm.release_for_renders = True
    assert llmhost.swaps(s)
    s.llm.managed = False
    assert not llmhost.managed(s) and not llmhost.swaps(s)
    mock = Settings(engine="mock")
    assert not llmhost.managed(mock) and not llmhost.swaps(mock)


async def test_doctor_lists_every_requirement_with_a_fix(tmp_path: Path) -> None:
    from solostudio import doctor

    s = Settings(engine="mock")
    s.video.repo = tmp_path / "no-ltx-here"
    s.llm.base_url = "http://127.0.0.1:9/v1"
    s.music.base_url = "http://127.0.0.1:9"
    rows = {name: (ok, detail, fix) for name, ok, detail, fix in await doctor.checks(s)}
    assert {"ffmpeg", "uv", "Stills (mflux, FLUX)", "Video (ltx-2-mlx, LTX)", "Music (ACE Music)",
            "Assistant (language model)"} <= set(rows)
    ok, detail, fix = rows["Video (ltx-2-mlx, LTX)"]
    assert not ok and "no-ltx-here" in detail and "git clone https://github.com/dgrauet/ltx-2-mlx" in fix
    ok, detail, fix = rows["Assistant (language model)"]
    assert not ok and "mtplx" in fix  # mock engine: the app does not start it itself


async def test_language_model_is_stopped_only_when_the_render_does_not_fit_beside_it(monkeypatch) -> None:
    from solostudio import llmhost
    from solostudio.engine import memory
    from solostudio.engine.real import RealEngine

    assert memory.fits_beside_llm(11.0, 9.0) and not memory.fits_beside_llm(10.0, 9.0)  # 2 GB kept free
    assert not memory.fits_beside_llm(None, 1.0)

    slept: list[str] = []

    async def reachable(_s) -> bool:
        return not slept

    async def sleep(_s) -> bool:
        if slept:  # like the real one: nothing to stop when it is not running
            return False
        slept.append("sleep")
        return True

    monkeypatch.setattr(llmhost, "physical_gb", lambda: 48.0)
    monkeypatch.setattr(llmhost, "reachable", reachable)
    monkeypatch.setattr(llmhost, "sleep", sleep)
    free = {"gb": 11.0}  # with the model loaded; stopping it frees 28 GB
    monkeypatch.setattr(memory, "available_gb", lambda: free["gb"] + (28.0 if slept else 0.0))
    engine = RealEngine(Settings())

    await engine._make_room(6.2, "this still")  # fits beside the model: it stays
    assert slept == []
    await engine._make_room(18.0, "this clip")  # does not: the model goes, then it fits
    assert slept == ["sleep"]
    await engine._make_room(18.0, "this clip")  # already stopped: nothing to stop
    assert slept == ["sleep"]


async def test_a_second_model_server_is_never_started_while_one_is_loading(monkeypatch, tmp_path: Path) -> None:
    import os

    from solostudio import llmhost

    monkeypatch.setattr(llmhost, "PID_PATH", tmp_path / "llm-server.pid")
    monkeypatch.setattr(llmhost, "LOG_PATH", tmp_path / "llm-server.log")
    s = Settings()
    s.llm.start_command = ["true"]
    s.llm.start_timeout_s = 240
    assert not llmhost.starting(s)  # nothing was launched
    llmhost._mark_starting(os.getpid())  # another process of the app launched one a moment ago
    assert llmhost.starting(s)

    launched: list[list[str]] = []
    monkeypatch.setattr(llmhost.subprocess, "Popen", lambda cmd, **_kw: launched.append(cmd))
    answers = iter([False, False, False, True])  # it comes up while we wait

    async def reachable(_s, _timeout: float = 1.5) -> bool:
        return next(answers, True)

    async def no_wait(_seconds: float) -> None:
        return None

    monkeypatch.setattr(llmhost, "reachable", reachable)
    monkeypatch.setattr(llmhost.asyncio, "sleep", no_wait)
    assert await llmhost.wake(s) is True
    assert launched == []  # waited for the one that was loading

    (tmp_path / "llm-server.pid").write_text("999999 0")  # an old launch whose process is gone
    assert not llmhost.starting(s)


def test_still_memory_estimate_matches_what_was_measured(tmp_path: Path) -> None:
    from PIL import Image

    from solostudio.engine import memory

    def req(w: int, h: int, refs: list[Path]) -> StillRequest:
        return StillRequest(prompt="x", width=w, height=h, seed=1, model="m",
                            ref_ids=[p.stem for p in refs], ref_paths=refs)

    refs = []
    for name in ("a", "b"):
        Image.new("RGB", (512, 512)).save(tmp_path / f"{name}.png")
        refs.append(tmp_path / f"{name}.png")
    assert memory.still_need_gb(req(768, 432, [])) == pytest.approx(8.2, abs=0.4)
    assert memory.still_need_gb(req(1280, 720, [])) == pytest.approx(13.0, abs=0.4)
    assert memory.still_need_gb(req(768, 432, refs)) == pytest.approx(11.0, abs=0.4)
    # A reference that cannot be read counts as a full-size one, never as nothing.
    assert memory.still_need_gb(req(768, 432, [tmp_path / "gone.png"])) > memory.still_need_gb(req(768, 432, []))


async def test_what_a_render_really_took_is_recorded_next_to_the_estimate(monkeypatch, tmp_path: Path) -> None:
    import asyncio
    import json

    from solostudio.engine import memory

    free = iter([30.0, 22.0, 11.5, 29.0])
    monkeypatch.setattr(memory, "available_gb", lambda: next(free, 29.0))
    monkeypatch.setattr(memory, "MEASURED_LOG", tmp_path / "memory.jsonl")
    real_sleep = asyncio.sleep

    async def quick(_seconds: float) -> None:
        await real_sleep(0.01)

    monkeypatch.setattr(memory.asyncio, "sleep", quick)
    async with memory.measured("clip", 35.9, width=1024, height=576, frames=177):
        await real_sleep(0.08)
    row = json.loads((tmp_path / "memory.jsonl").read_text())
    assert row["took_gb"] == 18.5 and row["estimated_gb"] == 35.9 and row["frames"] == 177
