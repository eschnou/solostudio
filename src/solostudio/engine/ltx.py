"""Clips with LTX-2.5 through ``ltx-2-mlx generate --distilled`` (image-to-video).

The distilled pipeline is two-stage: 8 ancestral steps at half resolution, a 2x
latent upsample, then 3 refine steps at full resolution, then the VAE decode
(+ audio + mux). Dimensions are snapped to multiples of 64, frames are 8k+1.

The shot's still is passed as ``--image PATH FRAME 1.0``: frame 0 (pinned as the
first frame), the midpoint or ``last`` (guides the model steers toward). The
CLI itself fits the image to the clip with an aspect-preserving resize and a
centre crop (``ltx_pipelines_mlx.utils.media_io.resize_and_center_crop``), so a
768x448 still conditions a 576x320 draft without distortion and no pre-fit is
needed here.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import uuid
from dataclasses import dataclass
from pathlib import Path

from ..config import VideoSettings
from . import calibration, proc
from .base import ClipRequest, ClipResult, EngineError, Progress
from .progress import Phase, PhaseProgress

# Draft recipe: makes a whole-film preview fast while still showing the motion and
# composition of each shot. Experiments at 576x320, 97 frames, q4, I2V, LLM loaded:
#   8 + 3 steps (full distilled tables)          59.3 s   reference
#   8 + 1 (--stage2-steps 1)                     44.1 s   same shot as the reference, a touch softer
#   4 + 1 (--stage1-steps 4 --stage2-steps 1)    31.7 s   clean, slightly softer; motion differs from
#                                                         8+3 at the same seed (identity holds)
#   4 + 1 with LTX2_COMPUTE_DTYPE=float16        31.7 s   no gain on M5
# TeaCache is refused on 2.5 packs and on --distilled. Peak Metal 13.8 GB in all four.
# A draft never matched its final anyway (q4 vs q8, other resolution), so 4 + 1.
DRAFT_STAGE1_STEPS = 4
DRAFT_STAGE2_STEPS = 1
DRAFT_FLAGS: list[str] = ["--stage1-steps", str(DRAFT_STAGE1_STEPS), "--stage2-steps", str(DRAFT_STAGE2_STEPS)]
DRAFT_ENV: dict[str, str] = {}

# Final recipe: the full distilled tables.
FINAL_STAGE1_STEPS = 8
FINAL_STAGE2_STEPS = 3
FINAL_FLAGS: list[str] = []
FINAL_ENV: dict[str, str] = {}

TOOL = "Video model (LTX-2.5)"

_TQDM = re.compile(r"^Denoising[^:]*:\s*(\d+)%\|[^|]*\|\s*(\d+)/(\d+)\s*\[[^\]]*?(?:,\s*([\d.]+)(s/it|it/s))?\]")
_STAGE = re.compile(r"^\[estimate\] denoising[^:]*:\s*(\d+) steps? x .*?over (\d+) video")
_PHASE = re.compile(r"^\[([^\]]+)\]\s*(\.\.\.|done)")
_SAVED = re.compile(r"^Saved to:\s*(.+)$")
_SNAP = re.compile(r"output will be (\d+)x(\d+)")


@dataclass
class LtxEvent:
    kind: str  # "phase" | "stage" | "step" | "saved" | "snap"
    phase: str = ""
    stage: int = 0
    done: int = 0
    total: int = 0
    unit_s: float | None = None
    tokens: int = 0
    text: str = ""


class LtxParser:
    """Stateful: denoising stages are numbered by the ``[estimate] ... N steps x``
    banner each stage prints, falling back to a reset of the tqdm counter."""

    def __init__(self) -> None:
        self.stage = 0
        self._last_done = -1
        self._banner_pending = False  # a stage banner was seen, its bar not yet

    def feed(self, line: str) -> LtxEvent | None:
        m = _TQDM.match(line)
        if m:
            done, total = int(m.group(2)), int(m.group(3))
            if self.stage == 0 or (not self._banner_pending and done == 0 and self._last_done > 0):
                self.stage += 1  # a bar without a banner: count it from the counter reset
            self._banner_pending = False
            self._last_done = done
            unit_s = None
            if m.group(4):
                rate = float(m.group(4))
                unit_s = rate if m.group(5) == "s/it" else (1.0 / rate if rate else None)
            return LtxEvent("step", stage=self.stage, done=done, total=total, unit_s=unit_s)
        m = _STAGE.match(line)
        if m:
            self.stage += 1
            self._last_done = -1
            self._banner_pending = True
            return LtxEvent("stage", stage=self.stage, total=int(m.group(1)), tokens=int(m.group(2)))
        m = _SAVED.match(line)
        if m:
            return LtxEvent("saved", text=m.group(1).strip())
        m = _PHASE.match(line)
        if m:
            name = m.group(1).lower()
            if m.group(2) != "...":
                return None
            if name.startswith("loading text encoder"):
                return LtxEvent("phase", phase="start")
            if name.startswith(("encoding prompt", "enhancing prompt")):
                return LtxEvent("phase", phase="encode")
            if name.startswith("loading transformer"):
                return LtxEvent("phase", phase="load")
            if name.startswith(("loading decoders", "decoding")):
                return LtxEvent("phase", phase="decode")
            return None
        m = _SNAP.search(line)
        if m:
            return LtxEvent("snap", text=f"{m.group(1)}x{m.group(2)}")
        return None


def is_draft(settings: VideoSettings, req: ClipRequest) -> bool:
    return req.model == settings.draft_model and req.model != settings.final_model


def recipe(settings: VideoSettings, req: ClipRequest) -> tuple[list[str], dict[str, str], int, int]:
    if is_draft(settings, req):
        return DRAFT_FLAGS, DRAFT_ENV, DRAFT_STAGE1_STEPS, DRAFT_STAGE2_STEPS
    return FINAL_FLAGS, FINAL_ENV, FINAL_STAGE1_STEPS, FINAL_STAGE2_STEPS


def still_frame(req: ClipRequest) -> str:
    """The frame the still is anchored on, as the CLI's FRAME_IDX."""
    if req.still_at == "end":
        return "last"
    if req.still_at == "middle":
        return str((req.frames - 1) // 2)
    return "0"


def build_command(settings: VideoSettings, req: ClipRequest, output: Path) -> list[str]:
    flags, _, _, _ = recipe(settings, req)
    cmd = [
        "uv", "run", "--project", str(Path(settings.repo).expanduser()),
        "ltx-2-mlx", "generate", "--distilled",
        "--model", req.model,
        "--prompt", req.prompt,
        "--image", str(req.still_path), still_frame(req), "1.0",
        "--width", str(req.width),
        "--height", str(req.height),
        "--frames", str(req.frames),
        "--frame-rate", str(req.fps),
        "--seed", str(req.seed),
    ]
    if settings.low_ram:
        cmd.append("--low-ram")
    if not req.audio:
        cmd.append("--no-audio")
    if req.negative_prompt.strip():
        # Normalized attention guidance. Measured on a 5 s final:
        # with "camera movement…" as the negative the background stays put while the
        # subject still acts, at no cost in time. (Anchoring the still as a weak last
        # frame also held the camera but made the action loop back to its first pose.)
        cmd += ["--nag", "--negative-prompt", req.negative_prompt.strip()]
    cmd += flags
    cmd += ["-o", str(output)]
    return cmd


def validate(req: ClipRequest) -> None:
    if req.width % 64 or req.height % 64:
        raise EngineError(
            f"Clip size {req.width}x{req.height} is not supported: the video model needs multiples of 64."
        )
    if req.frames < 9 or (req.frames - 1) % 8:
        raise EngineError(f"{req.frames} frames is not supported: the video model needs 8k+1 frames (e.g. 97, 121).")
    if not Path(req.still_path).exists():
        raise EngineError(f"The keyframe still is missing ({req.still_path}). Render the shot's still first.")


async def probe(path: Path) -> ClipResult:
    """ffprobe the actual file (frames are counted from packets: exact, no decode)."""
    cmd = [
        "ffprobe", "-v", "error", "-count_packets",
        "-show_entries", "stream=codec_type,width,height,nb_read_packets,avg_frame_rate,r_frame_rate:format=duration",
        "-of", "json", str(path),
    ]
    try:
        p = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    except FileNotFoundError as e:
        raise EngineError("ffprobe was not found: install ffmpeg (brew install ffmpeg).") from e
    out, err = await p.communicate()
    if p.returncode != 0:
        raise EngineError(f"Could not read the rendered clip: {err.decode(errors='replace').strip()[-300:]}")
    data = json.loads(out or b"{}")
    streams = data.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    if not video:
        raise EngineError("The rendered clip has no video stream.")
    num, _, den = (video.get("avg_frame_rate") or video.get("r_frame_rate") or "0/1").partition("/")
    fps = float(num) / float(den or 1) if float(den or 1) else 0.0
    frames = int(video.get("nb_read_packets") or 0)
    duration = float(data.get("format", {}).get("duration") or (frames / fps if fps else 0.0))
    return ClipResult(
        width=int(video["width"]),
        height=int(video["height"]),
        frames=frames,
        fps=round(fps, 3),
        duration_s=round(duration, 3),
        has_audio=any(s.get("codec_type") == "audio" for s in streams),
    )


def temp_output(output: Path) -> Path:
    return output.with_name(f".{output.stem}.{uuid.uuid4().hex[:8]}.part.mp4")


async def generate(settings: VideoSettings, req: ClipRequest, output: Path, progress: Progress | None) -> ClipResult:
    validate(req)
    repo = Path(settings.repo).expanduser()
    if not (repo / "pyproject.toml").exists():
        raise EngineError(f"The LTX-2 MLX repository was not found at {repo}. Set video.repo in ~/.solostudio/config.yaml.")
    _flags, env, s1, s2 = recipe(settings, req)
    q4 = "q4" in req.model
    expected = calibration.ltx_phases_s(req.width, req.height, req.frames, s1, s2, q4=q4)
    phases = [
        Phase("start", expected["start"], "Starting video model"),
        Phase("encode", expected["encode"], "Encoding prompt"),
        Phase("load", expected["load"], "Loading transformer"),
        Phase("stage1", expected["stage1"], "Denoising"),
        Phase("stage2", expected["stage2"], "Refining"),
        Phase("decode", expected["decode"], "Decoding"),
    ]
    output.parent.mkdir(parents=True, exist_ok=True)
    tmp = temp_output(output)
    cmd = build_command(settings, req, tmp)
    parser = LtxParser()
    try:
        async with PhaseProgress(phases, progress) as pp:

            async def on_line(line: str) -> None:
                ev = parser.feed(line)
                if ev is None:
                    return
                if ev.kind == "phase":
                    await pp.enter(ev.phase)
                elif ev.kind in ("stage", "step"):
                    key = "stage1" if ev.stage <= 1 else "stage2"
                    label = "Denoising" if key == "stage1" else "Refining"
                    if ev.kind == "stage":
                        await pp.enter(key, f"{label} 0/{ev.total}")
                    else:
                        await pp.units(key, ev.done, ev.total, f"{label} {ev.done}/{ev.total}", ev.unit_s)

            result = await proc.run(cmd, on_line, env=env)
            if not result.ok:
                raise EngineError(proc.explain_failure(TOOL, result))
            if not tmp.exists() or tmp.stat().st_size == 0:
                raise EngineError(f"{TOOL} finished but wrote no video.\n" + "\n".join(proc.relevant_lines(result.tail)))
            info = await probe(tmp)
            if info.frames and info.frames < req.frames - 1:
                raise EngineError(
                    f"{TOOL} produced {info.frames} frames instead of {req.frames}; the clip would not cover the shot."
                )
            os.replace(tmp, output)
            await pp.finish()
            return info
    finally:
        proc.remove_quietly(tmp)
