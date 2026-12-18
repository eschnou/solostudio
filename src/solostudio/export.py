"""Assemble a film into one mp4 with ffmpeg.

Two passes:

1. Every shot becomes a *segment*: exactly its frames at the output size and fps,
   H.264 (near-lossless, fast preset) + PCM stereo 48 kHz in a .mov. The source is
   the best take for the quality (a clip trimmed to its slot, else the still with a
   slow push-in, else a "missing shot" card). Fade transitions are baked into the
   segments on both sides of the cut. Segments are cached in
   `cache/segments/<hash>.mov`, so re-exporting after a title or mix change only
   redoes pass 2.
2. Segments are concatenated (concat demuxer, no re-encode until the filter graph),
   title PNGs overlaid with alpha fades, film fades applied, the clip ambience mixed
   with the music, limited, and the result encoded to H.264 (VideoToolbox, falling
   back to libx264) + AAC with `+faststart`.

Frame accounting: shot boundaries are placed at round(t × fps) of their cumulative
start, so the total is always round(total_duration × fps) frames.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import shutil
import tempfile
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from PIL import Image

from . import timing
from .engine.base import EngineError, Progress
from .media import call_progress, probe, run_ffmpeg
from .models import Film, ProjectView, Shot
from .titles import RENDERER_VERSION as TITLES_VERSION
from .titles import render_card, render_title

log = logging.getLogger("solostudio.export")

# Bump when segment rendering changes: cached segments are then rebuilt.
SEGMENT_VERSION = 2
SEGMENT_EXT = ".mov"
SAMPLE_RATE = 48_000
TRANSITION_S = 0.4  # length of each half of a fade-through-black transition
AMBIENCE_DIP = 0.3  # ambience level at the cut of a fade transition
PUSH_IN = 0.06  # zoom gained over a still-only shot
LIMIT = 0.89  # limiter ceiling (≈ -1 dBFS)

_videotoolbox_ok: bool | None = None  # learned on first export


@dataclass
class _Segment:
    shot: Shot
    kind: Literal["clip", "still", "card"]
    source: Path | None
    asset_id: str | None
    frames: int
    fade_in: float
    fade_out: float

    def duration(self, fps: int) -> float:
        return self.frames / fps


def frame_plan(film: Film) -> list[int]:
    """Frames of each shot such that boundaries sit at round(cumulative start × fps)."""
    fps = film.render.fps
    out: list[int] = []
    t = 0.0
    prev = 0
    for shot in film.storyboard.shots:
        t += shot.duration_s
        edge = round(timing.round_time(t) * fps)
        out.append(max(1, edge - prev))
        prev += out[-1]
    return out


def _pick_source(
    view: ProjectView, shot: Shot, quality: str, project_dir: Path
) -> tuple[Literal["clip", "still", "card"], str | None, Path | None]:
    status = view.status.shots.get(shot.id)
    if status is None:
        return "card", None, None
    order = [("clip", status.draft), ("clip", status.final)]
    if quality == "final":
        order.reverse()
    order.append(("still", status.still))
    for kind, slot in order:
        if slot.asset_id and slot.state in ("ready", "stale"):
            asset = view.assets.get(slot.asset_id)
            if asset is None:
                continue
            path = project_dir / asset.file
            if path.exists():
                return kind, asset.id, path  # type: ignore[return-value]
            log.warning("asset %s file missing: %s", asset.id, path)
    return "card", None, None


def _plan(view: ProjectView, quality: str, project_dir: Path) -> list[_Segment]:
    film = view.film
    fps = film.render.fps
    shots = film.storyboard.shots
    frames = frame_plan(film)
    segs: list[_Segment] = []
    for i, (shot, n) in enumerate(zip(shots, frames)):
        kind, asset_id, path = _pick_source(view, shot, quality, project_dir)
        dur = n / fps
        half = min(TRANSITION_S, dur / 2)
        fade_in = half if shot.transition == "fade" else 0.0
        nxt = shots[i + 1] if i + 1 < len(shots) else None
        fade_out = half if nxt is not None and nxt.transition == "fade" else 0.0
        segs.append(_Segment(shot, kind, path, asset_id, n, fade_in, fade_out))
    return segs


def _segment_hash(seg: _Segment, width: int, height: int, fps: int) -> str:
    key: dict[str, Any] = {
        "v": SEGMENT_VERSION,
        "kind": seg.kind,
        "asset": seg.asset_id,
        "frames": seg.frames,
        "size": [width, height],
        "fps": fps,
        "fade": [round(seg.fade_in, 4), round(seg.fade_out, 4)],
    }
    if seg.source is not None:
        st = seg.source.stat()
        key["file"] = [seg.source.name, st.st_size, int(st.st_mtime)]
    if seg.kind == "card":
        key["card"] = [seg.shot.title, seg.shot.description, TITLES_VERSION]
    return hashlib.sha256(json.dumps(key, sort_keys=True).encode()).hexdigest()[:20]


def _fmt(x: float) -> str:
    return f"{x:.4f}".rstrip("0").rstrip(".") or "0"


def _video_fades(seg: _Segment, fps: int) -> str:
    out = ""
    dur = seg.duration(fps)
    if seg.fade_in > 0:
        out += f",fade=t=in:st=0:d={_fmt(seg.fade_in)}"
    if seg.fade_out > 0:
        out += f",fade=t=out:st={_fmt(dur - seg.fade_out)}:d={_fmt(seg.fade_out)}"
    return out


def _audio_dip(seg: _Segment, fps: int) -> str:
    """Lower (not mute) the ambience around fade transitions."""
    terms = []
    dur = seg.duration(fps)
    low = AMBIENCE_DIP
    if seg.fade_in > 0:
        terms.append(f"{low}+{1 - low}*t/{_fmt(seg.fade_in)}")
    if seg.fade_out > 0:
        terms.append(f"{low}+{1 - low}*({_fmt(dur)}-t)/{_fmt(seg.fade_out)}")
    if not terms:
        return ""
    expr = "1"
    for term in terms:
        expr = f"min({expr},{term})"
    return f",volume='{expr}':eval=frame"


def _cover(
    img: Image.Image, width: int, height: int
) -> tuple[Image.Image, tuple[float, float, float, float]]:
    """The image (RGB) and the float box of it that covers the output aspect, centred."""
    img = img.convert("RGB")
    iw, ih = img.size
    target = width / height
    if iw / ih > target:
        cw, ch = ih * target, float(ih)
    else:
        cw, ch = float(iw), iw / target
    x0, y0 = (iw - cw) / 2, (ih - ch) / 2
    return img, (x0, y0, x0 + cw, y0 + ch)


async def _push_in_frames(src: Path, n: int, width: int, height: int, push: float) -> AsyncIterator[bytes]:
    """Frames of a slow centred zoom (1 → 1+push). Each frame is resampled from the
    source with a sub-pixel crop box, so the motion is perfectly smooth (zoompan
    snaps its crop to whole pixels, which shows as jitter on a slow push)."""
    img, (x0, y0, x1, y1) = await asyncio.to_thread(lambda: _cover(Image.open(src), width, height))
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    cw, ch = x1 - x0, y1 - y0
    static: bytes | None = None
    batch = 8

    def render(indices: range) -> bytes:
        out = bytearray()
        for i in indices:
            z = 1.0 + push * (i / max(1, n - 1))
            hw, hh = cw / z / 2, ch / z / 2
            box = (cx - hw, cy - hh, cx + hw, cy + hh)
            out += img.resize((width, height), Image.Resampling.BICUBIC, box=box).tobytes()
        return bytes(out)

    if push == 0:
        static = await asyncio.to_thread(render, range(1))
        for _ in range(n):
            yield static
        return
    for start in range(0, n, batch):
        yield await asyncio.to_thread(render, range(start, min(n, start + batch)))


def _segment_args(
    seg: _Segment, src: Path, has_audio: bool, width: int, height: int, fps: int, out: Path
) -> list[str]:
    n = seg.frames
    dur = seg.duration(fps)
    samples = round(dur * SAMPLE_RATE)
    fades = _video_fades(seg, fps)
    tail = f"trim=end_frame={n},setpts=PTS-STARTPTS{fades},format=yuv420p[v]"
    args: list[str] = []
    if seg.kind == "clip":
        args += ["-i", str(src)]
        args += ["-f", "lavfi", "-t", _fmt(dur + 0.1), "-i", f"anullsrc=r={SAMPLE_RATE}:cl=stereo"]
        vf = (
            f"[0:v]scale={width}:{height}:force_original_aspect_ratio=increase:flags=lanczos,"
            f"crop={width}:{height},setsar=1,fps={fps},"
            f"tpad=stop_mode=clone:stop_duration={_fmt(dur)},{tail}"
        )
        a_in = "[0:a]" if has_audio else "[1:a]"
    else:
        # Frames come from Python (see _push_in_frames) as raw RGB on stdin.
        args += ["-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{width}x{height}", "-framerate", str(fps)]
        args += ["-i", "pipe:0"]
        args += ["-f", "lavfi", "-t", _fmt(dur + 0.1), "-i", f"anullsrc=r={SAMPLE_RATE}:cl=stereo"]
        vf = f"[0:v]setsar=1,{tail}"
        a_in = "[1:a]"
    af = (
        f"{a_in}aresample={SAMPLE_RATE},aformat=sample_fmts=fltp:channel_layouts=stereo,"
        f"apad,atrim=end_sample={samples},asetpts=PTS-STARTPTS{_audio_dip(seg, fps)}[a]"
    )
    args += ["-filter_complex", f"{vf};{af}", "-map", "[v]", "-map", "[a]"]
    args += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "12", "-pix_fmt", "yuv420p", "-g", str(fps)]
    args += ["-c:a", "pcm_s16le", "-ar", str(SAMPLE_RATE), "-ac", "2", "-f", "mov", str(out)]
    return args


async def _build_segment(
    seg: _Segment,
    project_dir: Path,
    tmp_dir: Path,
    width: int,
    height: int,
    fps: int,
    progress: Progress | None,
    span: tuple[float, float],
) -> Path:
    seg_dir = project_dir / "cache" / "segments"
    seg_dir.mkdir(parents=True, exist_ok=True)
    out = seg_dir / f"{_segment_hash(seg, width, height, fps)}{SEGMENT_EXT}"
    if out.exists() and out.stat().st_size > 0:
        await call_progress(progress, span[1], f"Shot {seg.shot.title or seg.shot.id}: cached")
        return out
    if seg.kind == "card":
        card = tmp_dir / f"card-{seg.shot.id}.png"
        heading = seg.shot.title or "Untitled shot"
        await asyncio.to_thread(render_card, heading, seg.shot.description, width, height, card)
        src = card
    else:
        assert seg.source is not None
        src = seg.source
    has_audio = seg.kind == "clip" and bool((await probe(src)).get("has_audio"))
    tmp = tmp_dir / f"seg-{out.stem}{SEGMENT_EXT}"
    label = seg.shot.title or seg.shot.id
    frames = None
    if seg.kind != "clip":
        push = PUSH_IN if seg.kind == "still" else 0.0
        frames = _push_in_frames(src, seg.frames, width, height, push)
    await run_ffmpeg(
        _segment_args(seg, src, has_audio, width, height, fps, tmp),
        duration_s=seg.duration(fps),
        progress=progress,
        message=f"Preparing shot: {label}",
        span=span,
        stdin=frames,
    )
    os.replace(tmp, out)
    return out


def _concat_list(paths: list[Path], dest: Path) -> None:
    lines = []
    for p in paths:
        escaped = str(p.resolve()).replace("'", "'\\''")
        lines.append(f"file '{escaped}'")
    dest.write_text("\n".join(lines) + "\n")


def _bitrate(width: int, height: int, fps: int, quality: str) -> int:
    # Generous on purpose: the pictures are small (768x448) and grainy, and the export
    # is the master. Final ≈ 5 Mbit/s at standard, ≈ 8.5 Mbit/s at high.
    bpp = 0.2 if quality == "draft" else 0.6
    return max(1_500_000, int(width * height * fps * bpp))


def _prune_segments(seg_dir: Path, keep: list[Path], max_age_s: float = 2 * 86400) -> None:
    """Drop cached segments no export has used for a while (they are large, near-lossless files)."""
    now = time.time()
    used = {p.resolve() for p in keep}
    for path in seg_dir.glob(f"*{SEGMENT_EXT}"):
        try:
            st = path.stat()
            if path.resolve() in used:
                os.utime(path, (now, st.st_mtime))  # reuse counts as use (access time only)
            elif now - max(st.st_atime, st.st_mtime) > max_age_s:
                path.unlink()
        except OSError:
            pass


async def _final_pass(
    view: ProjectView,
    project_dir: Path,
    segments: list[Path],
    tmp_dir: Path,
    width: int,
    height: int,
    quality: str,
    out: Path,
    progress: Progress | None,
) -> None:
    film = view.film
    fps = film.render.fps
    total_frames = sum(frame_plan(film))
    total = total_frames / fps
    samples = round(total * SAMPLE_RATE)

    concat = tmp_dir / "segments.txt"
    _concat_list(segments, concat)
    inputs: list[str] = ["-f", "concat", "-safe", "0", "-i", str(concat)]
    graph: list[str] = []
    next_input = 1

    # Picture: film fades, then titles on top (titles fade by themselves).
    vchain = "[0:v]setpts=PTS-STARTPTS"
    if film.mix.fade_in_s > 0:
        vchain += f",fade=t=in:st=0:d={_fmt(min(film.mix.fade_in_s, total))}"
    if film.mix.fade_out_s > 0:
        d = min(film.mix.fade_out_s, total)
        vchain += f",fade=t=out:st={_fmt(total - d)}:d={_fmt(d)}"
    graph.append(vchain + "[v0]")
    vlabel = "v0"

    title_dir = project_dir / "cache" / "titles"
    for i, title in enumerate(film.titles):
        start = timing.title_start(film, title.shot, title.start_s)
        end = min(start + title.duration_s, total)
        if start >= total - 1e-3 or end - start < 1 / fps:
            continue
        png = await asyncio.to_thread(render_title, title, width, height, title_dir)
        inputs += ["-loop", "1", "-framerate", str(fps), "-t", _fmt(end + 1 / fps), "-i", str(png)]
        f = min(title.fade_s, (end - start) / 2)
        chain = f"[{next_input}:v]format=rgba"
        if f > 0:
            chain += f",fade=t=in:st={_fmt(start)}:d={_fmt(f)}:alpha=1"
            chain += f",fade=t=out:st={_fmt(end - f)}:d={_fmt(f)}:alpha=1"
        graph.append(chain + f"[t{i}]")
        graph.append(
            f"[{vlabel}][t{i}]overlay=0:0:eof_action=pass:enable='between(t,{_fmt(start)},{_fmt(end)})'[vt{i}]"
        )
        vlabel = f"vt{i}"
        next_input += 1
    graph.append(f"[{vlabel}]trim=end_frame={total_frames},format=yuv420p[vout]")

    # Sound: ambience (from the segments) + music, no normalisation, limited.
    graph.append(f"[0:a]volume={_fmt(film.mix.ambience_gain)}[amb]")
    music_label = None
    music_slot = view.status.music
    music_asset = view.assets.get(music_slot.asset_id) if music_slot.asset_id else None
    music_path = project_dir / music_asset.file if music_asset else None
    if music_path is not None and music_path.exists() and music_slot.state in ("ready", "stale"):
        offset = film.soundtrack.offset_s
        if offset > 0:
            inputs += ["-ss", _fmt(offset)]
        inputs += ["-i", str(music_path)]
        chain = f"[{next_input}:a]aresample={SAMPLE_RATE},aformat=sample_fmts=fltp:channel_layouts=stereo"
        if offset < 0:
            ms = round(-offset * 1000)
            chain += f",adelay={ms}|{ms}"
        chain += f",volume={_fmt(film.mix.music_gain)},apad,atrim=end_sample={samples}"
        graph.append(chain + "[mus]")
        music_label = "mus"
        next_input += 1
    if music_label:
        graph.append(
            f"[amb][{music_label}]amix=inputs=2:normalize=0:duration=first:dropout_transition=0[mix]"
        )
    else:
        graph.append("[amb]anull[mix]")
    achain = f"[mix]alimiter=limit={LIMIT}:level=0:latency=1"
    if film.mix.fade_in_s > 0:
        achain += f",afade=t=in:st=0:d={_fmt(min(film.mix.fade_in_s, total))}"
    if film.mix.fade_out_s > 0:
        d = min(film.mix.fade_out_s, total)
        achain += f",afade=t=out:st={_fmt(total - d)}:d={_fmt(d)}"
    achain += f",apad,atrim=end_sample={samples}[aout]"
    graph.append(achain)

    common = inputs + ["-filter_complex", ";".join(graph), "-map", "[vout]", "-map", "[aout]"]
    audio = ["-c:a", "aac", "-b:a", "192k", "-ar", str(SAMPLE_RATE), "-ac", "2"]
    tail = ["-r", str(fps), "-movflags", "+faststart", "-f", "mp4", str(out)]
    bitrate = _bitrate(width, height, fps, quality)
    vt = [
        "-c:v", "h264_videotoolbox", "-b:v", str(bitrate), "-maxrate", str(int(bitrate * 1.5)),
        "-bufsize", str(bitrate * 2), "-profile:v", "high", "-pix_fmt", "yuv420p", "-tag:v", "avc1",
    ]  # fmt: skip
    x264 = [
        "-c:v", "libx264", "-preset", "medium" if quality == "final" else "veryfast",
        "-crf", "18" if quality == "final" else "21", "-pix_fmt", "yuv420p", "-tag:v", "avc1",
    ]  # fmt: skip

    global _videotoolbox_ok
    span = (0.5, 1.0)
    message = "Assembling film"
    if _videotoolbox_ok is not False:
        try:
            await run_ffmpeg(common + vt + audio + tail, duration_s=total, progress=progress, message=message,
                             span=span)  # fmt: skip
            _videotoolbox_ok = True
            return
        except EngineError as e:
            if _videotoolbox_ok:
                raise
            log.warning("h264_videotoolbox failed, falling back to libx264: %s", e)
            _videotoolbox_ok = False
            out.unlink(missing_ok=True)
    await run_ffmpeg(
        common + x264 + audio + tail, duration_s=total, progress=progress, message=message, span=span
    )


async def export_film(
    view: ProjectView,
    project_dir: Path,
    quality: Literal["draft", "final"],
    output: Path,
    progress: Progress | None = None,
) -> dict:
    """Assemble the film to `output` (mp4). Returns meta {width, height, fps, duration_s, has_audio}."""
    film = view.film
    if not film.storyboard.shots:
        raise EngineError("The film has no shots to export")
    project_dir = Path(project_dir)
    output = Path(output)
    width, height = timing.resolution(film, "draft") if quality == "draft" else timing.canvas(film)
    fps = film.render.fps

    (project_dir / "cache").mkdir(parents=True, exist_ok=True)
    output.parent.mkdir(parents=True, exist_ok=True)
    tmp_dir = Path(tempfile.mkdtemp(prefix="export-", dir=project_dir / "cache"))
    tmp_out = output.with_name(f".{output.stem}.part{output.suffix or '.mp4'}")
    try:
        segs = _plan(view, quality, project_dir)
        total_frames = sum(s.frames for s in segs)
        paths: list[Path] = []
        done = 0
        for seg in segs:
            lo = 0.5 * done / total_frames
            done += seg.frames
            hi = 0.5 * done / total_frames
            paths.append(
                await _build_segment(seg, project_dir, tmp_dir, width, height, fps, progress, (lo, hi))
            )
        await _final_pass(view, project_dir, paths, tmp_dir, width, height, quality, tmp_out, progress)
        os.replace(tmp_out, output)
        _prune_segments(project_dir / "cache" / "segments", keep=paths)
    finally:
        tmp_out.unlink(missing_ok=True)
        shutil.rmtree(tmp_dir, ignore_errors=True)

    info = await probe(output)
    await call_progress(progress, 1.0, "Export ready")
    return {
        "width": info.get("width", width),
        "height": info.get("height", height),
        "fps": fps,
        "duration_s": round(info.get("duration_s", total_frames / fps), 3),
        "has_audio": bool(info.get("has_audio")),
    }
