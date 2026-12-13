"""In-flight generation job cancellation registry."""

from __future__ import annotations

import asyncio
from threading import RLock


class JobCancellationRegistry:
    """Tracks asyncio.Event cancellation signals for active chat streams and image tasks."""

    def __init__(self) -> None:
        self._events: dict[str, asyncio.Event] = {}
        self._lock = RLock()

    def register(self, job_id: str) -> asyncio.Event:
        ev = asyncio.Event()
        with self._lock:
            self._events[job_id] = ev
        return ev

    def cancel(self, job_id: str) -> bool:
        with self._lock:
            ev = self._events.get(job_id)
            if ev is None:
                return False
            ev.set()
            return True

    def unregister(self, job_id: str) -> None:
        with self._lock:
            self._events.pop(job_id, None)


job_registry = JobCancellationRegistry()
