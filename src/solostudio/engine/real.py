"""The real engine: FLUX-3 Klein stills (mflux), LTX-2.5 clips (ltx-2-mlx) and
ACE Music Flash soundtracks (local HTTP service). Each adapter lives in its own
module; this class wires them to the `Engine` protocol, reports health without
loading any model, and estimates wall time from the calibration constants.
"""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
from pathlib import Path

from .. import llmhost
from ..config import Settings
from . import acemusic, calibration, ltx, memory, mflux
from .base import (
    ClipRequest,
    ClipResult,
    EngineError,
    EngineHealth,
    MusicRequest,
    MusicResult,
    Progress,
    StillRequest,
    StillResult,
)


def hf_hub_dir() -> Path:
    if os.environ.get("HF_HUB_CACHE"):
        return Path(os.environ["HF_HUB_CACHE"]).expanduser()
    if os.environ.get("HF_HOME"):
        return Path(os.environ["HF_HOME"]).expanduser() / "hub"
    return Path("~/.cache/huggingface/hub").expanduser()


def model_present(model: str) -> bool:
    """A local path that exists, or a Hugging Face repo with a non-empty snapshot."""
    p = Path(model).expanduser()
    if p.is_absolute() or model.startswith((".", "~")):
        return p.exists()
    if "/" not in model:
        return True  # a built-in alias of the CLI: cannot tell without loading it
    snapshots = hf_hub_dir() / f"models--{model.replace('/', '--')}" / "snapshots"
    try:
        return any(any(s.iterdir()) for s in snapshots.iterdir() if s.is_dir())
    except OSError:
        return False


def _short(model: str) -> str:
    return model.rsplit("/", 1)[-1]


def _quant(model: str) -> str:
    for q in ("q4", "q8", "bf16", "fp8"):
        if q in model.lower():
            return q
    return _short(model)


log = logging.getLogger(__name__)

class RealEngine:
    name = "real"

    def __init__(self, settings: Settings):
        self.settings = settings

    async def _make_room(self, need_gb: float, what: str) -> None:
        """Check that the render fits in memory. The language model is stopped (when
        the app runs it) only if the render does not fit beside it. On a 48 GB Mac a
        clip never does, and a still only when it is small and other apps leave room."""
        s = self.settings
        if llmhost.swaps(s):
            if await llmhost.reachable(s):
                available = await asyncio.to_thread(memory.available_gb)
                if memory.fits_beside_llm(available, need_gb):
                    log.info("%s fits beside the language model (%.0f GB free, needs %.0f): keeping it loaded",
                             what, available, need_gb)
                    return
                log.info("%s does not fit beside the language model (%s GB free, needs %.0f)",
                         what, "?" if available is None else f"{available:.0f}", need_gb)
            try:
                await llmhost.sleep(s)  # also waits for a server that is still loading
            except llmhost.LLMHostError as e:
                raise EngineError(str(e)) from e
        await memory.ensure_room(need_gb, what, s.memory_guard)

    async def still(self, req: StillRequest, output: Path, progress: Progress) -> StillResult:
        need = memory.still_need_gb(req)
        await self._make_room(need, "this still")
        async with memory.measured("still", need, width=req.width, height=req.height, refs=len(req.ref_paths)):
            return await mflux.generate(self.settings.image, req, output, progress)

    async def clip(self, req: ClipRequest, output: Path, progress: Progress) -> ClipResult:
        need = memory.clip_need_gb(req)
        await self._make_room(need, "this clip")
        async with memory.measured("clip", need, width=req.width, height=req.height, frames=req.frames, model=req.model):
            return await ltx.generate(self.settings.video, req, output, progress)

    async def music(self, req: MusicRequest, output: Path, progress: Progress) -> MusicResult:
        await self._make_room(memory.MUSIC_NEED_GB, "the soundtrack")
        return await acemusic.generate(self.settings.music, req, output, progress)

    # ------------------------------------------------------------------ health

    def _image_health(self) -> EngineHealth:
        s = self.settings.image
        missing = [c for c in (s.command, s.edit_command) if not shutil.which(c)]
        if missing:
            return EngineHealth(ok=False, detail=f"`{missing[0]}` not found (install mflux)")
        if not model_present(s.model):
            return EngineHealth(ok=False, detail=f"{_short(s.model)} not downloaded")
        name = "FLUX-3 Klein" if "klein" in (s.base_model or s.model).lower() else _short(s.model)
        return EngineHealth(ok=True, detail=f"{name} {_quant(s.model)}")

    def _video_health(self) -> EngineHealth:
        s = self.settings.video
        repo = Path(s.repo).expanduser()
        if not shutil.which("uv"):
            return EngineHealth(ok=False, detail="`uv` not found")
        if not (repo / "pyproject.toml").exists():
            return EngineHealth(ok=False, detail=f"ltx-2-mlx not found at {repo}")
        missing = [m for m in (s.draft_model, s.final_model) if not model_present(m)]
        if missing:
            return EngineHealth(ok=False, detail=f"{_short(missing[0])} not downloaded")
        version = "LTX-2.5" if "2.5" in s.final_model else "LTX"
        return EngineHealth(ok=True, detail=f"{version} {_quant(s.draft_model)} draft · {_quant(s.final_model)} final")

    async def _music_health(self) -> EngineHealth:
        s = self.settings.music
        state = await acemusic.service_state(s, timeout=1.0)
        if state is None:
            if acemusic.start_command_available(s.start_command):
                return EngineHealth(ok=True, detail="ACE Music Flash · starts on demand")
            return EngineHealth(ok=False, detail="ACE Music not running and `acemusic` not found")
        readiness = state.get("readiness", "unknown")
        precision = state.get("flash_precision")
        name = f"ACE Music Flash {precision}" if precision else "ACE Music Flash"
        busy = " · busy" if state.get("busy") else ""
        return EngineHealth(ok=readiness in ("ready", "warming", "cold"), detail=f"{name} · {readiness}{busy}")

    async def health(self) -> dict[str, EngineHealth]:
        return {
            "image": self._image_health(),
            "video": self._video_health(),
            "music": await self._music_health(),
        }

    # ------------------------------------------------------------------ ETA

    def estimate_s(self, req: StillRequest | ClipRequest | MusicRequest) -> float:
        if isinstance(req, StillRequest):
            refs = min(len(req.ref_paths) or len(req.ref_ids), mflux.MAX_REFS)
            phases = calibration.still_phases_s(req.width, req.height, refs, self.settings.image.steps)
        elif isinstance(req, ClipRequest):
            _, _, s1, s2 = ltx.recipe(self.settings.video, req)
            phases = calibration.ltx_phases_s(req.width, req.height, req.frames, s1, s2, q4="q4" in req.model)
        elif isinstance(req, MusicRequest):
            phases = calibration.music_phases_s(req.duration_s)
        else:
            return 30.0
        return round(sum(phases.values()), 1)
