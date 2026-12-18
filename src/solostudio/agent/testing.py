"""In-memory stand-ins for tests and the REPL.

`FakeStudio` implements `StudioActions` with `ops.apply_op` on films kept in
memory; `generate` records calls and returns queued `Job`s without rendering.
Register an existing image as a shot's still with `add_still` (for `look_at`).

`ScriptedLLM` replays canned responses as stream chunks.
"""

from __future__ import annotations

import contextlib
import json
import tempfile
import time
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

from .. import ops, timing
from ..models import Asset, Brief, Film, Job, ProjectStatus, ProjectView, ShotStatus, Slot
from .llm import Chunk, RequestOptions, ToolCallDelta


class FakeStudio:
    def __init__(self, root: Path | None = None):
        self.root = Path(root) if root else Path(tempfile.mkdtemp(prefix="solostudio-fake-"))
        self.films: dict[str, Film] = {}
        self.assets: dict[str, dict[str, Asset]] = {}
        self.paths: dict[str, Path] = {}  # asset id -> absolute path
        self.applied: list[tuple[str, dict, str]] = []  # (op, args, source)
        self.generated: list[dict[str, Any]] = []
        self.batches: list[str] = []

    # ── setup helpers ──
    def create(self, project_id: str = "film", **brief: Any) -> str:
        self.films[project_id] = Film(id=project_id, brief=Brief(**brief))
        self.assets[project_id] = {}
        self.project_dir(project_id).mkdir(parents=True, exist_ok=True)
        return project_id

    def set_film(self, project_id: str, film: Film) -> None:
        self.films[project_id] = film
        self.assets.setdefault(project_id, {})
        self.project_dir(project_id).mkdir(parents=True, exist_ok=True)

    def add_still(self, project_id: str, shot_id: str, path: Path, *, stale: bool = False) -> str:
        film = self.films[project_id]
        shot = film.shot(shot_id)
        assert shot is not None, shot_id
        asset_id = f"st_{shot_id}_{len(self.assets[project_id])}"
        self.assets[project_id][asset_id] = Asset(
            id=asset_id, kind="still", owner=shot_id, quality=None, input_hash="stale" if stale else "fresh",
            file=str(path))
        self.paths[asset_id] = Path(path)
        shot.still = asset_id
        return asset_id

    def add_ref(self, project_id: str, cast_id: str, path: Path) -> str:
        film = self.films[project_id]
        member = film.cast_member(cast_id)
        assert member is not None, cast_id
        asset_id = f"rf_{cast_id}_{len(self.assets[project_id])}"
        self.assets[project_id][asset_id] = Asset(id=asset_id, kind="ref", owner=cast_id, input_hash="fresh",
                                                  file=str(path))
        self.paths[asset_id] = Path(path)
        member.ref = asset_id
        return asset_id

    # ── StudioActions ──
    def view(self, project_id: str) -> ProjectView:
        film = self.films[project_id]
        assets = self.assets.get(project_id, {})

        def slot(asset_id: str | None) -> Slot:
            a = assets.get(asset_id or "")
            if not a:
                return Slot()
            return Slot(state="stale" if a.input_hash == "stale" else "ready", asset_id=a.id)

        status = ProjectStatus(
            shots={s.id: ShotStatus(still=slot(s.still), draft=slot(s.draft), final=slot(s.final))
                   for s in film.storyboard.shots},
            cast={c.id: slot(c.ref) for c in film.cast},
            music=slot(film.soundtrack.take),
        )
        return ProjectView(film=film, assets=assets, status=status, timeline=timing.timeline(film))

    def apply(self, project_id: str, op: str, args: dict, *, source: str = "user") -> tuple[ProjectView, str, dict]:
        result = ops.apply_op(self.films[project_id], op, args)
        self.films[project_id] = result.film
        self.applied.append((op, args, source))
        return self.view(project_id), result.summary, result.data

    async def generate(self, project_id: str, kind: str, *, ids: list[str] | None = None, quality: str = "draft",
                       force: bool = False) -> list[Job]:
        film = self.films[project_id]
        self.generated.append({"kind": kind, "ids": ids, "quality": quality, "force": force})
        jobs: list[Job] = []
        if kind == "stills":
            for s in film.storyboard.shots:
                if (ids is None or s.id in ids) and (force or not s.still):
                    jobs.append(Job(project_id=project_id, kind="still", target=s.id, label=s.title))
        elif kind == "clips":
            for s in film.storyboard.shots:
                if ids is None or s.id in ids:
                    if not s.still:
                        jobs.append(Job(project_id=project_id, kind="still", target=s.id, label=s.title))
                    jobs.append(Job(project_id=project_id, kind="clip", target=s.id, quality=quality,  # type: ignore[arg-type]
                                    label=s.title))
        elif kind == "refs":
            for c in film.cast:
                if (ids is None or c.id in ids) and c.description and (force or not c.ref):
                    jobs.append(Job(project_id=project_id, kind="ref", target=c.id, label=c.name))
        elif kind == "music":
            if film.soundtrack.prompt.strip():
                jobs.append(Job(project_id=project_id, kind="music", label="Soundtrack"))
        else:
            raise ValueError(f"unknown kind {kind}")
        return jobs

    async def export(self, project_id: str, quality: str = "final") -> Job:
        return Job(project_id=project_id, kind="export", quality=quality)  # type: ignore[arg-type]

    async def produce(self, project_id: str) -> list[Job]:
        return [await self.export(project_id)]

    @contextlib.contextmanager
    def batch(self, project_id: str, label: str = "") -> Iterator[None]:
        self.batches.append(label)
        yield

    def project_dir(self, project_id: str) -> Path:
        return self.root / project_id

    def asset_path(self, project_id: str, asset_id: str | None) -> Path | None:
        if not asset_id:
            return None
        return self.paths.get(asset_id)


# ───────────────────────────── scripted model ─────────────────────────────


def tool_call(name: str, args: dict | str, call_id: str | None = None) -> dict:
    return {"name": name, "arguments": args if isinstance(args, str) else json.dumps(args), "id": call_id}


class ScriptedLLM:
    """Each `stream` call pops the next response: a dict with optional
    `thinking`, `text`, `tool_calls` (list of `tool_call(...)`), `finish_reason`,
    or an Exception to raise. Text and arguments are streamed in small pieces."""

    base_url = "scripted://"

    def __init__(self, responses: list[dict | Exception], piece: int = 7, delay: float = 0.0):
        self.responses = list(responses)
        self.requests: list[dict] = []
        self.piece = piece
        self.delay = delay

    async def stream(self, messages: list[dict], tools: list[dict] | None,
                     options: RequestOptions) -> AsyncIterator[Chunk]:
        import asyncio

        self.requests.append({"messages": json.loads(json.dumps(messages)), "tools": tools,
                              "options": options, "at": time.time()})
        if not self.responses:
            raise AssertionError("ScriptedLLM ran out of responses")
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        p = self.piece
        for key, field in (("thinking", "reasoning"), ("text", "content")):
            s = r.get(key, "")
            for i in range(0, len(s), p):
                if self.delay:
                    await asyncio.sleep(self.delay)
                yield Chunk(**{field: s[i:i + p]})
        for idx, call in enumerate(r.get("tool_calls", [])):
            yield Chunk(tool_calls=[ToolCallDelta(index=idx, id=call.get("id") or f"call_{idx}", name=call["name"])])
            args = call["arguments"]
            for i in range(0, len(args), p):
                if self.delay:
                    await asyncio.sleep(self.delay)
                yield Chunk(tool_calls=[ToolCallDelta(index=idx, arguments=args[i:i + p])])
        finish = r.get("finish_reason") or ("tool_calls" if r.get("tool_calls") else "stop")
        yield Chunk(finish_reason=finish)
        yield Chunk(usage={"prompt_tokens": 100, "completion_tokens": 10})
