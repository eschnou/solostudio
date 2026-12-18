"""The subprocess runner, failure explanations and the progress tracker, with
small fake processes (no models)."""

from __future__ import annotations

import asyncio
import os
import signal
import sys
import time
from pathlib import Path

import pytest

from solostudio.engine import proc
from solostudio.engine.base import EngineError
from solostudio.engine.progress import Phase, PhaseProgress

PY = sys.executable


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


async def test_run_streams_cr_and_lf_lines() -> None:
    script = (
        "import sys, time\n"
        "sys.stderr.write('  0%|  | 0/3 [00:00<?, ?it/s]\\r'); sys.stderr.flush()\n"
        "sys.stderr.write(' 33%|# | 1/3 [00:01<00:02, 1.00s/it]\\r'); sys.stderr.flush()\n"
        "print('[Encoding prompt] ...')\n"
        "print('caf\\u00e9 \\u2588 done')\n"
    )
    seen: list[str] = []
    result = await proc.run([PY, "-c", script], seen.append)
    assert result.ok and result.returncode == 0
    assert "  0%|  | 0/3 [00:00<?, ?it/s]" in seen
    assert "[Encoding prompt] ..." in seen
    assert "café █ done" in seen


async def test_run_reports_exit_code_and_tail() -> None:
    script = "import sys\nfor i in range(100): print('line', i)\nprint('ValueError: boom'); sys.exit(3)"
    result = await proc.run([PY, "-c", script], tail_lines=10)
    assert result.returncode == 3 and not result.ok
    assert len(result.tail) == 10 and result.tail[-1] == "ValueError: boom"


async def test_missing_executable_is_an_engine_error() -> None:
    with pytest.raises(EngineError, match="not found"):
        await proc.run(["definitely-not-a-real-binary-xyz", "--help"])


async def test_cancel_kills_the_whole_process_group(tmp_path: Path) -> None:
    """Like `uv run`: a parent that spawns a child python. Both must die on cancel."""
    script = (
        "import subprocess, sys, time\n"
        f"c = subprocess.Popen([{PY!r}, '-c', 'import time; time.sleep(60)'])\n"
        "print('child', c.pid, flush=True)\n"
        "time.sleep(60)\n"
    )
    pids: list[int] = []

    def on_line(line: str) -> None:
        if line.startswith("child "):
            pids.append(int(line.split()[1]))

    task = asyncio.create_task(proc.run([PY, "-c", script], on_line))
    for _ in range(100):
        if pids:
            break
        await asyncio.sleep(0.05)
    assert pids, "the fake tool did not start"
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    deadline = time.monotonic() + 3
    while alive(pids[0]) and time.monotonic() < deadline:
        await asyncio.sleep(0.05)
    assert not alive(pids[0]), "grandchild survived cancellation"


async def test_cancel_escalates_to_sigkill_when_term_is_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(proc, "TERM_GRACE_S", 0.3)
    script = "import signal, time\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\nprint('ready', flush=True)\ntime.sleep(60)"
    ready = asyncio.Event()
    task = asyncio.create_task(proc.run([PY, "-c", script], lambda line: ready.set()))
    await asyncio.wait_for(ready.wait(), 5)
    started = time.monotonic()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert time.monotonic() - started < 3


async def test_timeout_is_an_engine_error() -> None:
    with pytest.raises(EngineError, match="did not finish"):
        await proc.run([PY, "-c", "import time; time.sleep(30)"], timeout_s=0.3)


def test_tail_collapses_progress_redraws() -> None:
    t = proc.Tail(5)
    for i in range(50):
        t.add(f"Denoising (ancestral):  {i}%|##| {i}/50 [00:01<00:02, 1.0s/it]")
    t.add("Traceback (most recent call last):")
    t.add("RuntimeError: [METAL] Command buffer execution failed: Insufficient Memory")
    assert len(t.list()) == 3
    assert t.list()[0].startswith("Denoising (ancestral):  49%")


@pytest.mark.parametrize(("tail", "code", "needle"), [
    (["Traceback (most recent call last):", '  File "x.py", line 1',
      ("RuntimeError: [METAL] Command buffer execution failed: Insufficient Memory "
      "(kIOGPUCommandBufferCallbackErrorOutOfMemory)")], 1, "ran out of memory"),
    (["huggingface_hub.errors.RepositoryNotFoundError: 404 Client Error. Repository Not Found for url"], 1,
     "not downloaded"),
    (["huggingface_hub.errors.GatedRepoError: 401 Client Error."], 1, "gated"),
    (["Denoising (ancestral):  12%|# | 1/8 [00:05<00:36,  5.21s/it]"], -signal.SIGKILL, "killed by the system"),
    (["ValueError: height must be divisible by 32"], 1, "size or frame count"),
    (["something odd"], 2, "exited with code 2"),
])
def test_explain_failure(tail: list[str], code: int, needle: str) -> None:
    msg = proc.explain_failure("Video model", proc.ProcResult(returncode=code, elapsed_s=1.0, tail=tail))
    assert msg.startswith("Video model failed: ")
    assert needle in msg


def test_relevant_lines_prefers_the_exception() -> None:
    tail = ["[Encoding prompt] done in 6.7s", "Traceback (most recent call last):", '  File "a.py"',
            "    raise X", "FileNotFoundError: [Errno 2] No such file or directory: 'still.png'"]
    assert proc.relevant_lines(tail) == ["FileNotFoundError: [Errno 2] No such file or directory: 'still.png'"]


# ---------------------------------------------------------------- progress


class Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


async def test_phase_progress_weights_and_never_backwards() -> None:
    clock, seen = Clock(), []
    pp = PhaseProgress([Phase("a", 10, "A"), Phase("b", 30, "B")], lambda f, m: seen.append((f, m)), clock=clock)
    await pp.enter("a")
    clock.t = 5
    await pp._emit(pp._fraction())
    assert seen[-1][0] == pytest.approx(0.125)  # half of a 25 % phase
    await pp.units("b", 1, 3, "B 1/3")
    assert seen[-1] == (pytest.approx(0.25 + 0.75 / 3), "B 1/3")
    await pp.enter("a")  # stale event: ignored
    await pp.units("b", 0, 3)  # counter reset: never goes backwards
    assert seen[-1][0] >= 0.5
    clock.t = 1000  # long stall: interpolation stops short of the next step
    await pp._emit(pp._fraction())
    assert seen[-1][0] < 0.25 + 0.75 * 2 / 3
    await pp.finish()
    assert seen[-1] == (1.0, "Done")
    values = [f for f, _ in seen]
    assert values == sorted(values)


async def test_phase_progress_accepts_async_callbacks() -> None:
    got: list[float] = []

    async def cb(f: float, m: str) -> None:
        got.append(f)

    async with PhaseProgress([Phase("x", 1, "X")], cb) as pp:
        await pp.finish()
    assert got[0] == 0.0 and got[-1] == 1.0
