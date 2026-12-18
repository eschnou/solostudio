"""Starting and stopping the language-model server.

The language model (about 27 GB, which macOS cannot page out) and the video model
do not fit together in the memory of a 48 GB Mac: one clip render next to the
loaded model pushed 10 GB of other apps into swap within seconds, and that has
ended in a kernel panic. So with `llm.managed` on, the app runs the model server
itself: it starts it when the assistant is needed (`wake`) and, on a Mac where
the two do not fit (`swaps`), stops it before a render (`sleep`). Only with the
real engine: the mock engine renders nothing heavy, and tests must never start a
model server.
"""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import subprocess
import time
from collections.abc import Awaitable, Callable
from pathlib import Path

import httpx

from .config import Settings

log = logging.getLogger("solostudio.llmhost")

LOG_PATH = Path("~/.solostudio/logs/llm-server.log").expanduser()
STOP_TIMEOUT_S = 40.0
ROOMY_GB = 60.0  # with this much memory the language model can stay loaded next to a render

# Bumped whenever the server is started or stopped, so cached health is not reused.
epoch = 0
_lock = asyncio.Lock()


class LLMHostError(RuntimeError):
    pass


def physical_gb() -> float:
    try:
        return os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE") / 1024**3
    except (OSError, ValueError):
        return 0.0


def managed(settings: Settings) -> bool:
    """Whether the app starts the model server itself when the assistant is needed."""
    return settings.engine == "real" and settings.llm.managed


def swaps(settings: Settings) -> bool:
    """Whether the app also stops the model server to make room for a render."""
    if not managed(settings):
        return False
    if settings.llm.release_for_renders is not None:
        return settings.llm.release_for_renders
    return 0 < physical_gb() < ROOMY_GB  # auto: only where the two models do not fit together


def can_start(settings: Settings) -> bool:
    cmd = settings.llm.start_command
    return bool(cmd) and shutil.which(cmd[0]) is not None


async def reachable(settings: Settings, timeout: float = 1.5) -> bool:
    """True when the server answers and lists a model (it listens only once loaded)."""
    try:
        async with httpx.AsyncClient(timeout=timeout) as c:
            r = await c.get(
                settings.llm.base_url.rstrip("/") + "/models",
                headers={"Authorization": f"Bearer {settings.llm.api_key}"},
            )
            return r.status_code == 200 and bool(r.json().get("data"))
    except (httpx.HTTPError, ValueError):
        return False


async def sleep(settings: Settings) -> bool:
    """Stop the model server to free its memory for a render. True if it was running."""
    global epoch
    if not swaps(settings):
        return False
    async with _lock:
        if not await reachable(settings):
            return False
        cmd = list(settings.llm.stop_command)
        if not cmd or shutil.which(cmd[0]) is None:
            raise LLMHostError(
                "The language model must be stopped before rendering, but its stop command was not found "
                "(llm.stop_command in ~/.solostudio/config.yaml)."
            )
        log.info("stopping the language model to free memory for a render")
        started = time.monotonic()
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT
        )
        try:
            out, _ = await asyncio.wait_for(proc.communicate(), STOP_TIMEOUT_S)
        except TimeoutError:
            proc.kill()
            raise LLMHostError("Stopping the language model took too long; the render was not started.") from None
        while await reachable(settings, 0.5):
            if time.monotonic() - started > STOP_TIMEOUT_S:
                tail = (out or b"").decode(errors="replace").strip()[-300:]
                raise LLMHostError(f"The language model did not stop; the render was not started. {tail}")
            await asyncio.sleep(0.3)
        epoch += 1
        log.info("language model stopped in %.1fs", time.monotonic() - started)
        return True


async def wake(settings: Settings, on_status: Callable[[str], Awaitable[None]] | None = None) -> bool:
    """Start the model server if it is not running and wait until it answers.
    True if it had to be started. Unmanaged: does nothing (the caller reports it)."""
    global epoch
    if not managed(settings) or await reachable(settings):
        return False
    async with _lock:
        if await reachable(settings):
            return False
        cmd = list(settings.llm.start_command)
        if not can_start(settings):
            raise LLMHostError(
                f"The language model is not running and `{cmd[0] if cmd else 'its start command'}` was not found "
                "(llm.start_command in ~/.solostudio/config.yaml)."
            )
        if on_status:
            await on_status("Waking the assistant")
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        log.info("starting the language model: %s", " ".join(cmd))
        started = time.monotonic()
        with LOG_PATH.open("ab") as out:
            # Its own session: the model server outlives a restart of the app.
            proc = subprocess.Popen(  # noqa: ASYNC220 - returns at once; the wait below is async
                cmd, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, start_new_session=True
            )
        while not await reachable(settings, 1.0):
            if proc.poll() is not None:
                raise LLMHostError(f"The language model failed to start: {_log_tail()}")
            if time.monotonic() - started > settings.llm.start_timeout_s:
                raise LLMHostError(
                    f"The language model did not answer within {settings.llm.start_timeout_s:.0f} s. See {LOG_PATH}."
                )
            await asyncio.sleep(1.0)
        epoch += 1
        log.info("language model ready in %.1fs", time.monotonic() - started)
        return True


def _log_tail(chars: int = 400) -> str:
    try:
        return LOG_PATH.read_text(errors="replace").strip()[-chars:]
    except OSError:
        return "no output"
