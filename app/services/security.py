from __future__ import annotations

from dataclasses import dataclass
import threading
import time


@dataclass
class _WindowCounter:
    count: int
    window_start: int


class ApiRateLimiter:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counters: dict[str, _WindowCounter] = {}

    def allow(self, key: str, limit: int, window_seconds: int = 60) -> bool:
        if limit <= 0:
            return True
        now = int(time.time())
        window_start = now - (now % window_seconds)
        counter_key = f"{key}:{window_start}"
        cutoff = window_start - window_seconds

        with self._lock:
            stale_keys = [k for k in self._counters if int(k.rsplit(":", 1)[1]) <= cutoff]
            for stale in stale_keys:
                self._counters.pop(stale, None)

            current = self._counters.get(counter_key)
            if current is None:
                self._counters[counter_key] = _WindowCounter(count=1, window_start=window_start)
                return True
            if current.count >= limit:
                return False
            current.count += 1
            return True

    def clear(self) -> None:
        with self._lock:
            self._counters.clear()


api_rate_limiter = ApiRateLimiter()
