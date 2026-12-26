"""Buses days ahead, from the timetable (sources/livebus.py): the next ones
are listed however long the gap before them, up to a week."""

from dataclasses import replace
from datetime import date, datetime, timedelta

from tests.sources.test_livebus import DAY, EAST, HALFWAY, WEST, at, bus, every_day, schedule
from twobells.core.model import Status
from twobells.sources import bodsbus
from twobells.sources.livebus import live_departures
from twobells.timetable.model import Call

FRIDAY = DAY


def ahead(now, rows=3, plan=None, runs_on=every_day, vehicles=()):
    found = live_departures(plan or schedule(EAST), now, list(vehicles), runs_on, rows)
    return [(live.departure.day, live.departure.scheduled) for live in found]


def test_a_bus_more_than_twelve_hours_ahead_is_listed():
    # Just after Friday's 10:10, the next is Saturday's.
    assert ahead(at(10, 30), rows=1) == [(FRIDAY + timedelta(days=1), "10:10")]


def test_days_with_no_service_are_passed_over():
    def not_at_the_weekend(journey, day):
        return day.weekday() < 5

    assert ahead(at(10, 30), rows=2, runs_on=not_at_the_weekend) == [
        (FRIDAY + timedelta(days=3), "10:10"), (FRIDAY + timedelta(days=4), "10:10")]


def test_nothing_is_listed_more_than_a_week_ahead():
    found = ahead(at(10, 30), rows=100)
    assert found[-1] == (FRIDAY + timedelta(days=7), "10:10") and len(found) == 7
    assert ahead(at(10, 9), rows=100)[-1] == (FRIDAY + timedelta(days=6), "10:10")  # a minute over a week


def test_a_short_list_is_the_soonest_of_a_long_one():
    # One leaving after midnight on its service day comes after the next day's first bus.
    calls = tuple(Call(c.atco, c.minute + 16 * 60) for c in EAST.calls)  # 26:10 at Henry Street
    early = replace(EAST, journey_code="1", calls=tuple(Call(c.atco, c.minute - 9 * 60) for c in EAST.calls))
    plan = schedule(EAST, WEST, replace(EAST, journey_code="2", calls=calls), early)
    whole = ahead(at(10, 30), rows=100, plan=plan)
    assert whole == sorted(whole)
    for rows in range(1, len(whole)):
        assert ahead(at(10, 30), rows=rows, plan=plan) == whole[:rows]


def test_a_live_bus_is_only_ever_todays():
    now = at(10, 5)
    found = live_departures(schedule(EAST), now, [bus(*HALFWAY, now)], every_day, 3)
    assert [live.live for live in found] == [True, False, False]
    assert found[1].departure.status is Status.UNKNOWN


def test_every_day_listed_has_its_bank_holiday(tmp_path):
    # Seen from Boxing Day, New Year's Day is six days ahead.
    names = bodsbus._holiday_names(tmp_path, date(2026, 12, 26))
    assert min(names) == date(2026, 12, 25) and max(names) == date(2027, 1, 2)
    assert "NewYearsDay" in names[date(2027, 1, 1)]


def test_the_departure_keeps_its_day_past_midnight():
    night = replace(EAST, calls=tuple(Call(c.atco, c.minute + 14 * 60 + 5) for c in EAST.calls))  # 24:15
    [found] = live_departures(schedule(night), at(23, 0), [], every_day, 1)
    assert found.service_day == FRIDAY and found.leaves == datetime(2026, 10, 10, 0, 15)
    assert found.departure.day == date(2026, 10, 10)
