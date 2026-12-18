"""A guard against starting a render that does not fit in memory.

Rendering into memory that is not there makes macOS compress and swap everything
else; past that the machine freezes (this has ended in a kernel panic). So before
a render starts, the memory that can be had without swapping is compared with a
rough estimate of what the render needs, and the job fails with an explanation
when it would not fit. A render that does not fit beside the loaded language
model has had the model stopped first (see `llmhost` and `RealEngine._make_room`),
which is what makes room for video on a 48 GB Mac. Only a small still fits beside
it there: a still needs 8 to 20 GB depending on its size and its references.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
import subprocess
import time
from pathlib import Path

from .base import ClipRequest, EngineError, StillRequest

log = logging.getLogger(__name__)

GIB = 1024**3
SETTLE_S = 20.0  # memory of a process that was just stopped comes back over a few seconds


def parse_available_gb(vm_stat: str) -> float | None:
    """Free + inactive + speculative + purgeable pages of `vm_stat`, in GiB: what a
    new process can get without pushing anything into swap."""
    m = re.search(r"page size of (\d+) bytes", vm_stat)
    if not m:
        return None
    page = int(m.group(1))
    total = 0
    for name in ("Pages free", "Pages inactive", "Pages speculative", "Pages purgeable"):
        n = re.search(rf"{name}:\s+(\d+)", vm_stat)
        if n:
            total += int(n.group(1))
    return total * page / GIB


def available_gb() -> float | None:
    try:
        out = subprocess.run(["vm_stat"], capture_output=True, text=True, timeout=3, check=False).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    return parse_available_gb(out)


STILL_REFS_COUNTED = 4  # the image tool uses at most this many references
REF_FALLBACK_MP = 0.59  # a 768×768 reference, when a file cannot be read


def _megapixels(path) -> float:
    try:
        from PIL import Image

        with Image.open(path) as im:  # reads the header only
            return im.width * im.height / 1e6
    except Exception:  # noqa: BLE001 - any unreadable file counts as a full-size reference
        return REF_FALLBACK_MP


def still_need_gb(req: StillRequest) -> float:
    """Peak memory of the image tool (FLUX-3 Klein q8), measured as the process
    footprint: 8.2 GB at 768×432, 13.0 GB at 1280×720, and 11.0 GB at 768×432 with
    two 512×512 references. It grows with the pixels painted and the pixels read."""
    paths = list(req.ref_paths)[:STILL_REFS_COUNTED]
    if paths:
        ref_mp = sum(_megapixels(p) for p in paths)
    else:
        ref_mp = REF_FALLBACK_MP * min(len(req.ref_ids), STILL_REFS_COUNTED)
    return 5.5 + 8.1 * req.width * req.height / 1e6 + 5.3 * ref_mp


def clip_need_gb(req: ClipRequest) -> float:
    """Peak memory of the video tool, from measurements on this kind of machine.

    Small clips grow steeply with their size: 9 GB for 49 frames at 512×256, 18 GB
    for 121 frames at 768×448. Past that the tool works in tiles (`--low-ram`) and
    the peak is mostly the model itself: at 1024×576, 73 frames took 14.5 GB and
    121 frames 15.0 GB (drop in free memory, which reads a few GB lower than the
    process footprint the first two were taken from). The estimate is the lower of
    the two lines, the second one with that difference added, so a long shot at
    the high tier is not refused for memory it would never use."""
    load = req.width * req.height * req.frames / 1e6
    return min(7.5 + 0.26 * load, 16.0 + 0.05 * load)


MUSIC_NEED_GB = 5.0
# Kept free on top of a render that runs beside the loaded language model: the
# estimates are rough, and the model needs working memory when it next answers.
BESIDE_LLM_MARGIN_GB = 2.0


def fits_beside_llm(available: float | None, need: float) -> bool:
    """Whether a render can run with the language model still loaded."""
    return available is not None and available >= need + BESIDE_LLM_MARGIN_GB


def refusal(available: float | None, need: float, what: str) -> str | None:
    """Why a render must not start now, or None when it may."""
    if available is None or available >= need:
        return None
    return (
        f"Not enough free memory to render {what} safely: it needs about {need:.0f} GB and {available:.0f} GB is "
        "free. Quit other apps (or stop the language model), then try again."
    )


async def ensure_room(need: float, what: str, enabled: bool = True) -> None:
    if not enabled:
        return
    deadline = time.monotonic() + SETTLE_S
    while True:
        why = refusal(await asyncio.to_thread(available_gb), need, what)
        if why is None:
            return
        if time.monotonic() > deadline:
            raise EngineError(why)
        await asyncio.sleep(1.0)


MEASURED_LOG = Path("~/.solostudio/logs/memory.jsonl").expanduser()


@contextlib.asynccontextmanager
async def measured(what: str, need: float, **details: object):
    """Record how much memory a render really took, next to what was estimated.

    The estimates above come from a handful of measurements; every real render adds
    one. The figure is the drop in available memory while the render ran, so it is
    only as clean as the rest of the machine was quiet. One JSON line per render in
    `~/.solostudio/logs/memory.jsonl`."""
    before = await asyncio.to_thread(available_gb)
    lowest = before

    async def watch() -> None:
        nonlocal lowest
        while True:
            await asyncio.sleep(2.0)
            now = await asyncio.to_thread(available_gb)
            if now is not None and (lowest is None or now < lowest):
                lowest = now

    task = asyncio.create_task(watch())
    started = time.time()
    try:
        yield
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        if before is not None and lowest is not None:
            took = round(before - lowest, 1)
            log.info("%s took about %.1f GB at its peak (estimated %.1f, %.1f GB were free)", what, took, need, before)
            row = {"at": round(started), "what": what, "took_gb": took, "estimated_gb": round(need, 1),
                   "free_before_gb": round(before, 1), "seconds": round(time.time() - started), **details}
            try:
                MEASURED_LOG.parent.mkdir(parents=True, exist_ok=True)
                with MEASURED_LOG.open("a") as f:
                    f.write(json.dumps(row) + "\n")
            except OSError:
                pass
