"""ffmpeg / ffprobe helpers: run ffmpeg cancellably with progress, probe files,
compute waveform peaks."""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import json
import logging
import os
import subprocess
from collections import deque
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import numpy as np

from .engine.base import EngineError, Progress

log = logging.getLogger("solostudio.media")

FFMPEG = "ffmpeg"
FFPROBE = "ffprobe"
PEAK_BUCKETS = 1500
PEAK_RATE = 8000  # Hz used to decode audio for peaks


async def call_progress(progress: Progress | None, fraction: float, message: str = "") -> None:
    if progress is None:
        return
    r = progress(max(0.0, min(1.0, fraction)), message)
    if inspect.isawaitable(r):
        await r


async def run_ffmpeg(
    args: list[str],
    *,
    duration_s: float | None = None,
    progress: Progress | None = None,
    message: str = "",
    span: tuple[float, float] = (0.0, 1.0),
    stdin: AsyncIterator[bytes] | None = None,
) -> None:
    """Run `ffmpeg -y -hide_banner <args>`. Reports progress (mapped into `span`)
    by parsing `-progress pipe:1` against `duration_s`. Cancelling the awaiting task
    kills ffmpeg. Raises EngineError with the tail of stderr on failure.

    If `stdin` is given, its chunks are written to ffmpeg's standard input (use an
    input of `-i pipe:0`, e.g. raw frames); stdin is closed when it is exhausted."""
    cmd = [FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-progress", "pipe:1", *args]
    if stdin is None:
        cmd.insert(3, "-nostdin")
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdin=asyncio.subprocess.PIPE if stdin is not None else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    tail: deque[str] = deque(maxlen=20)

    async def write_in() -> None:
        assert proc.stdin and stdin is not None
        try:
            async for chunk in stdin:
                proc.stdin.write(chunk)
                await proc.stdin.drain()
        except (BrokenPipeError, ConnectionResetError):
            pass  # ffmpeg exited early; its exit code and stderr tell why
        finally:
            with contextlib.suppress(Exception):
                proc.stdin.close()

    async def read_err() -> None:
        assert proc.stderr
        async for raw in proc.stderr:
            line = raw.decode(errors="replace").rstrip()
            if line:
                tail.append(line)

    async def read_out() -> None:
        assert proc.stdout
        lo, hi = span
        async for raw in proc.stdout:
            line = raw.decode(errors="replace").strip()
            if duration_s and line.startswith("out_time_us="):
                try:
                    us = int(line.split("=", 1)[1])
                except ValueError:
                    continue
                frac = min(1.0, max(0.0, us / 1e6 / duration_s))
                await call_progress(progress, lo + (hi - lo) * frac, message)

    err_task = asyncio.create_task(read_err())
    in_task = asyncio.create_task(write_in()) if stdin is not None else None
    try:
        await read_out()
        code = await proc.wait()
        await err_task
        if in_task is not None:
            await in_task
    except asyncio.CancelledError:
        if in_task is not None:
            in_task.cancel()
        if proc.returncode is None:
            proc.kill()
            with contextlib.suppress(Exception):
                await asyncio.wait_for(proc.wait(), 5)
        err_task.cancel()
        raise
    if code != 0:
        raise EngineError("ffmpeg failed: " + ("\n".join(tail) or f"exit code {code}"))


def probe_sync(path: Path) -> dict[str, Any]:
    """{duration_s, width, height, fps, frames, has_audio, has_video, sample_rate}."""
    out = subprocess.run(
        [FFPROBE, "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)],
        capture_output=True,
        text=True,
        check=False,
    )
    if out.returncode != 0:
        raise EngineError(f"ffprobe failed on {path.name}: {out.stderr.strip()[-300:]}")
    data = json.loads(out.stdout or "{}")
    info: dict[str, Any] = {"has_audio": False, "has_video": False}
    fmt = data.get("format", {})
    if fmt.get("duration"):
        info["duration_s"] = float(fmt["duration"])
    for s in data.get("streams", []):
        if s.get("codec_type") == "video" and not info["has_video"]:
            info["has_video"] = True
            info["width"] = int(s.get("width", 0))
            info["height"] = int(s.get("height", 0))
            rate = s.get("avg_frame_rate") or s.get("r_frame_rate") or "0/1"
            num, _, den = rate.partition("/")
            try:
                info["fps"] = float(num) / float(den or 1) if float(den or 1) else 0.0
            except ValueError:
                info["fps"] = 0.0
            if s.get("nb_frames"):
                info["frames"] = int(s["nb_frames"])
        elif s.get("codec_type") == "audio" and not info["has_audio"]:
            info["has_audio"] = True
            info["sample_rate"] = int(s.get("sample_rate", 0) or 0)
            info["channels"] = int(s.get("channels", 0) or 0)
    return info


async def probe(path: Path) -> dict[str, Any]:
    return await asyncio.to_thread(probe_sync, path)


STRIP_FRAMES = 12  # frames in a clip's filmstrip (the web timeline relies on this number)
STRIP_HEIGHT = 96


def strip_path(path: Path) -> Path:
    return path.with_name(path.stem + ".strip.jpg")


def strip_sync(path: Path) -> Path:
    """A clip's filmstrip: STRIP_FRAMES frames spread evenly over the clip, side by
    side in one JPEG. Cached next to the clip as `<stem>.strip.jpg`."""
    cache = strip_path(path)
    if cache.exists() and cache.stat().st_size > 0:
        return cache
    info = probe_sync(path)
    duration = float(info.get("duration_s") or 0)
    if not info.get("has_video") or duration <= 0:
        raise EngineError(f"{path.name} has no picture to make a filmstrip from")
    tmp = cache.with_name(f".{cache.stem}.{os.getpid()}.part.jpg")
    # The first frame of each of STRIP_FRAMES equal parts of the clip, picked by
    # frame number (a frame-rate filter rounds, and can come out one frame short).
    total = int(info.get("frames") or round(duration * float(info.get("fps") or 24)))
    picks = sorted({min(max(total - 1, 0), i * total // STRIP_FRAMES) for i in range(STRIP_FRAMES)})
    chosen = "+".join(f"eq(n\\,{n})" for n in picks)
    vf = f"select='{chosen}',scale=-2:{STRIP_HEIGHT},tile={len(picks)}x1"
    out = subprocess.run(
        [FFMPEG, "-v", "error", "-y", "-i", str(path), "-an", "-vf", vf, "-fps_mode", "vfr", "-frames:v", "1",
         "-q:v", "5", str(tmp)],
        capture_output=True, text=True, check=False,
    )
    if out.returncode != 0 or not tmp.exists():
        tmp.unlink(missing_ok=True)
        raise EngineError(f"ffmpeg could not make a filmstrip of {path.name}: {out.stderr.strip()[-300:]}")
    os.replace(tmp, cache)
    return cache


async def strip(path: Path) -> Path:
    return await asyncio.to_thread(strip_sync, path)


def peaks_path(path: Path) -> Path:
    return path.with_name(path.stem + ".peaks.json")


def peaks_sync(path: Path, buckets: int = PEAK_BUCKETS) -> dict[str, Any]:
    """Waveform peaks of a media file's audio: {duration_s, peaks: [0..1]}.
    Cached next to the file as `<stem>.peaks.json`."""
    cache = peaks_path(path)
    if cache.exists() and cache.stat().st_mtime >= path.stat().st_mtime:
        try:
            return json.loads(cache.read_text())
        except (OSError, ValueError):
            pass
    out = subprocess.run(
        [
            FFMPEG,
            "-v",
            "error",
            "-i",
            str(path),
            "-vn",
            "-ac",
            "1",
            "-ar",
            str(PEAK_RATE),
            "-f",
            "s16le",
            "-",
        ],
        capture_output=True,
        check=False,
    )
    samples = np.frombuffer(out.stdout, dtype="<i2").astype(np.float32) / 32768.0
    duration = len(samples) / PEAK_RATE
    if len(samples) == 0:
        result = {"duration_s": 0.0, "peaks": []}
    else:
        n = min(buckets, len(samples))
        edges = np.linspace(0, len(samples), n + 1).astype(int)
        absval = np.abs(samples)
        peaks = np.maximum.reduceat(absval, edges[:-1])
        top = float(peaks.max()) or 1.0
        result = {"duration_s": round(duration, 3), "peaks": [round(float(p) / top, 3) for p in peaks]}
    tmp = cache.with_suffix(".tmp")
    tmp.write_text(json.dumps(result))
    tmp.replace(cache)
    return result


async def peaks(path: Path, buckets: int = PEAK_BUCKETS) -> dict[str, Any]:
    return await asyncio.to_thread(peaks_sync, path, buckets)
