"""Tiny sqlite key -> JSON cache with per-entry TTL.

Path comes from LSTOOLS_CACHE_DB; when unset the cache lives in memory
for the life of the process. None is never stored: failures are not cached.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import config


class Cache:
    def __init__(self, path: str | None, *, clock: Callable[[], float] = time.time) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        if path:
            Path(path).expanduser().parent.mkdir(parents=True, exist_ok=True)
            target = str(Path(path).expanduser())
        else:
            target = ":memory:"
        self._conn = sqlite3.connect(target, check_same_thread=False)
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS cache ("
            " key TEXT PRIMARY KEY, value TEXT NOT NULL, expires_at REAL NOT NULL)"
        )
        self._conn.commit()

    @classmethod
    def from_env(cls) -> Cache:
        return cls(config.env(config.ENV_CACHE_DB))

    def get(self, key: str) -> Any | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT value, expires_at FROM cache WHERE key = ?", (key,)
            ).fetchone()
        if row is None:
            return None
        value, expires_at = row
        if expires_at <= self._clock():
            return None
        return json.loads(value)

    def set(self, key: str, value: Any, ttl_seconds: float) -> None:
        if value is None:
            raise ValueError("Refusing to cache None (failures must not be cached).")
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO cache (key, value, expires_at) VALUES (?, ?, ?)",
                (key, json.dumps(value), self._clock() + ttl_seconds),
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()
