"""In-process pub/sub feeding the SSE stream (`GET /api/events`).

Each subscriber has a bounded buffer. When a slow client's buffer is full, the
oldest `job` event is dropped first (progress is superseded by the next one),
then the oldest event of any kind.
"""

from __future__ import annotations

import asyncio
import json
from collections import deque
from typing import Any

MAX_BUFFER = 256


class Subscriber:
    def __init__(self, maxsize: int = MAX_BUFFER) -> None:
        self._buf: deque[tuple[str, str]] = deque()
        self._maxsize = maxsize
        self._wake = asyncio.Event()
        self.closed = False
        self.dropped = 0

    def push(self, event: str, payload: str) -> None:
        if self.closed:
            return
        if len(self._buf) >= self._maxsize:
            idx = next((i for i, (e, _) in enumerate(self._buf) if e == "job"), 0)
            del self._buf[idx]
            self.dropped += 1
        self._buf.append((event, payload))
        self._wake.set()

    async def get(self, timeout: float | None = None) -> tuple[str, str] | None:
        """Next (event, json) or None on timeout."""
        while not self._buf:
            self._wake.clear()
            try:
                await asyncio.wait_for(self._wake.wait(), timeout)
            except TimeoutError:
                return None
        return self._buf.popleft()

    def pending(self) -> int:
        return len(self._buf)


class EventBus:
    def __init__(self) -> None:
        self._subs: set[Subscriber] = set()

    def subscribe(self) -> Subscriber:
        sub = Subscriber()
        self._subs.add(sub)
        return sub

    def unsubscribe(self, sub: Subscriber) -> None:
        sub.closed = True
        self._subs.discard(sub)

    @property
    def subscriber_count(self) -> int:
        return len(self._subs)

    def publish(self, event: str, data: dict[str, Any]) -> None:
        if not self._subs:
            return
        payload = json.dumps(data, ensure_ascii=False, default=str)
        for sub in list(self._subs):
            sub.push(event, payload)


def sse(event: str, payload: str) -> str:
    return f"event: {event}\ndata: {payload}\n\n"
