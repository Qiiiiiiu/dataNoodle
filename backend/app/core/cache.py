from __future__ import annotations

import hashlib
import time
from typing import Any


class TTLCache:
    """Lightweight in-process TTL cache (swappable to Redis in production)."""

    def __init__(self, default_ttl_seconds: int = 300, max_entries: int = 512) -> None:
        self.default_ttl_seconds = default_ttl_seconds
        self.max_entries = max_entries
        self._store: dict[str, tuple[float, Any]] = {}

    @staticmethod
    def make_key(*parts: str) -> str:
        joined = "|".join(parts)
        return hashlib.sha256(joined.encode("utf-8")).hexdigest()

    def get(self, key: str) -> Any | None:
        entry = self._store.get(key)
        if entry is None:
            return None
        expires_at, value = entry
        if time.monotonic() > expires_at:
            self._store.pop(key, None)
            return None
        return value

    def set(self, key: str, value: Any, ttl_seconds: int | None = None) -> None:
        if len(self._store) >= self.max_entries:
            self._evict_expired_or_oldest()
        ttl = ttl_seconds if ttl_seconds is not None else self.default_ttl_seconds
        self._store[key] = (time.monotonic() + ttl, value)

    def clear(self) -> None:
        self._store.clear()

    def _evict_expired_or_oldest(self) -> None:
        now = time.monotonic()
        expired = [k for k, (exp_ts, _) in self._store.items() if exp_ts <= now]
        for k in expired:
            self._store.pop(k, None)
        if len(self._store) >= self.max_entries and self._store:
            oldest_key = min(self._store, key=lambda k: self._store[k][0])
            self._store.pop(oldest_key, None)
