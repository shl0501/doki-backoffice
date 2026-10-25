"""Short lived, bounded cache for read-only dashboard query results.

Sensitive member records stay in the dashboard task's memory, never browser storage.
"""

import copy
import time
from collections import OrderedDict
from threading import Lock

from fastapi.encoders import jsonable_encoder


class DashboardCache:
    def __init__(self, ttl_seconds: int = 120, max_entries: int = 256):
        self.ttl_seconds = ttl_seconds
        self.max_entries = max_entries
        self._entries: OrderedDict[tuple, tuple[float, object]] = OrderedDict()
        self._lock = Lock()
        self._generation = 0

    def get(self, key: tuple):
        now = time.monotonic()
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return None
            expiry, value = entry
            if expiry <= now:
                del self._entries[key]
                return None
            self._entries.move_to_end(key)
            return copy.deepcopy(value)

    def put(self, key: tuple, value, generation: int) -> None:
        encoded = jsonable_encoder(value)
        with self._lock:
            if generation != self._generation:
                return
            self._entries[key] = (time.monotonic() + self.ttl_seconds, encoded)
            self._entries.move_to_end(key)
            while len(self._entries) > self.max_entries:
                self._entries.popitem(last=False)

    def generation(self) -> int:
        with self._lock:
            return self._generation

    def clear(self) -> None:
        with self._lock:
            self._generation += 1
            self._entries.clear()


dashboard_cache = DashboardCache()
