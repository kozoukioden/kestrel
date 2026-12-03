"""Smooth Token-Bucket bandwidth shaper for global, focus-mode, and per-task throttling."""

from __future__ import annotations

import asyncio
import time


class TokenBucketThrottle:
    """Async token-bucket limiter allowing live updates without stalling active workers."""

    def __init__(self, bytes_per_sec: int = 0) -> None:
        self._rate = max(0, int(bytes_per_sec))
        self._tokens = float(self._rate)
        self._last = time.monotonic()
        self._lock = asyncio.Lock()

    @property
    def rate(self) -> int:
        return self._rate

    def set_limit(self, bytes_per_sec: int) -> None:
        new_rate = max(0, int(bytes_per_sec))
        self._rate = new_rate
        if new_rate > 0:
            self._tokens = min(self._tokens, float(new_rate))

    async def acquire(self, n_bytes: int) -> None:
        if self._rate <= 0 or n_bytes <= 0:
            return
        remaining = float(n_bytes)
        while remaining > 0:
            wait_time = 0.0
            async with self._lock:
                rate = self._rate
                if rate <= 0:
                    return
                now = time.monotonic()
                elapsed = max(0.0, now - self._last)
                self._last = now
                burst = max(float(rate), 65536.0)
                self._tokens = min(burst, self._tokens + elapsed * rate)
                take = min(remaining, max(16384.0, float(rate) * 0.25))
                if self._tokens >= take:
                    self._tokens -= take
                    remaining -= take
                else:
                    deficit = take - self._tokens
                    wait_time = min(0.5, deficit / float(rate))
            if wait_time > 0:
                await asyncio.sleep(wait_time)
