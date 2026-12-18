"""What the agent (and the API) can ask the studio to do beyond editing the film.

`pipeline.Studio` implements this; the agent only sees the protocol, so it can be
tested with a fake.
"""

from __future__ import annotations

from contextlib import AbstractContextManager
from pathlib import Path
from typing import Literal, Protocol

from .models import Job, ProjectView, Quality


class StudioActions(Protocol):
    def view(self, project_id: str) -> ProjectView:
        """Current film, assets and derived status."""
        ...

    def apply(self, project_id: str, op: str, args: dict, *, source: str = "user") -> tuple[ProjectView, str, dict]:
        """Apply a film op, persist it (one undo step per call unless inside `batch`),
        broadcast the change. Returns (view, summary, data). Raises ops.OpError."""
        ...

    async def generate(
        self,
        project_id: str,
        kind: Literal["stills", "clips", "music", "refs"],
        *,
        ids: list[str] | None = None,
        quality: Quality = "draft",
        force: bool = False,
    ) -> list[Job]:
        """Queue generation jobs. `ids` are shot ids (stills, clips) or cast ids (refs);
        None means every one that is missing or stale. `force` re-renders with a new
        seed even when a fresh take exists. Returns the queued jobs (possibly empty)."""
        ...

    async def export(self, project_id: str, quality: Literal["draft", "final"] = "final") -> Job: ...

    async def produce(self, project_id: str) -> list[Job]:
        """Queue everything missing for final quality, then an export."""
        ...

    def batch(self, project_id: str, label: str = "") -> AbstractContextManager[None]:
        """Every `apply` inside the block is part of one undo step (an assistant turn)."""
        ...

    def project_dir(self, project_id: str) -> Path: ...

    def asset_path(self, project_id: str, asset_id: str | None) -> Path | None:
        """Absolute path of an asset's file, or None."""
        ...
