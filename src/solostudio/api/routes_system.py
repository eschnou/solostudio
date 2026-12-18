"""GET /api/system and the global SSE stream GET /api/events."""

from __future__ import annotations

import json

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

from ..events import sse
from .deps import StudioDep

router = APIRouter(prefix="/api")

PING_INTERVAL_S = 15.0


@router.get("/system")
async def get_system(s: StudioDep, refresh: bool = False):
    if refresh:
        return await s.refresh_system()
    return await s.system()


@router.get("/events")
async def events(s: StudioDep, request: Request):
    sub = s.bus.subscribe()

    async def stream():
        try:
            hello = {"system": s.system_snapshot(), "jobs": [j.model_dump(mode="json") for j in s.jobs.list()]}
            yield sse("hello", json.dumps(hello, ensure_ascii=False))
            while True:
                item = await sub.get(timeout=PING_INTERVAL_S)
                if item is None:
                    if await request.is_disconnected():
                        break
                    yield ": ping\n\n"
                    continue
                yield sse(*item)
        finally:
            s.bus.unsubscribe(sub)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
    )
