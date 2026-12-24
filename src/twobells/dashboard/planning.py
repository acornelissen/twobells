"""A civil day's departures from the saved timetables. No live lookups.

A service day can run past midnight. At any stop a call before minute
1440 belongs to the requested service day, and one after to yesterday's.
"""

from __future__ import annotations

import json
from datetime import date, datetime, time, timedelta
from pathlib import Path

from ..board.config import walk_times
from ..core.model import iso, line_order, row_id, zoned
from ..core.walk import WalkTimes
from ..settings import modes, schema
from ..settings.config import switched_on, table, texts
from ..sources import bodsbus, holidays
from ..sources.livebus import heading_to
from ..timetable import build, trams
from ..timetable.model import Journey

MAX_ROWS = 2000  # per mode, earliest first
# Metrolink's compact saved JSON is usually a few hundred kB. Its reader
# holds the text, decoded objects and calls together in the Pi's web process.
MAX_TRAM_BYTES = 2_000_000
_DAY = timedelta(days=1)


def bus_trip(journey: Journey, service_day: date) -> str:
    """One bus across the stops it serves, including after midnight.
    Journey codes can be empty or reused, so include the route and times."""
    return row_id("bus-trip", json.dumps([
        service_day.isoformat(), journey.operator, journey.line, journey.journey_code,
        [(c.atco, c.minute) for c in journey.calls],
    ], separators=(",", ":")))


def _empty(state: str, note: str = "") -> dict:
    return {"state": state, "note": note, "rows": []}


def _order(row: dict) -> tuple:
    return row["scheduled_at"], line_order(row["line"]), row["destination"], row["stop"], row["trip"]


class _Rows:
    """Retain only the earliest departures even when the file isn't sorted."""

    def __init__(self) -> None:
        self.rows: dict[tuple, dict] = {}
        self.truncated = False
        self.covered = False
        self.routes: dict[tuple[str, str, str], bool] = {}
        self.unchecked = False

    def coverage(self, line: str, destination: str, stop: str, current: bool, expired: bool) -> None:
        """A newer calendar for the same route can replace an expired one.
        Future routes alone don't cast doubt on today's departures."""
        if not (current or expired):
            return
        self.covered |= current
        key = (line, destination, stop)
        if key in self.routes or (len(self.routes) < MAX_ROWS and all(len(s) <= 100 for s in key)):
            self.routes[key] = current or self.routes.get(key, False)
        else:
            self.unchecked = True

    def add(self, trip: str, line: str, destination: str, stop: str, leaves: datetime,
            arrives: datetime | None, walk: int | None) -> None:
        if not all(isinstance(s, str) and len(s) <= 100 for s in (line, destination, stop)):
            raise ValueError("Invalid departure text")
        key = (trip, stop, leaves)
        self.rows[key] = {"trip": trip, "line": line, "destination": destination, "stop": stop,
                          "scheduled_at": iso(leaves), "arrives_at": iso(arrives), "walk_min": walk}
        if len(self.rows) >= 2 * MAX_ROWS:
            self.truncated = True
            earliest = sorted(self.rows, key=lambda k: _order(self.rows[k]))[:MAX_ROWS]
            self.rows = {k: self.rows[k] for k in earliest}

    def result(self, note: str = "") -> dict:
        if not self.covered and not self.rows:
            return _empty("outside", "The saved timetable does not cover this date.")
        notes = [note]
        if not self.covered:
            notes.append("Only services continuing from the previous day are listed.")
        elif self.unchecked or not all(self.routes.values()):
            notes.append("Timetable coverage may have ended for some routes.")
        if self.truncated or len(self.rows) > MAX_ROWS:
            notes.append(f"Only the first {MAX_ROWS:,} departures are listed.")
        note = " ".join(filter(None, notes))
        return {"state": "partial" if note else "ready", "note": note,
                "rows": sorted(self.rows.values(), key=_order)[:MAX_ROWS]}


def _buses(folder: Path, section: dict, now: datetime, day: date, walk: WalkTimes) -> dict:
    zone = now.tzinfo
    if zone is None:
        raise ValueError("Bus queries need the board’s time zone")
    if schema.bus_source(section) != "bods":
        return _empty("unavailable", "TransportAPI does not supply a saved timetable.")
    stops = table(section, "stops", "[bus.stops]")
    directions = texts(section, "directions", "[bus] ")
    operators = texts(section, "operators", "[bus] ")
    labels: dict[str, list[str]] = {}
    for label, atco in stops.items():
        labels.setdefault(atco, []).append(label)
    events = holidays.read_events(folder)
    names = {d: holidays.holiday_names(d, events) for d in (day - _DAY, day)}
    rows = _Rows()
    missing_holidays = False
    years = {d.year for d in events}

    def visit(journey: Journey) -> None:
        nonlocal missing_holidays
        if journey.inbound_only or not heading_to(journey.destination, directions):
            return
        calendar = journey.calendar
        trips: dict[date, str] = {}
        for index, call in enumerate(journey.calls[:-1]):
            if call.atco not in labels or index in journey.non_boarding:
                continue
            expired = calendar.end is not None and calendar.end < day
            current = not expired and (calendar.start is None or calendar.start <= day)
            rows.coverage(journey.line, journey.destination, call.atco, current, expired)
            end = journey.calls[-1].minute
            if type(call.minute) is not int or type(end) is not int or not 0 <= call.minute <= end < 2880:
                raise ValueError("Invalid bus journey time")
            service_day = day if call.minute < 1440 else day - _DAY
            if (calendar.bank_holidays_on or calendar.bank_holidays_off) and service_day.year not in years:
                missing_holidays = True
            if not build.runs_on(calendar, service_day, names):
                continue
            if service_day not in trips:
                trips[service_day] = bus_trip(journey, service_day)
            midnight = datetime.combine(service_day, time())
            # Match the live board's pass through the repeated autumn hour.
            leaves = zoned(midnight + timedelta(minutes=call.minute), zone, now)
            arrives = zoned(midnight + timedelta(minutes=end), zone, now)
            for label in labels[call.atco]:
                rows.add(trips[service_day], journey.line, journey.destination, label,
                         leaves, arrives, walk.stop(label))

    schedule = build.load(folder, visit=visit)
    if schedule is None:
        return _empty("missing", "No readable bus timetable yet.")
    local = now.replace(tzinfo=None)
    reason = bodsbus.unusable(schedule, stops, local, operators)
    if reason or schedule.built - local > _DAY:
        return _empty("unavailable", "The bus timetable needs rebuilding.")
    note = "Bank holiday times could not be checked." if missing_holidays else ""
    return rows.result(note)


def _metro(folder: Path, section: dict, now: datetime, day: date, walk: WalkTimes) -> dict:
    if schema.london_metro({"metro": section}):
        return _empty("unavailable", "TfL supplies live predictions only.")
    stops = table(section, "stops", "[metro.stops]")
    directions = texts(section, "directions", "[metro] ")
    with (folder / trams.FILE_NAME).open("rb") as file:
        raw = file.read(MAX_TRAM_BYTES + 1)
    if len(raw) > MAX_TRAM_BYTES:
        return _empty("unavailable", "The saved tram timetable is too large to preview.")
    saved = trams.from_json(raw.decode())
    local = now.replace(tzinfo=None)
    if trams.unusable(saved, stops, local) or saved.format < trams.FORMAT or saved.built - local > _DAY:
        return _empty("unavailable", "The tram timetable needs rebuilding.")
    rows = _Rows()
    for call in saved.calls:
        service = saved.services.get(call.service)
        if service is None or not heading_to(call.destination, directions):
            continue
        current = day in service.added or bool(service.start and service.end and service.start <= day <= service.end)
        expired = service.end is not None and service.end < day and not current
        rows.coverage(call.line, call.destination, call.stop, current, expired)
        service_day = day if call.minute < 1440 else day - _DAY
        if not service.runs_on(service_day):
            continue
        when = datetime.combine(service_day, time(), now.tzinfo) + timedelta(minutes=call.minute)
        # The file gives no trip number or arrival at the terminus. As on the
        # dashboard, collapse duplicate calls at the same stop only.
        trip = row_id("tram", json.dumps([call.stop, iso(when), call.line, call.destination, call.bus]))
        rows.add(trip, call.line, call.destination, call.stop, when, None, walk.tram_stop(call.stop))
    return rows.result()


def timetable(folder: Path, data: dict, now: datetime, day: date) -> dict:
    """The dashboard's configured services on `day`. `now` is in the board's zone."""
    data = switched_on(data)
    shown = modes.shown(data, "dashboard")
    walk = walk_times(data)
    result: dict = {"date": day.isoformat(), "zone": str(now.tzinfo)}
    for name, key, read in (("bus", "buses", _buses), ("metro", "metro", _metro)):
        if name not in shown:
            result[key] = _empty("off")
            continue
        try:
            result[key] = read(folder, data[name], now, day, walk)
        except (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError, OverflowError, RecursionError):
            result[key] = _empty("missing", "The saved timetable could not be read.")
    return result
