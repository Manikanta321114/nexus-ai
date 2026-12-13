"""Lightweight async sliding-window rate limiter for local & public deployments."""

from __future__ import annotations

import asyncio
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request, status


class SlidingWindowRateLimiter:
    """In-memory sliding-window rate limiter keyed by client IP + route bucket."""

    def __init__(self, max_requests: int = 60, window_seconds: int = 60) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._buckets: dict[str, deque[float]] = defaultdict(deque)
        self._lock = asyncio.Lock()

    def reset(self) -> None:
        self._buckets.clear()

    async def check(self, key: str, limit_override: int | None = None) -> None:
        limit = limit_override or self.max_requests
        now = time.monotonic()
        cutoff = now - self.window_seconds
        async with self._lock:
            now_prune_needed = len(self._buckets) > 512
            if now_prune_needed:
                stale_keys = [
                    k for k, dq in self._buckets.items() if not dq or dq[-1] < cutoff
                ]
                for sk in stale_keys:
                    del self._buckets[sk]

            q = self._buckets[key]
            while q and q[0] < cutoff:
                q.popleft()
            if len(q) >= limit:
                retry_after = max(1, int(self.window_seconds - (now - q[0])))
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail={
                        "error_code": "LOCAL_RATE_LIMITED",
                        "message": f"Too many requests. Please wait {retry_after}s and try again.",
                        "retry_after_seconds": retry_after,
                    },
                    headers={"Retry-After": str(retry_after)},
                )
            q.append(now)


def client_rate_key(request: Request, bucket: str) -> str:
    host = request.client.host if request.client else "unknown"
    return f"{bucket}:{host}"
