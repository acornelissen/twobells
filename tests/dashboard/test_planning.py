"""The dashboard planner uses only saved timetables, even on the Pi."""

import json
from dataclasses import replace
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from tests.timetable.test_trams import STOPS as TRAM_STOPS
from tests.timetable.test_trams import read
from twobells.dashboard import planning
from twobells.sources import holidays
from twobells.timetable import build, trams
from twobells.timetable.model import Calendar, Call, Journey, Schedule, StopPosition

NOW = datetime(2026, 10, 19, 16, tzinfo=ZoneInfo("Europe/London"))
DAY = NOW.date()
TOMORROW = DAY + timedelta(days=1)
STOPS = {"A": "1000DGHS0900", "B": "100000008350"}
BUS = {"stops": STOPS, "walk_minutes": {"A": 10, "B": 4}, "operators": ["BNML"]}
METRO = {"stops": TRAM_STOPS, "walk_minutes": {"A": 3}}
JOURNEY = Journey("341", "BNML", "Hyde", "x", (
    Call(STOPS["A"], 490), Call(STOPS["B"], 495), Call("end", 511)), Calendar(frozenset({0})))
SCHEDULE = Schedule(NOW.replace(tzinfo=None), None, STOPS, (JOURNEY,), operators=("BNML",))


def buses(folder, day=DAY, **changes):
    return planning.timetable(folder, {"bus": {**BUS, **changes}}, NOW, day)["buses"]


def test_civil_day_includes_early_services_and_one_trip_at_both_stops(tmp_path):
    build.save(tmp_path, SCHEDULE)
    result = buses(tmp_path)
    assert result["state"] == "ready"
    a, b = result["rows"]
    assert a["trip"] == b["trip"] == planning.bus_trip(JOURNEY, DAY)
    assert planning.bus_trip(JOURNEY, TOMORROW) != a["trip"]
    assert a["scheduled_at"] == "2026-10-19T08:10:00+01:00"
    assert b["scheduled_at"] == "2026-10-19T08:15:00+01:00"
    assert a["arrives_at"] == b["arrives_at"] == "2026-10-19T08:31:00+01:00"
    assert [(r["stop"], r["walk_min"]) for r in (a, b)] == [("A", 10), ("B", 4)]
    assert buses(tmp_path, TOMORROW) == {"state": "ready", "note": "", "rows": []}


def test_after_midnight_calls_use_the_previous_days_calendar_and_trip(tmp_path):
    night = replace(JOURNEY, calls=(Call(STOPS["A"], 1435), Call(STOPS["B"], 1450), Call("end", 1470)))
    build.save(tmp_path, replace(SCHEDULE, journeys=(night,)))
    [first] = buses(tmp_path)["rows"]
    [second] = buses(tmp_path, TOMORROW)["rows"]
    assert first["trip"] == second["trip"]
    assert second["scheduled_at"] == "2026-10-20T00:10:00+01:00"
    assert first["arrives_at"] == second["arrives_at"] == "2026-10-20T00:30:00+01:00"


def test_inbound_set_down_terminal_and_other_directions_do_not_give_rows(tmp_path):
    build.save(tmp_path, replace(SCHEDULE, journeys=(
        replace(JOURNEY, inbound_only=True),
        replace(JOURNEY, destination="Other"),
        replace(JOURNEY, non_boarding=(0,)),
        replace(JOURNEY, calls=(Call("start", 100), Call(STOPS["A"], 130))),
    )))
    [row] = buses(tmp_path, directions=["hyd"])["rows"]
    assert row["stop"] == "B" and row["destination"] == "Hyde"


def test_bank_holidays_are_read_from_disk_without_fetching(tmp_path):
    holiday = date(2026, 5, 4)
    calendar = Calendar(frozenset({0}), bank_holidays_off=frozenset({"MayDay"}))
    build.save(tmp_path, replace(SCHEDULE, journeys=(replace(JOURNEY, calendar=calendar),)))
    assert buses(tmp_path, holiday)["state"] == "partial"
    events = [{"date": holiday.isoformat(), "title": "Early May bank holiday"}]
    (tmp_path / holidays.CACHE_NAME).write_text(json.dumps({"dates": [holiday.isoformat()], "events": events}))
    assert buses(tmp_path, holiday) == {"state": "ready", "note": "", "rows": []}


@pytest.mark.parametrize("changes", [
    {"format": 6}, {"stops": {"C": STOPS["A"]}}, {"operators": ("OLD",)},
    {"built": NOW.replace(tzinfo=None) - timedelta(days=29)},
])
def test_invalid_timetable_discards_even_rows_seen_before_the_header(tmp_path, changes):
    build.save(tmp_path, replace(SCHEDULE, **changes))
    result = buses(tmp_path)
    assert result["state"] == "unavailable" and result["note"] and not result["rows"]


def test_valid_until_is_the_first_expiry_and_does_not_hide_other_services(tmp_path):
    ended = replace(JOURNEY, calendar=replace(JOURNEY.calendar, end=DAY))
    later = replace(JOURNEY, line="99", calendar=Calendar(frozenset({1}), end=TOMORROW))
    build.save(tmp_path, replace(SCHEDULE, valid_until=DAY, journeys=(ended, later)))
    assert [r["line"] for r in buses(tmp_path, TOMORROW)["rows"]] == ["99", "99"]
    assert buses(tmp_path, TOMORROW + timedelta(days=1))["state"] == "outside"


def test_unsorted_file_keeps_earliest_rows_and_says_when_truncated(tmp_path, monkeypatch):
    monkeypatch.setattr(planning, "MAX_ROWS", 2)
    journeys = tuple(replace(JOURNEY, calls=(Call(STOPS["A"], i), Call("end", 15))) for i in range(9, 0, -1))
    build.save(tmp_path, replace(SCHEDULE, journeys=journeys))
    result = buses(tmp_path)
    assert result["state"] == "partial" and result["note"]
    assert [r["scheduled_at"][11:16] for r in result["rows"]] == ["00:01", "00:02"]


def test_metro_calendar_directions_and_duplicates(tmp_path):
    saved = read()
    trams.save(tmp_path, replace(saved, calls=saved.calls * 2))
    result = planning.timetable(tmp_path, {"metro": {**METRO, "directions": ["bury"]}}, NOW, TOMORROW)
    assert result["date"] == "2026-10-20" and result["buses"]["state"] == "off"
    assert result["metro"]["state"] == "ready"
    rows = result["metro"]["rows"]
    assert [r["scheduled_at"][11:16] for r in rows] == ["00:10", "09:00"]
    assert all(r["walk_min"] == 3 and r["arrives_at"] is None for r in rows)
    assert planning.timetable(tmp_path, {"metro": METRO}, NOW, date(2027, 1, 1))["metro"]["state"] == "outside"


def test_dashboard_modes_and_live_only_sources(tmp_path):
    data = {"bus": BUS, "metro": METRO, "dashboard": {"modes": ["metro"]}}
    assert planning.timetable(tmp_path, data, NOW, DAY)["buses"]["state"] == "off"
    assert buses(tmp_path, enabled=False)["state"] == "off"
    assert buses(tmp_path, source="transportapi")["state"] == "unavailable"
    tfl = {"metro": {"stops": {"X": "940GZZLUBNK"}}}
    assert planning.timetable(tmp_path, tfl, NOW, DAY)["metro"]["state"] == "unavailable"


def test_missing_or_corrupt_files_are_independent(tmp_path):
    trams.save(tmp_path, read())
    assert buses(tmp_path)["state"] == "missing"
    (tmp_path / build.FILE_NAME).write_text(SCHEDULE.to_json() + "broken")
    result = planning.timetable(tmp_path, {"bus": BUS, "metro": METRO}, NOW, DAY)
    assert result["buses"]["state"] == "missing" and not result["buses"]["rows"]
    assert result["metro"]["state"] == "ready"


def test_visit_skips_roads_positions_and_retaining_journeys(tmp_path):
    build.save(tmp_path, replace(SCHEDULE, positions={"a": StopPosition("A", 53, -1)},
                                 shapes={"a>b": ((53, -1),)}))
    visited = []
    header = build.load(tmp_path, visit=visited.append)
    assert visited == [JOURNEY]
    assert header is not None and header.stops == STOPS and header.operators == ("BNML",)
    assert not header.positions and not header.shapes and not header.journeys
