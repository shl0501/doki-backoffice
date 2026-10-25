"""Small per-client limiter for the single-task dashboard login."""

import time
from collections import deque
from threading import Lock


class LoginRateLimiter:
    def __init__(self, max_failures: int = 5, window_seconds: int = 900):
        self.max_failures = max_failures
        self.window_seconds = window_seconds
        self._failures: dict[str, deque[float]] = {}
        self._lock = Lock()

    def retry_after(self, client: str) -> int:
        now = time.monotonic()
        with self._lock:
            failures = self._failures.get(client)
            if failures is None:
                return 0
            self._trim(failures, now)
            if not failures:
                del self._failures[client]
                return 0
            if len(failures) < self.max_failures:
                return 0
            return max(1, int(failures[0] + self.window_seconds - now) + 1)

    def failed(self, client: str) -> None:
        now = time.monotonic()
        with self._lock:
            failures = self._failures.setdefault(client, deque())
            self._trim(failures, now)
            failures.append(now)
            # Bound memory even when many different clients try the login.
            if len(self._failures) > 4096:
                for key, attempts in list(self._failures.items()):
                    self._trim(attempts, now)
                    if not attempts:
                        del self._failures[key]
                if len(self._failures) > 4096:
                    self._failures.pop(next(iter(self._failures)))

    def succeeded(self, client: str) -> None:
        with self._lock:
            self._failures.pop(client, None)

    def _trim(self, failures: deque[float], now: float) -> None:
        while failures and failures[0] <= now - self.window_seconds:
            failures.popleft()
