"""Projects, ops, undo/redo, film.yaml, generation, export, assets, reveal."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from ..models import Aspect, Quality
from .deps import StudioDep

router = APIRouter(prefix="/api/projects")


class CreateProject(BaseModel):
    title: str | None = None
    idea: str | None = None
    duration_s: float | None = None
    aspect: Aspect | None = None
    style: str | None = None
    mood: str | None = None


class OpBody(BaseModel):
    op: str
    args: dict[str, Any] = Field(default_factory=dict)


class GenerateBody(BaseModel):
    kind: Literal["stills", "clips", "music", "refs"]
    ids: list[str] | None = None
    quality: Quality = "draft"
    force: bool = False


class ExportBody(BaseModel):
    quality: Quality = "final"


class RevealBody(BaseModel):
    path: str | None = None


def _jobs(jobs) -> dict:
    return {"jobs": [j.model_dump(mode="json") for j in jobs]}


@router.get("")
async def list_projects(s: StudioDep):
    return [p.model_dump(mode="json") for p in s.list_projects()]


@router.post("")
async def create_project(s: StudioDep, body: CreateProject | None = None):
    body = body or CreateProject()
    return s.create_project(**body.model_dump()).model_dump(mode="json")


@router.get("/{pid}")
async def get_project(s: StudioDep, pid: str):
    return s.view(pid).model_dump(mode="json")


@router.delete("/{pid}")
async def delete_project(s: StudioDep, pid: str):
    s.delete_project(pid)
    return {"ok": True}


@router.post("/{pid}/duplicate")
async def duplicate_project(s: StudioDep, pid: str):
    return s.duplicate_project(pid).model_dump(mode="json")


@router.post("/{pid}/ops")
async def apply_op(s: StudioDep, pid: str, body: OpBody):
    view, summary, data = s.apply(pid, body.op, body.args, source="user")
    return {"view": view.model_dump(mode="json"), "summary": summary, "data": data}


@router.post("/{pid}/undo")
async def undo(s: StudioDep, pid: str):
    return s.undo(pid).model_dump(mode="json")


@router.post("/{pid}/redo")
async def redo(s: StudioDep, pid: str):
    return s.redo(pid).model_dump(mode="json")


@router.get("/{pid}/film.yaml")
async def get_yaml(s: StudioDep, pid: str):
    return PlainTextResponse(s.read_yaml(pid), media_type="text/yaml; charset=utf-8")


@router.put("/{pid}/film.yaml")
async def put_yaml(s: StudioDep, pid: str, request: Request):
    text = (await request.body()).decode("utf-8", errors="replace")
    return s.put_yaml(pid, text).model_dump(mode="json")


@router.post("/{pid}/generate")
async def generate(s: StudioDep, pid: str, body: GenerateBody):
    jobs = await s.generate(pid, body.kind, ids=body.ids, quality=body.quality, force=body.force)
    return _jobs(jobs)


@router.post("/{pid}/produce")
async def produce(s: StudioDep, pid: str):
    return _jobs(await s.produce(pid))


@router.post("/{pid}/export")
async def export(s: StudioDep, pid: str, body: ExportBody | None = None):
    job = await s.export(pid, (body or ExportBody()).quality)
    return {"job": job.model_dump(mode="json")}


@router.delete("/{pid}/assets/{asset_id}")
async def delete_asset(s: StudioDep, pid: str, asset_id: str):
    return s.delete_asset(pid, asset_id).model_dump(mode="json")


@router.post("/{pid}/reveal")
async def reveal(s: StudioDep, pid: str, body: RevealBody | None = None):
    s.reveal(pid, (body or RevealBody()).path)
    return {"ok": True}
