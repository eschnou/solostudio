"""Assistant chat: one turn at a time per project, streamed as SSE.

The agent package is imported lazily so the API works (503 on chat) without it.
A turn runs in its own task and feeds a queue the response streams from; if the
client disconnects or `chat/stop` is called, the task is cancelled. Each turn is
wrapped in `studio.batch(...)`, so everything the assistant changed is one undo
step.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel

from .. import llmhost
from ..events import sse
from .deps import StudioDep

log = logging.getLogger("solostudio.chat")

router = APIRouter(prefix="/api/projects")

def _unavailable() -> JSONResponse:
    return JSONResponse({"error": "assistant not available"}, status_code=503)


def _agent():
    try:
        from ..agent import chat
    except Exception as e:  # noqa: BLE001
        log.warning("assistant not available: %s", e)
        return None
    return chat


class ChatTurns:
    """Running turns by project id."""

    def __init__(self) -> None:
        self.tasks: dict[str, asyncio.Task] = {}

    def busy(self, pid: str) -> bool:
        t = self.tasks.get(pid)
        return bool(t and not t.done())

    def stop(self, pid: str) -> bool:
        t = self.tasks.get(pid)
        if t and not t.done():
            t.cancel()
            return True
        return False

    async def stop_all(self) -> None:
        tasks = [t for t in self.tasks.values() if not t.done()]
        for t in tasks:
            t.cancel()
        for t in tasks:
            with contextlib.suppress(BaseException):
                await t


async def _wake_assistant(s, settings, queue: asyncio.Queue) -> None:
    """The language model is stopped while renders run (see llmhost). Called with the
    queue held: let the render in progress finish, then start the model again."""
    if not llmhost.managed(settings) or await llmhost.reachable(settings):
        return

    async def status(text: str) -> None:
        queue.put_nowait({"event": "status", "data": {"text": text}})

    if s.jobs.running is not None:
        await status("Waiting for the render in progress to finish")
        await s.jobs.wait_running()
    await llmhost.wake(settings, status)
    await status("")


class ChatBody(BaseModel):
    message: str
    focus: dict[str, Any] | None = None


def _turns(request: Request) -> ChatTurns:
    return request.app.state.chat


@router.get("/{pid}/chat")
async def get_chat(s: StudioDep, pid: str, request: Request):
    d = s.project_dir(pid)
    chat = _agent()
    if chat is None:
        return _unavailable()
    return {"messages": chat.load_history(d), "busy": _turns(request).busy(pid)}


@router.delete("/{pid}/chat")
async def clear_chat(s: StudioDep, pid: str, request: Request):
    d = s.project_dir(pid)
    chat = _agent()
    if chat is None:
        return _unavailable()
    if _turns(request).busy(pid):
        return JSONResponse({"error": "The assistant is busy; stop it first."}, status_code=409)
    chat.clear_history(d)
    return {"ok": True}


@router.post("/{pid}/chat/stop")
async def stop_chat(s: StudioDep, pid: str, request: Request):
    s.project_dir(pid)
    _turns(request).stop(pid)
    return {"ok": True}


@router.post("/{pid}/chat")
async def post_chat(s: StudioDep, pid: str, body: ChatBody, request: Request):
    s.project_dir(pid)
    chat = _agent()
    if chat is None:
        return _unavailable()
    turns = _turns(request)
    if turns.busy(pid):
        return JSONResponse({"error": "The assistant is already working on this film."}, status_code=409)
    if not body.message.strip():
        return JSONResponse({"error": "Empty message"}, status_code=400)

    queue: asyncio.Queue[dict | None] = asyncio.Queue()
    settings = request.app.state.settings

    async def run() -> None:
        try:
            # No render starts under the model while it answers (see JobQueue.hold).
            with s.jobs.hold(), s.batch(pid, "Assistant"):
                await _wake_assistant(s, settings, queue)
                async for ev in chat.run_turn(s, settings, pid, body.message, body.focus):
                    queue.put_nowait(ev)
        except asyncio.CancelledError:
            raise
        except llmhost.LLMHostError as e:
            queue.put_nowait({"event": "error", "data": {"message": str(e)}})
        except Exception as e:
            log.exception("assistant turn crashed")
            queue.put_nowait({"event": "error", "data": {"message": f"{type(e).__name__}: {e}"}})
        finally:
            queue.put_nowait(None)

    task = asyncio.create_task(run(), name=f"chat-{pid}")
    turns.tasks[pid] = task

    async def stream():
        try:
            while True:
                ev = await queue.get()
                if ev is None:
                    break
                yield sse(ev["event"], json.dumps(ev.get("data", {}), ensure_ascii=False, default=str))
        finally:
            if not task.done():
                task.cancel()

    return StreamingResponse(
        stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    )
