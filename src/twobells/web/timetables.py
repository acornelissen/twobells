"""Local day lookups share a single reader and a small cache on the Pi."""

from __future__ import annotations

import json
import threading
import time
from datetime import date, datetime
from pathlib import Path

from ..dashboard.planning import timetable
from ..settings import schema
from ..settings.store import Store
from ..sources.holidays import CACHE_NAME
from ..timetable import build, trams


def _stamp(path: Path) -> tuple | None:
    try:
        stat = path.stat()
    except FileNotFoundError:
        return None
    return stat.st_ino, stat.st_size, stat.st_mtime_ns


class Timetables:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cache: dict[tuple, bytes] = {}
        self._expires = 0.0

    def read(self, store: Store, requested: str) -> bytes | None:
        """None for a bad date. Don't queue up web threads behind a large file."""
        try:
            day = date.fromisoformat(requested)
        except ValueError:
            return None
        if day.isoformat() != requested:
            return None
        if not self._lock.acquire(timeout=1):
            raise TimeoutError
        try:
            # Stamp before reading. A concurrent save must never cache old
            # settings (including hidden modes) under the new file's stamp.
            paths = [store.folder / name for name in (build.FILE_NAME, trams.FILE_NAME, CACHE_NAME)]
            stamps = tuple(_stamp(p) for p in [store.config_path, store.settings_file, *paths])
            data = store.data()
            now = datetime.now(schema.zone(data))
            if not 0 <= (day - now.date()).days <= 28:
                return None
            key = (day, now.date(), now.utcoffset(), stamps)
            if time.monotonic() >= self._expires:
                self._cache.clear()
                self._expires = time.monotonic() + 300
            if key not in self._cache:
                result = timetable(store.folder, data, now, day)
                body = json.dumps(result, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()
                if len(self._cache) >= 2:
                    self._cache.pop(next(iter(self._cache)))
                self._cache[key] = body
            return self._cache[key]
        finally:
            self._lock.release()
