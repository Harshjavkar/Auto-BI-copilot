"""Per-session sliding-window rate limit, checked before any model call."""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable

_WINDOW_SECONDS = 60.0


class SessionRateLimiter:
    """Allows at most ``limit`` questions per session in any 60 s window. Process-wide."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def allow(self, session_id: str, limit: int) -> bool:
        """Record a question and return True, or return False if the limit is reached."""
        now = self._clock()
        with self._lock:
            hits = self._hits.setdefault(session_id, deque())
            while hits and now - hits[0] >= _WINDOW_SECONDS:
                hits.popleft()
            if len(hits) >= limit:
                return False
            hits.append(now)
            return True

    def forget(self, session_id: str) -> None:
        with self._lock:
            self._hits.pop(session_id, None)


RATE_LIMITER = SessionRateLimiter()
