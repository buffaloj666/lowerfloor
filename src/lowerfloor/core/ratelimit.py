from __future__ import annotations

import threading
import time


class RateLimiter:
    """Ensures at least `min_interval` seconds between requests (thread-safe)."""

    def __init__(self, min_interval: float = 1.0) -> None:
        self.min_interval = min_interval
        self._next = 0.0
        self._lock = threading.Lock()

    def wait(self) -> None:
        with self._lock:
            now = time.monotonic()
            delay = self._next - now
            self._next = max(now, self._next) + self.min_interval
        if delay > 0:
            time.sleep(delay)

    def penalize(self, retry_after: str | None) -> None:
        try:
            seconds = float(retry_after) if retry_after else 30.0
        except ValueError:
            seconds = 30.0
        with self._lock:
            self._next = max(self._next, time.monotonic() + seconds)
