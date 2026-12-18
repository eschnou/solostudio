"""The job queue: one worker, one job at a time (one GPU).

Lowest priority number first, FIFO within a priority. Duplicate queued jobs for
the same slot are coalesced. The work itself is done by a runner callback
(`pipeline.Studio._run_job`), which builds the request when the job starts.
"""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import logging
import time
from collections import deque
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager

from .engine.base import EngineError
from .events import EventBus
from .models import Job, JobKind, Quality

log = logging.getLogger("solostudio.jobs")

RECENT = 50
PROGRESS_INTERVAL_S = 0.25


def priority(kind: JobKind, quality: Quality | None) -> int:
    if kind in ("ref", "still"):
        return 0
    if kind == "music":
        return 1
    if kind == "clip":
        return 3 if quality == "final" else 2
    return 9


class JobContext:
    """Handed to the runner: progress reporting and ETA."""

    def __init__(self, queue: JobQueue, job: Job) -> None:
        self._queue = queue
        self.job = job
        self.estimate_s: float | None = None

    def set_estimate(self, seconds: float | None) -> None:
        self.estimate_s = seconds
        if seconds is not None:
            self.job.eta_s = round(seconds, 1)
            self._queue._emit(self.job, force=True)

    async def progress(self, fraction: float, message: str = "") -> None:
        job = self.job
        fraction = max(0.0, min(1.0, float(fraction)))
        job.progress = max(job.progress, round(fraction, 4))
        if message:
            job.message = message
        elapsed = time.time() - (job.started_at or time.time())
        if job.progress >= 0.03:
            job.eta_s = round(max(0.0, elapsed * (1 - job.progress) / job.progress), 1)
        elif self.estimate_s is not None:
            job.eta_s = round(max(0.0, self.estimate_s - elapsed), 1)
        self._queue._emit(job)


Runner = Callable[[Job, JobContext], Awaitable[None]]
FinishHook = Callable[[Job], None]


class JobQueue:
    def __init__(self, bus: EventBus, runner: Runner, on_finish: FinishHook | None = None) -> None:
        self.bus = bus
        self.runner = runner
        self.on_finish = on_finish
        self._queued: list[tuple[int, int, Job]] = []
        self._recent: deque[Job] = deque(maxlen=RECENT)
        self._seq = itertools.count()
        self._running: Job | None = None
        self._running_task: asyncio.Task | None = None
        self._wake = asyncio.Event()
        self._idle = asyncio.Event()
        self._idle.set()
        self._worker: asyncio.Task | None = None
        self._last_emit: dict[str, float] = {}
        self._stopping = False
        self._holds = 0

    # ── lifecycle ──

    def start(self) -> None:
        self._stopping = False
        if self._worker is None or self._worker.done():
            self._worker = asyncio.create_task(self._loop(), name="solostudio-jobs")

    async def stop(self) -> None:
        self._stopping = True
        self.cancel_all()
        if self._worker:
            self._worker.cancel()
            with contextlib.suppress(BaseException):
                await self._worker
            self._worker = None

    # ── queries ──

    def list(self) -> list[Job]:
        active = ([self._running] if self._running else []) + [j for _, _, j in sorted(self._queued)]
        return active + list(reversed(self._recent))

    def get(self, job_id: str) -> Job | None:
        if self._running and self._running.id == job_id:
            return self._running
        for _, _, j in self._queued:
            if j.id == job_id:
                return j
        return next((j for j in self._recent if j.id == job_id), None)

    def active(self, project_id: str | None = None) -> list[Job]:
        jobs = ([self._running] if self._running else []) + [j for _, _, j in self._queued]
        return [j for j in jobs if project_id is None or j.project_id == project_id]

    async def wait_idle(self, timeout: float = 60) -> None:
        await asyncio.wait_for(self._idle.wait(), timeout)

    # ── mutations ──

    def submit(self, job: Job) -> Job:
        for _, _, q in self._queued:
            if (q.project_id, q.kind, q.target, q.quality) == (job.project_id, job.kind, job.target, job.quality):
                if job.params:
                    q.params.update(job.params)
                return q
        job.status = "queued"
        self._queued.append((priority(job.kind, job.quality), next(self._seq), job))
        self._idle.clear()
        self._wake.set()
        self._emit(job, force=True)
        return job

    def cancel(self, job_id: str) -> Job | None:
        for item in self._queued:
            if item[2].id == job_id:
                self._queued.remove(item)
                self._finish(item[2], "cancelled")
                self._check_idle()
                return item[2]
        if self._running and self._running.id == job_id:
            if self._running_task and not self._running_task.done():
                self._running_task.cancel()
            return self._running
        return self.get(job_id)

    def cancel_all(self, project_id: str | None = None) -> int:
        n = 0
        for _, _, job in list(self._queued):
            if project_id is None or job.project_id == project_id:
                self.cancel(job.id)
                n += 1
        if self._running and (project_id is None or self._running.project_id == project_id):
            self.cancel(self._running.id)
            n += 1
        return n

    # ── internals ──

    def _emit(self, job: Job, force: bool = False) -> None:
        now = time.monotonic()
        if not force and now - self._last_emit.get(job.id, 0) < PROGRESS_INTERVAL_S:
            return
        self._last_emit[job.id] = now
        self.bus.publish("job", {"job": job.model_dump(mode="json")})

    def _finish(self, job: Job, status: str, error: str | None = None) -> None:
        job.status = status  # type: ignore[assignment]
        job.finished_at = time.time()
        job.error = error
        if status == "done":
            job.progress, job.eta_s = 1.0, 0.0
        else:
            job.eta_s = None
        self._recent.append(job)
        self._last_emit.pop(job.id, None)
        self._emit(job, force=True)
        if self.on_finish:
            try:
                self.on_finish(job)
            except Exception:
                log.exception("job finish hook failed")

    def _check_idle(self) -> None:
        if not self._queued and self._running is None:
            self._idle.set()

    @contextmanager
    def hold(self) -> Iterator[None]:
        """Start no new job while held (the running one carries on).

        The assistant holds the queue for the length of a turn: the language model
        shares the GPU's memory with the renders, and the server refuses or aborts
        answers when a render starts under it. Jobs queued meanwhile, including the
        ones the assistant asks for, start when the turn ends.
        """
        self._holds += 1
        try:
            yield
        finally:
            self._holds -= 1
            if self._holds == 0:
                self._wake.set()

    async def wait_running(self) -> None:
        """Wait until the job that is running now (if any) has ended."""
        while self._running is not None:
            await asyncio.sleep(0.25)

    @property
    def running(self) -> Job | None:
        return self._running

    def _next(self) -> Job | None:
        if not self._queued or self._holds:
            return None
        item = min(self._queued)
        self._queued.remove(item)
        return item[2]

    async def _loop(self) -> None:
        while not self._stopping:
            job = self._next()
            if job is None:
                self._check_idle()
                self._wake.clear()
                await self._wake.wait()
                continue
            await self._run(job)

    async def _run(self, job: Job) -> None:
        self._running = job
        job.status = "running"
        job.started_at = time.time()
        job.progress = 0.0
        self._emit(job, force=True)
        ctx = JobContext(self, job)
        log.info("job %s start: %s %s", job.id, job.kind, job.label or job.target or "")
        task = asyncio.create_task(self.runner(job, ctx), name=f"job-{job.id}")
        self._running_task = task
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            me = asyncio.current_task()
            if not task.done() or (me is not None and me.cancelling()):
                # the worker itself is being stopped: stop the job too
                task.cancel()
                with contextlib.suppress(BaseException):
                    await task
                self._running = None
                self._running_task = None
                self._finish(job, "cancelled")
                raise
        except BaseException:  # noqa: BLE001, S110 - the outcome is read from the task below
            pass
        self._running = None
        self._running_task = None
        status, error = "done", None
        if task.cancelled():
            status = "cancelled"
        else:
            exc = task.exception()
            if exc is not None:
                status = "failed"
                error = _error_text(exc)
                if not isinstance(exc, EngineError):
                    log.error("job %s crashed", job.id, exc_info=exc)
        dur = time.time() - (job.started_at or time.time())
        log.info("job %s %s in %.1fs%s", job.id, status, dur, f": {error.splitlines()[-1]}" if error else "")
        self._finish(job, status, error)
        self._check_idle()


def _error_text(exc: BaseException) -> str:
    text = str(exc).strip() or type(exc).__name__
    lines = text.splitlines()
    if len(lines) > 12:
        text = "\n".join(lines[-12:])
    return text[-2000:]
