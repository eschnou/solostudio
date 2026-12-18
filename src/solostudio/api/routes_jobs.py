"""The job queue: list and cancel."""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from .deps import StudioDep

router = APIRouter(prefix="/api/jobs")


class CancelBody(BaseModel):
    project_id: str | None = None


@router.get("")
async def list_jobs(s: StudioDep):
    return [j.model_dump(mode="json") for j in s.jobs.list()]


@router.post("/cancel")
async def cancel_jobs(s: StudioDep, body: CancelBody | None = None):
    return {"cancelled": s.jobs.cancel_all((body or CancelBody()).project_id)}


@router.post("/{job_id}/cancel")
async def cancel_job(s: StudioDep, job_id: str):
    job = s.jobs.cancel(job_id)
    if job is None:
        return JSONResponse({"error": f"No job '{job_id}'"}, status_code=404)
    return job.model_dump(mode="json")
