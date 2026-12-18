from __future__ import annotations

import asyncio
import os
import subprocess
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from solostudio import timing
from solostudio.export import _pick_source, export_film, frame_plan
from solostudio.media import probe_sync
from solostudio.models import (
    Asset,
    Brief,
    Film,
    Mix,
    ProjectStatus,
    ProjectView,
    Shot,
    ShotStatus,
    Slot,
    Soundtrack,
    Storyboard,
    Title,
)

# Set SOLOSTUDIO_TEST_SCRATCH=/some/dir to keep a few frames of the test export to look at.
SCRATCH = Path(os.environ["SOLOSTUDIO_TEST_SCRATCH"]) if os.environ.get("SOLOSTUDIO_TEST_SCRATCH") else None


def _ff(*args: str) -> None:
    subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", *args], check=True)


def make_still(path: Path, w: int, h: int, seed: int = 0) -> None:
    """A photo-like still: smooth gradient sky, darker ground, a bright 'sun'."""
    path.parent.mkdir(parents=True, exist_ok=True)
    y = np.linspace(0, 1, h)[:, None]
    x = np.linspace(0, 1, w)[None, :]
    rgb = np.stack(
        [
            (90 + 120 * (1 - y) + 40 * x + seed * 20) * np.ones_like(x),
            (80 + 100 * (1 - y)) * np.ones_like(x),
            (140 + 80 * (1 - y) - 50 * x) * np.ones_like(x),
        ],
        -1,
    )
    rgb[int(h * 0.65) :] *= 0.4
    sun = ((x - 0.7) ** 2 * (w / h) ** 2 + (y - 0.35) ** 2) < 0.006
    rgb[sun] = 250
    # grid lines make the push-in visible in frame grabs
    rgb[::40, :] *= 0.85
    rgb[:, ::40] *= 0.85
    Image.fromarray(np.clip(rgb, 0, 255).astype("uint8")).save(path)


def make_clip(path: Path, w: int, h: int, frames: int, audio: bool = True, freq: int = 440) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    args = ["-f", "lavfi", "-i", f"testsrc2=size={w}x{h}:rate=24"]
    if audio:
        args += ["-f", "lavfi", "-i", f"sine=frequency={freq}:sample_rate=44100"]
    args += ["-frames:v", str(frames), "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"]
    if audio:
        args += ["-c:a", "aac", "-t", f"{frames / 24:.3f}", "-ac", "1"]
    _ff(*args, str(path))


def make_music(path: Path, seconds: float) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    _ff(
        "-f", "lavfi", "-i", f"sine=frequency=220:sample_rate=44100:duration={seconds}", "-ac", "2", str(path)
    )


def asset(aid: str, kind: str, file: str, owner: str | None = None, quality: str | None = None) -> Asset:
    return Asset(id=aid, kind=kind, owner=owner, quality=quality, input_hash=aid, file=file)


def ready(aid: str | None) -> Slot:
    return Slot(state="ready", asset_id=aid) if aid else Slot()


def check_output(path: Path, film: Film, size: tuple[int, int]) -> dict:
    info = probe_sync(path)
    fps = film.render.fps
    assert (info["width"], info["height"]) == size
    assert abs(info["fps"] - fps) < 0.01
    assert abs(info["duration_s"] - timing.total_duration(film)) <= 1 / fps + 1e-3
    assert info["has_audio"]
    return info


def frames_of(path: Path) -> int:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0", "-show_entries",
         "stream=nb_read_frames", "-of", "csv=p=0", str(path)],
        capture_output=True, text=True, check=True,
    )  # fmt: skip
    return int(out.stdout.strip())


def grab(path: Path, t: float, dest: Path) -> Image.Image:
    dest.parent.mkdir(parents=True, exist_ok=True)
    _ff("-ss", f"{t:.3f}", "-i", str(path), "-frames:v", "1", str(dest))
    return Image.open(dest).convert("RGB")


def max_volume_db(path: Path, start: float, dur: float) -> float:
    out = subprocess.run(
        ["ffmpeg", "-hide_banner", "-ss", f"{start}", "-t", f"{dur}", "-i", str(path), "-vn",
         "-af", "volumedetect", "-f", "null", "-"],
        capture_output=True, text=True, check=False,
    )  # fmt: skip
    for line in out.stderr.splitlines():
        if "max_volume" in line:
            return float(line.split("max_volume:")[1].split("dB")[0])
    return -120.0


# ───────────────────────────── tests ─────────────────────────────


def test_frame_plan_matches_total():
    film = Film(id="f", storyboard=Storyboard(shots=[Shot(duration_s=d) for d in (1.33, 1.33, 1.34, 2.01)]))
    frames = frame_plan(film)
    assert sum(frames) == round(timing.total_duration(film) * 24)
    film.render.fps = 30
    assert sum(frame_plan(film)) == round(timing.total_duration(film) * 30)


async def test_stills_only_draft(tmp_path):
    shots = [Shot(id=f"s{i}", title=f"Shot {i}", duration_s=d) for i, d in enumerate((1.0, 1.5, 1.25))]
    film = Film(id="f1", brief=Brief(aspect="16:9"), storyboard=Storyboard(shots=shots))
    w, h = timing.canvas(film)
    assets, status = {}, {}
    for i, shot in enumerate(shots):
        f = f"stills/{shot.id}/st_{i}.png"
        make_still(tmp_path / f, w, h, seed=i)
        assets[f"st_{i}"] = asset(f"st_{i}", "still", f, shot.id)
        status[shot.id] = ShotStatus(still=ready(f"st_{i}"))
    view = ProjectView(film=film, assets=assets, status=ProjectStatus(shots=status))

    seen: list[float] = []
    out = tmp_path / "exports" / "a.mp4"
    meta = await export_film(view, tmp_path, "draft", out, progress=lambda f, m: seen.append(f))
    check_output(out, film, timing.resolution(film, "draft"))
    assert frames_of(out) == 90
    assert meta["width"] == 576 and meta["height"] == 320 and meta["fps"] == 24 and meta["has_audio"]
    assert seen and seen[-1] == 1.0 and seen == sorted(seen)
    assert not list(out.parent.glob(".*"))
    # Push-in: the last frame of a still shot is zoomed relative to its first.
    a = np.asarray(grab(out, 0.0, tmp_path / "g0.png"), dtype=np.float32)
    b = np.asarray(grab(out, 0.95, tmp_path / "g1.png"), dtype=np.float32)
    assert np.abs(a - b).mean() > 0.5


@pytest.fixture
def mixed_project(tmp_path) -> ProjectView:
    shots = [
        Shot(id="s_a", title="Opening", duration_s=1.5),
        Shot(id="s_b", title="Draft only", duration_s=1.0, transition="fade"),
        Shot(id="s_c", title="Still only", duration_s=1.2, transition="fade"),
        Shot(id="s_d", title="The keeper climbs", description="Nothing rendered yet for this one.",
             duration_s=1.0),
    ]  # fmt: skip
    film = Film(
        id="f2",
        brief=Brief(aspect="16:9"),
        storyboard=Storyboard(shots=shots),
        soundtrack=Soundtrack(offset_s=1.0),
        mix=Mix(fade_in_s=0.3, fade_out_s=0.5),
        titles=[
            Title(id="t_abs", text="The Last Lighthouse", font="serif", start_s=0.1, duration_s=1.2, scrim=True),
            Title(id="t_shot", text="Marta\nKeeper", kind="lower_third", position="lower_left", shot="s_c",
                  start_s=0.1, duration_s=0.9, fade_s=0.2),
            Title(id="t_late", text="The end", start_s=4.4, duration_s=3.0),  # clipped to the film
            Title(id="t_out", text="never shown", start_s=20.0, duration_s=1.0),
        ],
    )  # fmt: skip
    fw, fh = timing.canvas(film)
    dw, dh = timing.resolution(film, "draft")
    d = tmp_path
    make_still(d / "stills/s_a/st_a.png", fw, fh, 0)
    make_still(d / "stills/s_b/st_b.png", fw, fh, 1)
    make_still(d / "stills/s_c/st_c.png", fw, fh, 2)
    make_clip(d / "clips/s_a/cd_a.mp4", dw, dh, 41, freq=330)
    make_clip(d / "clips/s_a/cf_a.mp4", fw, fh, 41, freq=550)
    make_clip(d / "clips/s_b/cd_b.mp4", dw, dh, 25, audio=False)
    make_music(d / "music/mu_1.flac", 3.0)
    assets = {
        a.id: a
        for a in [
            asset("st_a", "still", "stills/s_a/st_a.png", "s_a"),
            asset("st_b", "still", "stills/s_b/st_b.png", "s_b"),
            asset("st_c", "still", "stills/s_c/st_c.png", "s_c"),
            asset("cd_a", "clip", "clips/s_a/cd_a.mp4", "s_a", "draft"),
            asset("cf_a", "clip", "clips/s_a/cf_a.mp4", "s_a", "final"),
            asset("cd_b", "clip", "clips/s_b/cd_b.mp4", "s_b", "draft"),
            asset("mu_1", "music", "music/mu_1.flac"),
        ]
    }
    status = ProjectStatus(
        shots={
            "s_a": ShotStatus(
                still=ready("st_a"), draft=ready("cd_a"), final=Slot(state="stale", asset_id="cf_a")
            ),
            "s_b": ShotStatus(still=ready("st_b"), draft=ready("cd_b")),
            "s_c": ShotStatus(still=ready("st_c")),
            "s_d": ShotStatus(),
        },
        music=ready("mu_1"),
    )
    return ProjectView(film=film, assets=assets, status=status)


def test_pick_source_preference(mixed_project, tmp_path):
    film = mixed_project.film
    pick = {
        q: [_pick_source(mixed_project, s, q, tmp_path)[:2] for s in film.storyboard.shots]
        for q in ("draft", "final")
    }
    assert pick["final"] == [("clip", "cf_a"), ("clip", "cd_b"), ("still", "st_c"), ("card", None)]
    assert pick["draft"] == [("clip", "cd_a"), ("clip", "cd_b"), ("still", "st_c"), ("card", None)]


async def test_mixed_final_export(mixed_project, tmp_path):
    film = mixed_project.film
    out = tmp_path / "exports" / "final.mp4"
    meta = await export_film(mixed_project, tmp_path, "final", out)
    check_output(out, film, timing.canvas(film))
    assert frames_of(out) == round(timing.total_duration(film) * 24) == 113
    assert meta["duration_s"] == pytest.approx(4.7, abs=1 / 24)

    segs = sorted((tmp_path / "cache" / "segments").iterdir())
    assert len(segs) == 4
    titles = list((tmp_path / "cache" / "titles").glob("*.png"))
    assert len(titles) == 3  # the title past the end is never rendered
    assert not [p for p in (tmp_path / "cache").iterdir() if p.name.startswith("export-")]

    # Music is in the mix (the shot-b clip has no audio of its own).
    assert max_volume_db(out, 1.6, 0.6) > -30
    # Fade transition: the cut into s_b (t=1.5) dips to black.
    dark = np.asarray(grab(out, 1.5, tmp_path / "cut.png"), dtype=np.float32).mean()
    mid = np.asarray(grab(out, 1.0, tmp_path / "mid.png"), dtype=np.float32).mean()
    assert dark < 25 < mid

    if SCRATCH:
        SCRATCH.mkdir(parents=True, exist_ok=True)
        grab(out, 0.7, SCRATCH / "export_title_abs.png")
        grab(out, 3.0, SCRATCH / "export_title_shot.png")
        grab(out, 4.0, SCRATCH / "export_card.png")
        grab(out, 2.75, SCRATCH / "export_still.png")

    # Re-export: segments are reused untouched, output is rebuilt.
    stamps = {p.name: p.stat().st_mtime_ns for p in segs}
    film.titles[0].text = "A different title"
    out2 = tmp_path / "exports" / "final2.mp4"
    await export_film(mixed_project, tmp_path, "final", out2)
    after = sorted((tmp_path / "cache" / "segments").iterdir())
    assert {p.name: p.stat().st_mtime_ns for p in after} == stamps
    check_output(out2, film, timing.canvas(film))

    # A draft export uses the draft clip and draft size, with its own segments.
    out3 = tmp_path / "exports" / "draft.mp4"
    meta3 = await export_film(mixed_project, tmp_path, "draft", out3)
    assert (meta3["width"], meta3["height"]) == timing.resolution(film, "draft")
    check_output(out3, film, timing.resolution(film, "draft"))


async def test_silent_film_still_has_audio_track(tmp_path):
    film = Film(
        id="f3", brief=Brief(aspect="9:16"), storyboard=Storyboard(shots=[Shot(id="x", duration_s=1.0)])
    )
    view = ProjectView(film=film)  # no status at all: a card
    out = tmp_path / "o.mp4"
    meta = await export_film(view, tmp_path, "draft", out)
    assert meta["has_audio"]
    check_output(out, film, timing.resolution(film, "draft"))


async def test_cancel_kills_ffmpeg_and_cleans_up(tmp_path):
    shots = [Shot(id=f"c{i}", duration_s=10.0) for i in range(3)]
    film = Film(id="f4", brief=Brief(aspect="16:9"), storyboard=Storyboard(shots=shots))
    w, h = timing.canvas(film)
    make_still(tmp_path / "st.png", w, h)
    view = ProjectView(
        film=film,
        assets={"st": asset("st", "still", "st.png")},
        status=ProjectStatus(shots={s.id: ShotStatus(still=ready("st")) for s in shots}),
    )
    started = asyncio.Event()

    def progress(f: float, m: str) -> None:
        started.set()

    out = tmp_path / "exports" / "cancel.mp4"
    task = asyncio.create_task(export_film(view, tmp_path, "final", out, progress))
    await asyncio.wait_for(started.wait(), 30)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not out.exists()
    assert not list(out.parent.glob("*"))
    assert not [p for p in (tmp_path / "cache").iterdir() if p.name.startswith("export-")]
    seg_dir = tmp_path / "cache" / "segments"
    assert not seg_dir.exists() or not list(seg_dir.iterdir())
    ps = await asyncio.to_thread(
        subprocess.run, ["pgrep", "-f", str(tmp_path)], check=False, capture_output=True, text=True
    )
    assert ps.stdout.strip() == ""


def test_prune_segments_drops_only_old_unused(tmp_path):
    import os
    import time

    from solostudio.export import SEGMENT_EXT, _prune_segments

    used, old, recent = (tmp_path / f"{n}{SEGMENT_EXT}" for n in ("used", "old", "recent"))
    for p in (used, old, recent):
        p.write_bytes(b"x")
    long_ago = time.time() - 10 * 86400
    os.utime(used, (long_ago, long_ago))
    os.utime(old, (long_ago, long_ago))
    _prune_segments(tmp_path, keep=[used])
    assert used.exists() and recent.exists() and not old.exists()
    assert used.stat().st_mtime == pytest.approx(long_ago, abs=2)  # content stamp untouched
