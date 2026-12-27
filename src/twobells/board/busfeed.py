"""Private, short-lived bus positions from the fetch service for HDMI."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from threading import Lock

from ..sources.bods import MAX_RESPONSE_BYTES, fresh
from ..sources.bodsbus import PositionBatch
from .runfolder import RunFile
from .state import vehicle_from_dict, vehicle_to_dict


class BusFeed:
    def __init__(self, folder: Path):
        self.file = RunFile(folder, "bus-positions.json", MAX_RESPONSE_BYTES,
                            lambda data: isinstance(data, dict), "bus positions")
        self._lock = Lock()
        self._closed = False

    def close(self) -> None:
        # A poll still in flight when settings change must not overwrite its successor.
        with self._lock:
            self._closed = True
            self.file.forget()

    def publish(self, scope: str, now: datetime, batch: PositionBatch) -> None:
        items = None if batch.vehicles is None else [vehicle_to_dict(v) for v in batch.vehicles]
        with self._lock:
            if not self._closed:
                self.file.keep({"scope": scope, "at": now.timestamp(), "whole": batch.whole, "items": items})

    def read(self, scope: str, now: datetime, seconds: float) -> PositionBatch | None:
        data = self.file.read()
        if not isinstance(data, dict) or data.get("scope") != scope:
            return None
        stamp, whole = data.get("at"), data.get("whole")
        if type(stamp) is not float or not 0 <= now.timestamp() - stamp < seconds or type(whole) is not bool:
            return None
        if "items" in data and data["items"] is None:
            return PositionBatch(None, whole)
        items = data.get("items")
        if not isinstance(items, list):
            return None
        try:
            vehicles = [vehicle_from_dict(item) for item in items]
            if any(v.origin_aimed is not None and v.origin_aimed.tzinfo is None for v in vehicles):
                return None
            return PositionBatch([v for v in vehicles if fresh(v, now)], whole)
        except (TypeError, ValueError, OverflowError):
            return None
