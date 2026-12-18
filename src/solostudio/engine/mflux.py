"""Stills with FLUX-3 Image Klein through the mflux CLIs.

Text-to-image: ``mflux-generate-flux3``. With reference images (cast refs):
``mflux-generate-flux3-edit --image-paths ...`` on the same Klein checkpoint, which
composes up to 10 references into a new scene described by a full caption.

Notes from the measurements (see calibration.py):
- mflux never overwrites an existing output (it suffixes the name), so we render
  to a fresh temporary name next to the output and move it into place.
- Klein takes no negative prompt (the CLI exits with an error), so
  ``negative_prompt`` is ignored.
"""

from __future__ import annotations

import os
import re
import uuid
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

from ..config import ImageSettings
from . import calibration, proc
from .base import EngineError, Progress, StillRequest, StillResult
from .progress import Phase, PhaseProgress

MAX_REFS = 4  # the image model takes at most four

_TQDM = re.compile(r"^\s*(\d+)%\|[^|]*\|\s*(\d+)/(\d+)\s*\[[^\]]*?(?:,\s*([\d.]+)(s/it|it/s))?\]")
_PEAK = re.compile(r"Peak MLX memory:\s*([\d.]+)\s*GB", re.IGNORECASE)


@dataclass
class MfluxEvent:
    kind: str  # "step" | "saved" | "peak"
    done: int = 0
    total: int = 0
    unit_s: float | None = None
    value: float | None = None


def parse_line(line: str) -> MfluxEvent | None:
    m = _TQDM.match(line)
    if m:
        unit_s = None
        if m.group(4):
            rate = float(m.group(4))
            unit_s = rate if m.group(5) == "s/it" else (1.0 / rate if rate else None)
        return MfluxEvent("step", done=int(m.group(2)), total=int(m.group(3)), unit_s=unit_s)
    if "Image saved successfully" in line:
        return MfluxEvent("saved")
    m = _PEAK.search(line)
    if m:
        return MfluxEvent("peak", value=float(m.group(1)))
    return None


def build_command(settings: ImageSettings, req: StillRequest, output: Path) -> list[str]:
    refs = [Path(p) for p in req.ref_paths][:MAX_REFS]
    cmd = [settings.edit_command if refs else settings.command]
    cmd += ["--model", req.model or settings.model]
    if settings.base_model:
        cmd += ["--base-model", settings.base_model]
    if refs:
        cmd += ["--image-paths", *[str(p) for p in refs]]
    cmd += [
        "--prompt", req.prompt,  # the caption names each reference by number (recipes.keyframe_prompt)
        "--width", str(req.width),
        "--height", str(req.height),
        "--seed", str(req.seed),
    ]
    if settings.steps:
        cmd += ["--steps", str(settings.steps)]
    cmd += ["--output", str(output)]
    return cmd


def temp_output(output: Path) -> Path:
    return output.with_name(f".{output.stem}.{uuid.uuid4().hex[:8]}.part{output.suffix or '.png'}")


async def generate(settings: ImageSettings, req: StillRequest, output: Path, progress: Progress | None) -> StillResult:
    if req.width % 16 or req.height % 16:
        raise EngineError(f"Still size {req.width}x{req.height} is not supported: width and height must be multiples of 16.")
    missing = [str(p) for p in req.ref_paths if not Path(p).exists()]
    if missing:
        raise EngineError("Reference image not found: " + ", ".join(missing) + ". Re-render the cast reference.")
    output.parent.mkdir(parents=True, exist_ok=True)
    tmp = temp_output(output)
    n_refs = min(len(req.ref_paths), MAX_REFS)
    expected = calibration.still_phases_s(req.width, req.height, n_refs, settings.steps)
    phases = [
        Phase("load", expected["load"], "Loading FLUX-3" + (" and references" if n_refs else "")),
        Phase("denoise", expected["denoise"], "Painting"),
        Phase("save", expected["save"], "Saving"),
    ]
    cmd = build_command(settings, req, tmp)
    tool = "Image model (FLUX-3 Klein" + (", reference edit)" if n_refs else ")")
    try:
        async with PhaseProgress(phases, progress) as pp:

            async def on_line(line: str) -> None:
                ev = parse_line(line)
                if ev is None:
                    return
                if ev.kind == "step" and ev.total:
                    await pp.units("denoise", ev.done, ev.total, f"Painting {ev.done}/{ev.total}", ev.unit_s)
                    if ev.done >= ev.total:
                        await pp.enter("save")
                elif ev.kind == "saved":
                    await pp.enter("save")

            result = await proc.run(cmd, on_line)
            if not result.ok:
                raise EngineError(proc.explain_failure(tool, result))
            if not tmp.exists():
                raise EngineError(f"{tool} finished but wrote no image.\n" + "\n".join(proc.relevant_lines(result.tail)))
            with Image.open(tmp) as im:
                width, height = im.size
            os.replace(tmp, output)
            await pp.finish()
    finally:
        proc.remove_quietly(tmp)  # partial output on failure/cancel (no-op after the move)
    return StillResult(width=width, height=height)
