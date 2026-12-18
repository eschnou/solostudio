"""The engine interface: what the pipeline asks the models to do.

Requests are plain data built by `solostudio.recipes` from the film. Each has an
`input_hash` covering everything that determines the output, which is how the
app knows a take is stale without re-rendering.

An engine writes its result to the `output` path it is given and reports
progress through the callback. It must be cancellable: when the awaiting task
is cancelled, kill the subprocess / stop the remote job, then re-raise.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, Literal, Protocol

from pydantic import BaseModel, Field

# progress(fraction 0..1, short human message)
Progress = Callable[[float, str], Awaitable[None] | None]


class EngineError(RuntimeError):
    """Generation failed. The message is shown to the user as the job error."""


class _Request(BaseModel):
    def hash_fields(self) -> dict[str, Any]:
        return self.model_dump(mode="json")

    @property
    def input_hash(self) -> str:
        blob = json.dumps(self.hash_fields(), sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(blob.encode()).hexdigest()[:12]


class StillRequest(_Request):
    prompt: str
    negative_prompt: str = ""
    width: int
    height: int
    seed: int
    model: str
    # Asset ids of reference images (cast refs) that condition the still, and where
    # they are on disk. Ids are hashed, paths are not (projects can move).
    ref_ids: list[str] = Field(default_factory=list)
    ref_paths: list[Path] = Field(default_factory=list)

    def hash_fields(self) -> dict[str, Any]:
        return self.model_dump(mode="json", exclude={"ref_paths"})


class ClipRequest(_Request):
    prompt: str
    still_id: str  # asset id of the keyframe: a new still makes the clip stale
    still_path: Path
    width: int
    height: int
    frames: int
    fps: int
    seed: int
    model: str
    audio: bool = True
    # What the clip must not show (e.g. camera movement). The distilled video model
    # has no classifier-free guidance, so this is applied with attention guidance.
    negative_prompt: str = ""
    # Where the still sits in the clip: its first frame, its midpoint or its last frame.
    still_at: Literal["start", "middle", "end"] = "start"

    def hash_fields(self) -> dict[str, Any]:
        fields = self.model_dump(mode="json", exclude={"still_path"})
        if self.still_at == "start":
            del fields["still_at"]  # clips made before the option existed keep their hash
        return fields


class MusicRequest(_Request):
    prompt: str
    lyrics: str = ""
    duration_s: float
    seed: int
    bpm: float | None = None

    def hash_fields(self) -> dict[str, Any]:
        # Retiming the film must not make the music stale; the UI warns separately
        # when a take is shorter than the film.
        return self.model_dump(mode="json", exclude={"duration_s"})


class StillResult(BaseModel):
    width: int
    height: int


class ClipResult(BaseModel):
    width: int
    height: int
    frames: int
    fps: float
    duration_s: float
    has_audio: bool


class MusicResult(BaseModel):
    duration_s: float
    bpm: float | None = None
    key: str | None = None
    beats_per_bar: int = 4
    title: str | None = None


class EngineHealth(BaseModel):
    ok: bool
    detail: str = ""


class Engine(Protocol):
    """Implemented by `engine.real.RealEngine` and `engine.mock.MockEngine`."""

    name: str

    async def still(self, req: StillRequest, output: Path, progress: Progress) -> StillResult: ...

    async def clip(self, req: ClipRequest, output: Path, progress: Progress) -> ClipResult: ...

    async def music(self, req: MusicRequest, output: Path, progress: Progress) -> MusicResult: ...

    async def health(self) -> dict[str, EngineHealth]:
        """Keys: 'image', 'video', 'music'."""
        ...

    def estimate_s(self, req: StillRequest | ClipRequest | MusicRequest) -> float:
        """Rough wall time, for ETAs before a job has reported progress."""
        ...
