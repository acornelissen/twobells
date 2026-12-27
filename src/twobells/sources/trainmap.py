"""Match confirmed berth steps to calls on the staff departure board."""

from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from ..core.net import get_json_capped
from ..core.places import CRS, bundled_stations
from . import td

_STAFF = ("https://api1.raildata.org.uk/1010-live-departure-board---staff-version1_0/"
          "LDBSVWS/api/20220120/GetDepBoardWithDetails")
_UK = ZoneInfo("Europe/London")
MAX_AGE = 300


@dataclass(frozen=True)
class Call:
    service: str
    headcode: str
    destination: str
    crs: str
    arrival: int | None
    departure: int | None
    scheduled: int | None = None


def _time(row: dict, suffix: str, prefixes: str = "aes") -> int | None:
    for prefix in prefixes:
        value = row.get(prefix + suffix)
        if isinstance(value, str) and len(value) <= 32:
            try:
                when = datetime.fromisoformat(value)
                if when.tzinfo is None:
                    when = when.replace(tzinfo=_UK)
                return int(when.timestamp())
            except (ValueError, OverflowError, OSError):
                continue
    return None


def calls(board: dict, station: str, towards: str | None) -> list[Call]:
    if not isinstance(board, dict) or board.get("crs") != station:
        raise ValueError
    rows = board.get("trainServices") or []
    if not isinstance(rows, list) or len(rows) > 10:
        raise ValueError
    result = []
    for row in rows:
        if not isinstance(row, dict) or row.get("isCancelled"):
            continue
        code, service = row.get("trainid"), row.get("rid")
        if not isinstance(code, str) or not td.HEADCODE.fullmatch(code):
            continue
        if not isinstance(service, str) or not 1 <= len(service) <= 64:
            continue
        after = row.get("subsequentLocations")
        if not isinstance(after, list) or len(after) > 100:
            continue
        stops = [p for p in after if isinstance(p, dict) and not p.get("isCancelled")
                 and isinstance(p.get("crs"), str) and CRS.fullmatch(p["crs"])]
        if not stops or (towards and not any(p["crs"] == towards for p in stops)):
            continue
        for p in [row, *stops]:
            result.append(Call(service, code, stops[-1]["crs"], station if p is row else p["crs"],
                               _time(p, "ta"), _time(p, "td"), _time(p, "td", "s")))
    return result


def departures(station: str, towards: str | None, key: str) -> list[Call]:
    if not CRS.fullmatch(station) or not key.isascii() or not key.isprintable() or not 1 <= len(key) <= 512:
        raise ValueError
    # Keep recently departed services in view as they pass the next stations.
    start = datetime.now(_UK) - timedelta(minutes=20)
    url = f"{_STAFF}/{station}/{start:%Y%m%dT%H%M%S}?numRows=10&timeWindow=120"
    return calls(get_json_capped(url, {"x-apikey": key}, 2_000_000), station, towards)


class Tracker:
    """Only exact two-ended steps, with the expected event at a matching call."""

    def __init__(self) -> None:
        self.stations = {crs: (name, lat, lon) for name, crs, lat, lon in bundled_stations()}
        self.index: dict[tuple[str, str, str, str], list[tuple[Call, int, int]]] = defaultdict(list)
        self.headcodes: set[str] = set()
        self.recent: deque[td.Movement] = deque(maxlen=256)
        self.latest: dict[str, dict] = {}

    def update(self, services: list[Call], reference: dict[str, dict[str, set[td.Step]]]) -> None:
        self.index.clear()
        self.headcodes = {c.headcode for c in services}
        self.latest.clear()
        for call in services:
            if call.crs not in self.stations or call.destination not in self.stations:
                continue
            for steps in reference.get(call.crs, {}).values():
                for step in steps:
                    if step.kind != "B" or step.event not in ("A", "B", "C", "D"):
                        continue
                    expected = call.arrival if step.event in ("A", "C") else call.departure
                    try:
                        offset = int(step.offset)
                    except ValueError:
                        continue
                    if expected is not None and abs(offset) <= 300:
                        key = (step.area, step.origin, step.destination, call.headcode)
                        self.index[key].append((call, expected, offset))

        # Public Service Details often arrive after the first staff board.
        # Recheck the bounded set of recent steps when those calls appear.
        for move in self.recent:
            self._match(move)

    def record(self, move: td.Movement, now: float) -> None:
        stamp = move.stamp_ms / 1000
        if move.headcode not in self.headcodes or not 0 <= now - stamp < MAX_AGE:
            return
        self.recent.append(move)
        self._match(move)

    def _match(self, move: td.Movement) -> None:
        stamp = move.stamp_ms / 1000
        candidates = self.index.get((move.area, move.origin, move.destination, move.headcode), ())
        # A single signal can mark both departure from one station and approach
        # to the next. Prefer the station closest in time to the actual step.
        matches = [(abs(offset), call) for call, expected, offset in candidates
                   if abs(stamp + offset - expected) <= 600]
        if len({c.service for _, c in matches}) != 1:
            return
        closest = min(distance for distance, _ in matches)
        calls_here = {c for distance, c in matches if distance == closest}
        if len(calls_here) != 1:
            return
        call = calls_here.pop()
        if self.latest.get(call.service, {}).get("timestamp", 0) >= stamp:
            return
        name, lat, lon = self.stations[call.crs]
        self.latest[call.service] = {"headcode": call.headcode, "station": name, "lat": lat, "lon": lon,
                                     "destination": self.stations[call.destination][0], "timestamp": stamp}

    def positions(self, now: float) -> list[dict]:
        while self.recent and self.recent[0].stamp_ms / 1000 <= now - MAX_AGE:
            self.recent.popleft()
        return [v for v in self.latest.values() if 0 <= now - v["timestamp"] < MAX_AGE]

    def signals(self, calls: list[Call], station: str, now: float) -> dict[tuple[int, str], dict]:
        """Unique departures here. Staff service IDs never leave the tracker."""
        result = {}
        seen = set()
        for call in calls:
            if call.crs != station or call.scheduled is None:
                continue
            key = (call.scheduled, call.destination)
            if key in seen:
                result.pop(key, None)
                continue
            seen.add(key)
            signal = {"headcode": call.headcode}
            report = self.latest.get(call.service)
            if report and report["headcode"] == call.headcode and 0 <= now - report["timestamp"] < MAX_AGE:
                signal.update(station=report["station"], timestamp=report["timestamp"])
            result[key] = signal
        return result
