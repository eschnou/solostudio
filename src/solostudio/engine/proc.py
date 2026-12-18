"""Async subprocess runner for the model CLIs.

- stdout and stderr are merged and split on both ``\\n`` and ``\\r`` (tqdm redraws its
  bar with carriage returns), so every progress redraw reaches ``on_line``;
- the child runs in its own process group, and cancellation (or any error) kills
  the whole group: ``uv run`` spawns a child python, which must not outlive us;
- the last lines of output are kept for error messages.
"""

from __future__ import annotations

import asyncio
import codecs
import inspect
import os
import re
import shlex
import shutil
import signal
import time
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path

from .base import EngineError

LineHandler = Callable[[str], Awaitable[None] | None]

_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
TERM_GRACE_S = 3.0


@dataclass
class ProcResult:
    returncode: int
    elapsed_s: float
    tail: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.returncode == 0


class Tail:
    """The last ``n`` meaningful lines. Consecutive redraws of the same progress bar
    (same text before the first digit) replace each other, so a tqdm bar does not
    push the actual error out of the window."""

    def __init__(self, n: int = 60):
        self.lines: deque[str] = deque(maxlen=n)

    @staticmethod
    def _key(line: str) -> str:
        m = re.match(r"^\D*", line)
        return m.group(0) if m else line

    def add(self, line: str) -> None:
        if self.lines and "|" in line and "|" in self.lines[-1] and self._key(line) == self._key(self.lines[-1]):
            self.lines[-1] = line
            return
        self.lines.append(line)

    def list(self) -> list[str]:
        return list(self.lines)


def split_chunks(buffer: str) -> tuple[list[str], str]:
    """Split on CR or LF. Returns complete lines and the unterminated remainder."""
    parts = re.split(r"\r\n|\r|\n", buffer)
    return parts[:-1], parts[-1]


def kill_group(pid: int, sig: int = signal.SIGKILL) -> None:
    try:
        os.killpg(pid, sig)
    except (ProcessLookupError, PermissionError):
        pass


async def _call(handler: LineHandler, line: str) -> None:
    result = handler(line)
    if inspect.isawaitable(result):
        await result


async def run(
    cmd: list[str],
    on_line: LineHandler | None = None,
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    tail_lines: int = 60,
    timeout_s: float | None = None,
) -> ProcResult:
    """Run ``cmd`` to completion, feeding each output line to ``on_line``.

    Raises EngineError when the executable does not exist or on timeout; a non-zero
    exit is returned in the result (the caller knows how to explain it).
    On cancellation the process group gets SIGTERM, then SIGKILL after a grace
    period, and CancelledError is re-raised.
    """
    exe = cmd[0]
    if os.sep not in exe and shutil.which(exe, path=(env or os.environ).get("PATH")) is None:
        raise EngineError(f"`{exe}` was not found on PATH. Install it or set its full path in ~/.solostudio/config.yaml.")
    full_env = {**os.environ, "PYTHONUNBUFFERED": "1", "TERM": "dumb", **(env or {})}
    started = time.monotonic()
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            cwd=str(cwd) if cwd else None,
            env=full_env,
            start_new_session=True,  # own process group: killpg reaches uv's child python too
        )
    except FileNotFoundError as e:
        raise EngineError(f"`{exe}` was not found. Install it or fix its path in ~/.solostudio/config.yaml.") from e
    except PermissionError as e:
        raise EngineError(f"`{exe}` is not executable.") from e

    tail = Tail(tail_lines)
    log = _open_log(cmd)

    async def emit(raw: str) -> None:
        line = _ANSI.sub("", raw).rstrip()
        if not line.strip():
            return
        tail.add(line)
        if log:
            log.write(line + "\n")
        if on_line:
            await _call(on_line, line)

    async def pump() -> None:
        assert proc.stdout is not None
        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")  # bars split multi-byte chars
        buffer = ""
        while True:
            chunk = await proc.stdout.read(4096)
            if not chunk:
                break
            buffer += decoder.decode(chunk)
            lines, buffer = split_chunks(buffer)
            for raw in lines:
                await emit(raw)
        buffer += decoder.decode(b"", final=True)
        await emit(buffer)

    try:
        if timeout_s is None:
            await pump()
        else:
            try:
                await asyncio.wait_for(pump(), timeout_s)
            except TimeoutError as e:
                raise EngineError(f"`{exe}` did not finish within {timeout_s:.0f} s.") from e
        returncode = await proc.wait()
    except BaseException:
        # Cancelled, timed out, or the line handler raised: never leave the group running.
        await terminate(proc)
        raise
    finally:
        if log:
            log.write(f"# exit {proc.returncode} after {time.monotonic() - started:.1f}s\n")
            log.close()
    return ProcResult(returncode=returncode, elapsed_s=time.monotonic() - started, tail=tail.list())


def _open_log(cmd: list[str]):
    """Debugging aid: SOLOSTUDIO_ENGINE_LOG=/path/file.log appends every tool's raw output."""
    path = os.environ.get("SOLOSTUDIO_ENGINE_LOG")
    if not path:
        return None
    try:
        f = open(path, "a", encoding="utf-8")  # noqa: SIM115 - closed in run()
    except OSError:
        return None
    f.write(f"\n$ {shlex.join(cmd)}\n")
    return f


async def terminate(proc: asyncio.subprocess.Process) -> None:
    """SIGTERM the process group, SIGKILL it if it lingers, and reap the leader."""
    if proc.returncode is None:
        kill_group(proc.pid, signal.SIGTERM)
        try:
            await asyncio.wait_for(asyncio.shield(proc.wait()), TERM_GRACE_S)
        except (TimeoutError, asyncio.CancelledError):
            pass
    # Children may survive their parent (uv forwards SIGTERM, python may be mid-Metal-call).
    kill_group(proc.pid, signal.SIGKILL)
    if proc.returncode is None:
        try:
            await asyncio.wait_for(asyncio.shield(proc.wait()), 5)
        except (TimeoutError, asyncio.CancelledError):
            pass


def remove_quietly(*paths: Path | None) -> None:
    for p in paths:
        if p is None:
            continue
        try:
            p.unlink(missing_ok=True)
        except OSError:
            pass


# ---------------------------------------------------------------- failures

_HINTS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"insufficient memory|out of memory|outofmemory|metal.*(?:alloc|memory)|"
                r"memoryerror|cannot allocate|resource exhausted", re.IGNORECASE),
     "ran out of memory. Close other memory-hungry apps, or render at a smaller size (draft)"),
    (re.compile(r"gatedrepo|401 client error|access to model .* is restricted|accept .*licen[cs]e", re.IGNORECASE),
     "the model is gated: accept its licence on Hugging Face and log in with `hf auth login`"),
    (re.compile(r"repositorynotfound|repository not found|localentrynotfound|"
                r"cannot find the requested files|snapshot.*not found|no such model", re.IGNORECASE),
     "the model is not downloaded (or the name is wrong). Check the model name in settings"),
    (re.compile(r"connection(?:error| refused| reset)|max retries exceeded|name resolution", re.IGNORECASE),
     "it needed the network (probably to download a model) and could not reach it"),
    (re.compile(r"multiple of|divisible by|must be (?:a )?multiples?|invalid (?:width|height|frames)|"
                r"8k\s*\+\s*1|frame count", re.IGNORECASE),
     "the requested size or frame count is not supported"),
    (re.compile(r"no such file or directory|filenotfounderror|does not exist", re.IGNORECASE),
     "a file it needed is missing"),
]
_RELEVANT = re.compile(r"error|exception|traceback|failed|fatal|abort|killed|memory|denied|not found|invalid", re.IGNORECASE)
_TRACE_LAST = re.compile(r"^\s*[\w.]+(?:Error|Exception|Exit|Interrupt)\b.*")


def relevant_lines(tail: list[str], n: int = 6) -> list[str]:
    """The lines that explain a failure: the exception line(s) of a traceback,
    else lines that mention an error, else simply the last lines."""
    lines = [ln for ln in tail if "|" not in ln or _RELEVANT.search(ln)]  # drop progress bars
    exc = [ln.strip() for ln in lines if _TRACE_LAST.match(ln)]
    if exc:
        return exc[-n:]
    hits = [ln.strip() for ln in lines if _RELEVANT.search(ln)]
    if hits:
        return hits[-n:]
    return [ln.strip() for ln in lines[-n:]]


def explain_failure(tool: str, result: ProcResult) -> str:
    """A message a user can act on, with the last relevant output lines."""
    text = "\n".join(result.tail)
    hint = next((h for pat, h in _HINTS if pat.search(text)), None)
    if hint is None and result.returncode in (-signal.SIGKILL, 137):
        hint = "was killed by the system, most likely for lack of memory. Close other apps or render smaller"
    if hint is None:
        hint = f"exited with code {result.returncode}"
    detail = relevant_lines(result.tail)
    msg = f"{tool} failed: {hint}."
    if detail:
        msg += "\n" + "\n".join(detail)
    return msg
