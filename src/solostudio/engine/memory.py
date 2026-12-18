"""A guard against starting a render that does not fit in memory.

Rendering into memory that is not there makes macOS compress and swap everything
else; past that the machine freezes (this has ended in a kernel panic). So before
a render starts, the memory that can be had without swapping is compared with a
rough estimate of what the render needs, and the job fails with an explanation
when it would not fit. With `llm.managed` the language model has been stopped
first (see `llmhost`), which is what makes room on a 48 GB Mac.
"""

from __future__ import annotations

import asyncio
import re
import subprocess
import time

from .base import ClipRequest, EngineError, StillRequest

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


def still_need_gb(req: StillRequest) -> float:
    """Measured: about 6 GB for 1280×720 with references, less for small stills."""
    return 3.0 + 3.5 * req.width * req.height / 1e6


def clip_need_gb(req: ClipRequest) -> float:
    """Measured peaks: 9 GB for 49 frames at 512×256, 18 GB for 121 frames at 768×448."""
    return 7.5 + 0.26 * req.width * req.height * req.frames / 1e6


MUSIC_NEED_GB = 5.0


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
