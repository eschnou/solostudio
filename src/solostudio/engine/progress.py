"""Smooth, monotonic progress over a sequence of weighted phases.

Each adapter describes a job as phases with an *expected duration* (from the
calibration in `calibration.py`); the weights are those durations, so the bar
moves at roughly constant speed through the real wall time. Tool output moves
the bar to known points (a phase started, step 3/8 done); between output lines a
ticker advances it by elapsed time, capped so it never runs past the next known
point. The reported fraction never goes backwards and only reaches 1.0 on
``finish()``.
"""

from __future__ import annotations

import asyncio
import inspect
import time
from dataclasses import dataclass
from typing import Self

from .base import Progress

TICK_S = 0.5
MIN_DELTA = 0.002  # do not report changes smaller than this unless the message changed
UNIT_CAP = 0.9  # time-based interpolation stops at 90 % of the next step
PHASE_CAP = 0.95  # ...and at 95 % of a phase without steps


@dataclass
class Phase:
    key: str
    expected_s: float
    label: str


class PhaseProgress:
    def __init__(self, phases: list[Phase], progress: Progress | None, clock=time.monotonic):
        if not phases:
            raise ValueError("at least one phase")
        self.phases = phases
        self.index = {p.key: i for i, p in enumerate(phases)}
        total = sum(max(p.expected_s, 0.01) for p in phases)
        self.weights = [max(p.expected_s, 0.01) / total for p in phases]
        self.starts = [sum(self.weights[:i]) for i in range(len(phases))]
        self._progress = progress
        self._clock = clock
        self.current = 0
        self.message = phases[0].label
        self.reported = -1.0
        self.reported_message = ""
        self.value = 0.0
        # Within the current phase:
        self._phase_started = clock()
        self._units_done = 0
        self._units_total = 0
        self._last_unit_at = self._phase_started
        self._unit_s: float | None = None
        self._ticker: asyncio.Task | None = None

    # ---- inputs -------------------------------------------------------------

    async def enter(self, key: str, message: str | None = None) -> None:
        """Phase ``key`` has started (earlier phases are done)."""
        i = self.index[key]
        if i > self.current:
            self.current = i
            self._phase_started = self._clock()
            self._units_done = 0
            self._units_total = 0
            self._unit_s = None
            self._last_unit_at = self._phase_started
        if i == self.current:
            self.message = message or self.phases[i].label
        await self._emit(self._fraction())

    async def units(self, key: str, done: int, total: int, message: str | None = None,
                    unit_s: float | None = None) -> None:
        """``done`` of ``total`` steps of phase ``key`` are complete."""
        i = self.index[key]
        if i < self.current:
            return
        if i > self.current:
            await self.enter(key)
        now = self._clock()
        if total > 0:
            if done != self._units_done or total != self._units_total:
                self._last_unit_at = now
            self._units_total = total
            self._units_done = min(done, total)
        if unit_s and unit_s > 0:
            self._unit_s = unit_s
        elif self._units_done > 0:
            self._unit_s = (self._last_unit_at - self._phase_started) / self._units_done
        if message:
            self.message = message
        await self._emit(self._fraction())

    async def finish(self, message: str = "Done") -> None:
        self.message = message
        await self._emit(1.0, force=True)

    # ---- ticker -------------------------------------------------------------

    async def __aenter__(self) -> Self:
        await self._emit(0.0, force=True)
        self._ticker = asyncio.create_task(self._tick())
        return self

    async def __aexit__(self, *exc) -> None:
        if self._ticker:
            self._ticker.cancel()
            try:
                await self._ticker
            except asyncio.CancelledError:
                pass

    async def _tick(self) -> None:
        while True:
            await asyncio.sleep(TICK_S)
            await self._emit(self._fraction())

    # ---- arithmetic ---------------------------------------------------------

    def _within(self) -> float:
        """Fraction of the current phase, including time-based interpolation."""
        now = self._clock()
        phase = self.phases[self.current]
        if self._units_total > 0:
            unit_s = self._unit_s or phase.expected_s / self._units_total
            partial = min(UNIT_CAP, (now - self._last_unit_at) / max(unit_s, 1e-3))
            if self._units_done >= self._units_total:
                partial = 0.0
            return min(1.0, (self._units_done + partial) / self._units_total)
        return min(PHASE_CAP, (now - self._phase_started) / max(phase.expected_s, 1e-3))

    def _fraction(self) -> float:
        i = self.current
        return min(0.999, self.starts[i] + self.weights[i] * self._within())

    async def _emit(self, value: float, force: bool = False) -> None:
        value = max(self.value, value)  # never backwards
        self.value = value
        changed_msg = self.message != self.reported_message
        if not force and not changed_msg and value - self.reported < MIN_DELTA:
            return
        self.reported = value
        self.reported_message = self.message
        if self._progress is None:
            return
        result = self._progress(round(value, 4), self.message)
        if inspect.isawaitable(result):
            await result
