import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta
from urllib.error import HTTPError
from zoneinfo import ZoneInfo

import pytest

from tests.paths import FIXTURES
from tests.sources.test_livebus import HALFWAY, HENRY_A, at, bus, schedule
from twobells.core.errors import KEY_REFUSED, SERVICE_TROUBLE, SOMETHING_WRONG, UNREACHABLE
from twobells.core.polling import parse_window
from twobells.core.walk import WalkTimes
from twobells.dashboard.collector import Collector, Poller
from twobells.dashboard.config import DashboardOptions, DashboardSettings
from twobells.dashboard.history import History, Stats
from twobells.dashboard.snapshot import Hub
from twobells.sources.bodsbus import BusBoard
from twobells.sources.darwin import (
    DetailsError,
    DetailsUnavailable,
    ServiceGone,
    parse_board_rich,
    parse_service_details,
)
from twobells.sources.lastbus import day_groups, last_buses
from twobells.sources.livebus import live_board
from twobells.sources.weather import parse_conditions
from twobells.timetable.routesetup import DocumentLimits

LONDON = ZoneInfo("Europe/London")


class Clock:
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now


class Monotonic:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def glossop_board():
    return json.loads((FIXTURES / "ldbws_glossop_details.json").read_text())


class Trains:
    def __init__(self):
        self.error = None
        self.calls = 0
        self.payload = glossop_board()

    def fetch_board(self):
        self.calls += 1
        if self.error:
            raise self.error
        return parse_board_rich(self.payload)


# The board's trains, in order: 22:08, 22:25, 22:38, 22:55, 23:10.
IDS = ["9000001GLSP____", "9000002GLSP____", "9000003GLSP____", "9000004GLSP____", "9000005GLSP____"]


class Details:
    """Service details for any train, from the synthetic answer for the 22:55."""

    def __init__(self):
        self.asked = []
        self.errors = {}  # service ID -> exception, or "*" for every train

    def details(self, service_id):
        self.asked.append(service_id)
        error = self.errors.get(service_id) or self.errors.get("*")
        if error:
            raise error
        return parse_service_details(json.loads((FIXTURES / "ldbws_service_details_from_hadfield.json").read_text()))


class Buses:
    def __init__(self, clock, reason=None):
        self.clock = clock
        self.reason = reason
        self.error = None
        self.vehicles_ok = True
        self.refreshes = []
        self.limits = []
        self.on_refresh = None
        self.let_go_calls = 0
        self.last_error = None

    def unusable(self):
        return self.reason

    def fetch_live(self, rows=None):
        if self.error:
            raise self.error
        vehicles = [bus(*HALFWAY, at(10, 14))] if self.vehicles_ok else []
        note = None if self.vehicles_ok else "Timetabled times only; live positions failed: down"
        public = None if self.vehicles_ok else f"Timetabled times only; live positions failed: {UNREACHABLE}"
        found, placed = live_board(schedule(), self.clock(), vehicles, lambda journey, day: True, 10)
        return BusBoard(found, schedule(), self.vehicles_ok, note, placed, vehicles, public)

    def last_buses(self, now=None):
        if self.last_error:
            raise self.last_error
        local = (now or self.clock()).replace(tzinfo=None)
        days = (local.date() - timedelta(days=1), local.date())
        return last_buses({day: day_groups(schedule(), day) for day in days}, local)

    def let_go(self):
        self.let_go_calls += 1

    def refresh_timetable(self, force=False, limits=None):
        self.refreshes.append(force)
        self.limits.append(limits)
        if self.on_refresh:
            self.on_refresh()


class Weather:
    def __init__(self):
        self.error = None

    def fetch_conditions(self):
        if self.error:
            raise self.error
        return parse_conditions(json.loads((FIXTURES / "openmeteo_conditions.json").read_text()))


class FakeHistory:
    def __init__(self):
        self.observed = []
        self.swept = []
        self.purged = []

    def observe(self, mode, rows, polled_at):
        self.observed.append((mode, rows, polled_at))

    def stats(self, mode, route, scheduled, day_type, *, n=10, late_minutes, holidays=frozenset()):
        self.late_minutes = late_minutes
        return Stats(days=10, late=4, cancelled=0, unknown=0, on_time=6, avg_late=6.2, worst=9)

    no_shows_error = None

    def no_shows(self, mode, route, scheduled, day_type, n=10, *, holidays=frozenset()):
        if self.no_shows_error:
            raise self.no_shows_error
        return (3, 10) if (mode, route) == ("bus", "atco:1000DGHS0900|237|Ashton") else (0, 10)

    usual = None  # every train's usual platform

    def usual_platform(self, mode, route, scheduled, n=10):
        return self.usual

    def sweep(self, now):
        self.swept.append(now)

    def purge(self, now, days=90):
        self.purged.append((now, days))

    # The Delay Repay watch's; its own tests are in test_repay.py.

    def watch(self, rows, polled_at):
        pass

    def settle(self, now):
        pass

    def following(self, now):
        return []


class Setup:
    """A collector over fake sources, with its clock, hub and history."""

    def __init__(self, tmp_path, now=None, train=True, buses=True, weather=True, reason=None, options=None,
                 details=False, division="england-and-wales"):
        self.clock = Clock(now or at(10, 14))
        self.monotonic = Monotonic()
        self.trains = Trains() if train else None
        self.buses = Buses(self.clock, reason) if buses else None
        self.upkeep_buses = self.buses  # the same fake stands for both instances
        self.weather = Weather() if weather else None
        self.details = Details() if details else None
        self.settings = DashboardSettings(
            title="Glossop", timezone="Europe/London", state_dir=tmp_path, walk=WalkTimes(train=10, bus={"A": 8}),
            options=options or DashboardOptions(), train=self.trains, train_crs="GLO", train_filter="MAN",
            bus=self.buses, bus_upkeep=self.upkeep_buses, bus_stops={"A": HENRY_A}, weather=self.weather,
            train_details=self.details, bank_holiday_division=division,
        )
        self.hub = Hub("Glossop", self.settings.walk, clock=self.clock, monotonic=self.monotonic)
        self.history = FakeHistory()
        self.holiday_calls = []
        self.collector = Collector(self.settings, self.hub, self.history, clock=self.clock,
                                   fetch_holidays=self._holidays, random=lambda: 0.5, monotonic=self.monotonic)

    def _holidays(self, folder, now, division):
        self.holiday_calls.append((folder, now, division))
        return frozenset()

    def snapshot(self):
        return json.loads(self.hub.current()[1])


# Pollers


def test_a_poller_waits_its_interval_with_jitter():
    poller = Poller("x", lambda: None, 60, random=lambda: 0.5)
    assert poller.step() == 60
    assert Poller("x", lambda: None, 60, random=lambda: 0.0).step() == pytest.approx(54)
    assert Poller("x", lambda: None, 60, random=lambda: 1.0).step() == pytest.approx(66)


def test_a_failing_job_backs_off_up_to_five_minutes_then_recovers():
    outcomes = iter([RuntimeError("a"), RuntimeError("b"), RuntimeError("c"), RuntimeError("d"), None])

    def job():
        error = next(outcomes)
        if error:
            raise error

    poller = Poller("x", job, 30, random=lambda: 0.5)
    assert [poller.step() for _ in range(4)] == [60, 120, 240, 300]
    assert poller.failures == 4
    assert poller.step() == 30 and poller.failures == 0


def test_a_failing_job_never_runs_more_often_than_its_interval():
    def job():
        raise RuntimeError("down")

    weather = Poller("weather", job, 1800, random=lambda: 0.5)
    assert [weather.step() for _ in range(3)] == [1800, 1800, 1800]
    assert Poller("upkeep", job, 3600, random=lambda: 0.5).step() == 3600
    assert Poller("x", job, 200, random=lambda: 0.5).step() == 300  # backs off up to five minutes


def test_a_job_failing_for_days_on_end_still_backs_off_and_its_poller_lives():
    def job():
        raise RuntimeError("down")

    for interval in (30, 30.0):  # 2**1030 is beyond a float, so a float interval once overflowed here
        poller = Poller("x", job, interval, random=lambda: 0.5)
        poller.failures = 1029
        assert poller.step() == 300
        assert poller.failures == 1030
    assert Poller("weather", job, 1800.0, random=lambda: 0.5).step() == 1800


def test_a_quiet_poller_does_not_run_its_job():
    calls = []
    poller = Poller("x", lambda: calls.append(1), 60, quiet=lambda: True, random=lambda: 0.5)
    assert poller.step() == 5.0
    assert calls == []


def test_stop_ends_the_thread_at_once():
    poller = Poller("x", lambda: None, 3600)
    poller.start()
    assert poller.alive
    started = time.monotonic()
    poller.stop()
    assert poller.join(2)
    assert time.monotonic() - started < 1


# Trains


def test_trains_are_published_and_observed(tmp_path):
    setup = Setup(tmp_path, now=datetime(2026, 10, 9, 22, 3, tzinfo=LONDON))
    setup.collector.poll_trains()
    trains = setup.snapshot()["trains"]
    assert trains["station"] == "Glossop" and trains["filter"] == "MAN"
    assert len(trains["rows"]) == 5
    assert trains["status"] == {"last_success": "2026-10-09T22:03:00+01:00", "stale": False, "error": None,
                                "note": None}
    mode, rows, polled_at = setup.history.observed[0]
    assert mode == "train" and polled_at == datetime(2026, 10, 9, 22, 3, tzinfo=LONDON)
    assert rows[0].route == "GLO>MAN|Hadfield"
    assert trains["rows"][0]["history"]["phrase"] == "Late 4 of the last 10 weekdays (avg 6 min)"
    assert setup.history.late_minutes == 3


def test_an_error_keeps_the_last_trains_and_marks_them_stale(tmp_path):
    setup = Setup(tmp_path, now=datetime(2026, 10, 9, 22, 3, tzinfo=LONDON))
    setup.collector.poll_trains()
    good = setup.snapshot()["trains"]["rows"]
    setup.clock.now += timedelta(minutes=1)
    setup.trains.error = HTTPError("https://api.example/board?x-apikey=SECRET123", 500, "Server Error", {}, None)
    with pytest.raises(HTTPError):
        setup.collector.poll_trains()
    trains = setup.snapshot()["trains"]
    assert trains["rows"] == good
    assert trains["status"]["stale"] is True
    assert trains["status"]["last_success"] == "2026-10-09T22:03:00+01:00"
    assert "SECRET123" not in setup.hub.current()[1].decode()
    # In plain words by the kind of failure: no address, no status line, no text of the error's own.
    assert trains["status"]["error"] == SERVICE_TROUBLE
    assert "api.example" not in setup.hub.current()[1].decode()
    assert len(setup.history.observed) == 1  # a failed poll decides nothing

    setup.trains.error = None
    setup.collector.poll_trains()
    assert setup.snapshot()["trains"]["status"]["stale"] is False


def platforms(setup):
    return [(row["platform"], row["platform_changed"]) for row in setup.snapshot()["trains"]["rows"]]


def test_a_platform_unlike_the_last_polls_is_marked_changed(tmp_path):
    setup = Setup(tmp_path, now=datetime(2026, 10, 9, 22, 3, tzinfo=LONDON))
    setup.collector.poll_trains()
    assert platforms(setup)[:2] == [("2", False), ("2", False)]
    setup.trains.payload["trainServices"][1]["platform"] = "1"
    setup.clock.now += timedelta(minutes=1)
    setup.collector.poll_trains()
    assert platforms(setup)[:2] == [("2", False), ("1", True)]
    # It stays marked, and the history is told the platform it leaves from.
    setup.clock.now += timedelta(minutes=1)
    setup.collector.poll_trains()
    assert platforms(setup)[:2] == [("2", False), ("1", True)]
    assert setup.history.observed[-1][1][1].platform == "1"


def test_a_platform_unlike_the_usual_one_is_marked_changed(tmp_path):
    setup = Setup(tmp_path, now=datetime(2026, 10, 9, 22, 3, tzinfo=LONDON))
    setup.history.usual = "1"
    setup.collector.poll_trains()
    rows = setup.snapshot()["trains"]["rows"]
    assert {(row["platform"], row["usual_platform"], row["platform_changed"]) for row in rows} == {("2", "1", True)}


def test_an_unreadable_history_gives_no_usual_platform(tmp_path):
    setup = Setup(tmp_path, now=datetime(2026, 10, 9, 22, 3, tzinfo=LONDON))

    def broken(*args, **kwargs):
        raise sqlite3.OperationalError("disk I/O error")

    setup.history.usual_platform = broken
    setup.collector.poll_trains()
    rows = setup.snapshot()["trains"]["rows"]
    assert len(rows) == 5 and {row["usual_platform"] for row in rows} == {None}


def test_an_error_before_any_data_is_stale_with_no_rows(tmp_path):
    setup = Setup(tmp_path)
    setup.trains.error = RuntimeError("down")
    with pytest.raises(RuntimeError):
        setup.collector.poll_trains()
    trains = setup.snapshot()["trains"]
    assert trains["rows"] == [] and trains["status"]["stale"] and trains["status"]["error"] == SOMETHING_WRONG


# Train positions

TONIGHT = datetime(2026, 10, 9, 22, 3, tzinfo=LONDON)


def positions(setup):
    return [row["position"] for row in setup.snapshot()["trains"]["rows"]]


def test_without_a_details_client_trains_have_no_position(tmp_path):
    setup = Setup(tmp_path, now=TONIGHT)
    setup.collector.poll_trains()
    rows = setup.snapshot()["trains"]["rows"]
    assert rows and all(r["position"] is None and r["previous_points"] == [] for r in rows)
    assert setup.snapshot()["trains"]["positions"] is None  # nothing asked, so nothing to say


def test_the_trains_say_how_asking_where_they_are_is_going(tmp_path):
    setup = Setup(tmp_path, now=TONIGHT, details=True)
    assert setup.snapshot()["trains"]["positions"]["last_success"] is None
    setup.collector.poll_trains()
    said = setup.snapshot()["trains"]["positions"]
    assert said["last_success"] is not None and said["error"] is None and said["note"] is None


def test_the_first_three_trains_are_placed(tmp_path):
    setup = Setup(tmp_path, now=TONIGHT, details=True)
    setup.collector.poll_trains()
    assert setup.details.asked == IDS[:3]
    found = positions(setup)
    assert [p is not None for p in found] == [True, True, True, False, False]
    assert found[0]["where"] == "At Glossop now"
    rows = setup.snapshot()["trains"]["rows"]
    assert rows[0]["previous_points"][0]["name"] == "Hadfield" and rows[3]["previous_points"] == []


def test_cancelled_trains_are_not_counted_in_the_three(tmp_path):
    setup = Setup(tmp_path, now=TONIGHT, details=True)
    setup.trains.payload["trainServices"][1].update(etd="Cancelled", isCancelled=True)
    setup.collector.poll_trains()
    assert setup.details.asked == [IDS[0], IDS[2], IDS[3]]
    assert [p is not None for p in positions(setup)] == [True, False, True, True, False]


def test_details_are_kept_for_a_minute(tmp_path):
    setup = Setup(tmp_path, now=TONIGHT, details=True)
    setup.collector.poll_trains()
    setup.monotonic.now += 59
    setup.collector.poll_trains()
    assert setup.details.asked == IDS[:3]
    setup.monotonic.now += 2
    setup.collector.poll_trains()
    assert setup.details.asked == IDS[:3] * 2


def test_details_are_forgotten_when_a_train_leaves_the_board(tmp_path):
    setup = Setup(tmp_path, now=TONIGHT, details=True)
    setup.collector.poll_trains()
    first = setup.trains.payload["trainServices"].pop(0)
    setup.collector.poll_trains()
    assert setup.details.asked == [*IDS[:3], IDS[3]]  # the new third train
    # Back again within the minute (a board that flickered): asked for afresh.
    setup.trains.payload["trainServices"].insert(0, first)
    setup.collector.poll_trains()
    assert setup.details.asked == [*IDS[:3], IDS[3], IDS[0]]


def test_a_train_that_becomes_cancelled_loses_its_position(tmp_path):
    setup = Setup(tmp_path, now=TONIGHT, details=True)
    setup.collector.poll_trains()
    setup.trains.payload["trainServices"][0].update(etd="Cancelled", isCancelled=True)
    setup.collector.poll_trains()
    assert positions(setup)[0] is None
    assert setup.snapshot()["trains"]["rows"][0]["previous_points"] == []


def test_a_refused_key_turns_details_off_for_six_hours(tmp_path, caplog):
    setup = Setup(tmp_path, now=TONIGHT, details=True)
    setup.collector.poll_trains()
    assert positions(setup)[0] is not None
    setup.monotonic.now += 61
    setup.details.errors["*"] = DetailsUnavailable("Service details refused the key (HTTP 403)")
    setup.details.asked.clear()
    with caplog.at_level("WARNING", logger="twobells.dashboard.collector"):
        setup.collector.poll_trains()  # the board itself still works
        setup.monotonic.now += 3600
        setup.collector.poll_trains()
    assert setup.details.asked == [IDS[0]]  # one try, then no more
    assert all(p is None for p in positions(setup))
    assert setup.snapshot()["trains"]["status"]["error"] is None
    warnings = [r.getMessage() for r in caplog.records if "positions" in r.getMessage()]
    assert warnings == ["dashboard train positions off for 6 hours: Service details refused the key (HTTP 403)"]

    said = setup.snapshot()["trains"]["positions"]
    assert said["error"] == KEY_REFUSED and said["stale"] is True
    assert said["note"] == "Not asked again for 6 hours" and said["last_success"] is not None

    setup.monotonic.now += 5 * 3600 + 1  # six hours on
    setup.details.errors.clear()
    setup.collector.poll_trains()
    assert setup.details.asked == [IDS[0], *IDS[:3]]
    assert positions(setup)[0] is not None


def test_other_failures_skip_that_train_this_round(tmp_path, caplog):
    setup = Setup(tmp_path, now=TONIGHT, details=True)
    setup.details.errors[IDS[1]] = DetailsError("HTTP Error 500: Internal Server Error")
    with caplog.at_level("WARNING", logger="twobells.dashboard.collector"):
        setup.collector.poll_trains()
    assert setup.details.asked == IDS[:3]
    assert [p is not None for p in positions(setup)[:3]] == [True, False, True]
    assert any("skipped: HTTP Error 500" in r.getMessage() for r in caplog.records)
    # Asked again on the next poll, not switched off.
    setup.details.errors.clear()
    setup.collector.poll_trains()
    assert setup.details.asked == [*IDS[:3], IDS[1]]
    assert positions(setup)[1] is not None


def test_a_failure_keeps_what_was_known_and_never_logs_a_key(tmp_path, caplog):
    setup = Setup(tmp_path, now=TONIGHT, details=True)
    setup.collector.poll_trains()
    setup.monotonic.now += 61
    setup.details.errors["*"] = RuntimeError("timed out: x-apikey=SECRET123")
    with caplog.at_level("WARNING", logger="twobells.dashboard.collector"):
        setup.collector.poll_trains()
    assert positions(setup)[0] is not None
    assert "SECRET123" not in caplog.text and "SECRET123" not in setup.hub.current()[1].decode()


def test_a_train_darwin_no_longer_knows_loses_its_details(tmp_path):
    setup = Setup(tmp_path, now=TONIGHT, details=True)
    setup.collector.poll_trains()
    setup.monotonic.now += 61
    setup.details.errors[IDS[0]] = ServiceGone("Darwin no longer knows this train")
    setup.collector.poll_trains()
    assert positions(setup)[0] is None and positions(setup)[1] is not None


def test_no_details_are_asked_for_when_the_board_fails(tmp_path):
    setup = Setup(tmp_path, now=TONIGHT, details=True)
    setup.trains.error = RuntimeError("down")
    with pytest.raises(RuntimeError):
        setup.collector.poll_trains()
    assert setup.details.asked == []


# The Delay Repay watch


def watching(tmp_path, now=TONIGHT, train_filter="MAN", options=None, details=True):
    """A collector with a real history, `train_filter`, and a Service Details key if `details`."""
    setup = Setup(tmp_path, now=now, options=options, details=details)
    setup.settings.train_filter = train_filter
    history = History(tmp_path / "history")
    collector = Collector(setup.settings, setup.hub, history, clock=setup.clock, fetch_holidays=setup._holidays,
                          random=lambda: 0.5, monotonic=setup.monotonic)
    return setup, history, collector


def leave_first_train(setup):
    """The 22:25 leaves: it is gone from the board."""
    setup.trains.payload["trainServices"] = [s for s in setup.trains.payload["trainServices"]
                                             if s["serviceID"] != IDS[1]]


def asked_after_it_left(setup):
    """How many times the 22:25's details were asked for once it had left: by the watch alone,
    as the trains' positions ask only about trains on the board."""
    return setup.details.asked.count(IDS[1]) - 1  # the positions asked once while it was on the board


def test_each_train_poll_watches_the_trains_to_the_filter_station(tmp_path):
    setup, history, collector = watching(tmp_path)
    collector.poll_trains()
    assert [t.scheduled for t in history.following(datetime(2026, 10, 9, 23, 30, tzinfo=LONDON))] == ["22:25", "22:55"]
    assert asked_after_it_left(setup) == 0
    leave_first_train(setup)
    setup.clock.now = datetime(2026, 10, 9, 22, 50, tzinfo=LONDON)
    collector.poll_trains()
    assert asked_after_it_left(setup) == 1  # the 22:25, due at 22:57
    history.close()


def test_the_watch_asks_nothing_in_a_quiet_window(tmp_path):
    late = DashboardOptions(quiet_windows=(parse_window("Mon-Sun 22:30-23:59"),))
    setup, history, collector = watching(tmp_path, options=late)
    collector.poll_trains()
    leave_first_train(setup)
    setup.clock.now = datetime(2026, 10, 9, 22, 50, tzinfo=LONDON)
    asked = len(setup.details.asked)
    # It runs only in the trains' poller, which a quiet window holds; it has none of its own.
    pollers = collector.pollers()
    assert set(pollers) == {"trains", "buses", "weather", "upkeep", "heartbeat"}
    assert pollers["trains"].step() == 5.0
    pollers["upkeep"].step()  # which settles arrivals, asking nothing
    assert len(setup.details.asked) == asked
    history.close()


@pytest.mark.parametrize("train_filter, details", [(None, True), ("MAN", False)])
def test_without_a_filter_station_or_a_details_key_there_is_no_watch(tmp_path, train_filter, details):
    setup, history, collector = watching(tmp_path, train_filter=train_filter, details=details)
    collector.poll_trains()
    leave_first_train(setup)
    setup.clock.now = datetime(2026, 10, 9, 22, 50, tzinfo=LONDON)
    collector.poll_trains()
    assert history.following(datetime(2026, 10, 10, 9, 0, tzinfo=LONDON)) == []  # nothing recorded either
    if details:
        assert asked_after_it_left(setup) == 0
    history.close()


def test_a_broken_watch_never_holds_up_the_trains(tmp_path, caplog):
    setup, history, collector = watching(tmp_path)
    history.close()  # every write now fails
    with caplog.at_level("WARNING", logger="twobells.dashboard.collector"):
        collector.poll_trains()
    assert setup.snapshot()["trains"]["rows"]
    assert "arrivals not saved" in caplog.text


# Buses


def test_buses_are_published_and_observed(tmp_path):
    setup = Setup(tmp_path)
    setup.collector.poll_buses()
    buses = setup.snapshot()["buses"]
    assert buses["timetable"]["state"] == "ready"
    assert buses["stops"] == {"A": {"name": "Henry Street", "letter": None, "towards": "Howard Arms", "walk_min": 8}}
    row = next(r for r in buses["rows"] if r["line"] == "341")
    assert row["live"] and row["expected"] == "10:19" and row["leave_at"] == "2026-10-09T10:11:00+01:00"
    assert row["walk_min"] == 8
    mode, rows, _ = setup.history.observed[0]
    assert mode == "bus" and {o.route for o in rows} >= {"atco:1000DGHS0900|341|Hadfield"}
    assert setup.history.late_minutes == 2
    lookup = setup.hub.lookup(row["id"])
    assert lookup["bus"]["vehicle"]["lat"] == HALFWAY[0]


def test_the_buses_say_when_the_last_bus_of_each_line_goes(tmp_path):
    setup = Setup(tmp_path)
    assert setup.snapshot()["buses"]["last_buses"] == []  # not polled yet
    setup.collector.poll_buses()
    assert setup.snapshot()["buses"]["last_buses"] == [
        # Gone at 10:14: no more today, so it shows under the buses.
        {"line": "341", "destination": "Hadfield", "stop": "A", "scheduled": "10:10",
         "scheduled_at": "2026-10-09T10:10:00+01:00", "remaining": 0, "show": True},
        {"line": "237", "destination": "Ashton", "stop": "B", "scheduled": "10:18",
         "scheduled_at": "2026-10-09T10:18:00+01:00", "remaining": 2, "show": True},
    ]


def test_the_last_buses_failing_costs_only_them(tmp_path, caplog):
    setup = Setup(tmp_path)
    setup.buses.last_error = OSError("disk I/O error")
    setup.collector.poll_buses()
    buses = setup.snapshot()["buses"]
    assert buses["rows"] and buses["last_buses"] == []
    assert "last buses not worked out" in caplog.text


def test_no_last_buses_without_a_usable_timetable(tmp_path):
    setup = Setup(tmp_path)
    setup.collector.poll_buses()
    setup.buses.reason = "the bus timetable is for other stops"
    setup.collector.poll_buses()
    assert setup.snapshot()["buses"]["last_buses"] == []


def test_bus_rows_say_how_often_they_had_no_tracker(tmp_path):
    setup = Setup(tmp_path)
    setup.collector.poll_buses()
    rows = setup.snapshot()["buses"]["rows"]
    assert by_line(rows, "237")["history"]["no_show_phrase"] == "No tracker on 3 of the last 10 weekdays"
    assert by_line(rows, "341")["history"]["no_show_phrase"] is None  # always tracked: nothing to say
    assert all("ghost" in r and "arrives" in r and "inbound" in r for r in rows)


def test_an_unreadable_history_costs_only_the_no_show_phrase(tmp_path, caplog):
    setup = Setup(tmp_path)
    setup.history.no_shows_error = OSError("disk I/O error")
    setup.collector.poll_buses()
    rows = setup.snapshot()["buses"]["rows"]
    assert rows and all(r["history"]["no_show_phrase"] is None for r in rows)
    assert "history unreadable" in caplog.text


def by_line(rows, line):
    return next(r for r in rows if r["line"] == line)


def test_buses_without_live_positions_show_but_are_not_observed(tmp_path):
    setup = Setup(tmp_path)
    setup.buses.vehicles_ok = False
    setup.collector.poll_buses()
    buses = setup.snapshot()["buses"]
    assert buses["status"]["note"].startswith("Timetabled times only")
    assert buses["status"]["stale"] is False and buses["rows"]
    assert setup.history.observed == []


def test_the_buses_say_how_asking_where_they_are_is_going(tmp_path):
    setup = Setup(tmp_path)
    assert setup.snapshot()["buses"]["positions"]["last_success"] is None
    setup.collector.poll_buses()
    first = setup.snapshot()["buses"]["positions"]
    assert first["last_success"] is not None and first["error"] is None and first["stale"] is False
    setup.buses.vehicles_ok = False
    setup.clock.now += timedelta(minutes=1)
    setup.collector.poll_buses()
    failing = setup.snapshot()["buses"]["positions"]
    assert failing["last_success"] == first["last_success"] and failing["stale"] is True
    assert failing["error"] == f"Timetabled times only; live positions failed: {UNREACHABLE}"
    assert "down" not in setup.hub.current()[1].decode()  # the raw words stay with the source and the log
    setup.buses.vehicles_ok = True
    setup.collector.poll_buses()
    assert setup.snapshot()["buses"]["positions"]["error"] is None


def test_an_error_keeps_the_last_buses(tmp_path):
    setup = Setup(tmp_path)
    setup.collector.poll_buses()
    setup.buses.error = TimeoutError("timed out")
    with pytest.raises(OSError):
        setup.collector.poll_buses()
    buses = setup.snapshot()["buses"]
    assert buses["rows"] and buses["status"]["stale"] and buses["status"]["error"] == UNREACHABLE
    assert buses["timetable"]["state"] == "ready"


def test_the_timetable_is_building_until_upkeep_has_tried(tmp_path):
    setup = Setup(tmp_path, reason="there is no bus timetable yet")
    assert setup.snapshot()["buses"]["timetable"]["state"] == "building"
    setup.collector.poll_buses()
    buses = setup.snapshot()["buses"]
    assert buses["timetable"]["state"] == "building" and buses["rows"] == []
    assert buses["status"]["note"].startswith("Building the bus timetable")
    assert buses["status"]["error"] is None


def test_the_timetable_is_building_during_the_first_build(tmp_path):
    setup = Setup(tmp_path, reason="there is no bus timetable yet")
    seen = []

    def meanwhile():
        setup.collector.poll_buses()
        seen.append(setup.snapshot()["buses"]["timetable"]["state"])

    setup.upkeep_buses.on_refresh = meanwhile
    setup.collector.upkeep()
    assert seen == ["building"]


def test_with_the_timetable_set_aside_the_bus_poller_holds_none_of_it_and_reads_it_again_after(tmp_path):
    # As the Pi's fetch service sets it aside while a setup search builds a
    # timetable in the same process, so the two are never held at once
    # (tests/test_deploy.py counts on it).
    setup = Setup(tmp_path)
    setup.collector.poll_buses()
    assert setup.snapshot()["buses"]["rows"]
    setup.collector.set_timetable_aside(True)
    assert setup.buses.let_go_calls == 1
    buses = setup.snapshot()["buses"]
    assert buses["rows"] == [] and buses["timetable"]["state"] == "building"
    assert buses["status"]["note"].startswith("Building the bus timetable")
    fetch_live, unusable = setup.buses.fetch_live, setup.buses.unusable
    setup.buses.fetch_live = lambda rows=None: pytest.fail("read while set aside")
    setup.buses.unusable = lambda: pytest.fail("read while set aside")
    setup.collector.poll_buses()
    assert setup.snapshot()["buses"]["timetable"]["state"] == "building"
    setup.buses.fetch_live, setup.buses.unusable = fetch_live, unusable
    setup.collector.set_timetable_aside(False)
    setup.collector.poll_buses()
    buses = setup.snapshot()["buses"]
    assert buses["rows"] and buses["timetable"]["state"] == "ready"


def test_setting_the_timetable_aside_waits_for_a_bus_poll_under_way_and_lets_go_of_what_it_found(
    tmp_path, monkeypatch,
):
    setup = Setup(tmp_path)
    started, release = threading.Event(), threading.Event()
    fetch_live = setup.buses.fetch_live

    def slow(rows=None):
        started.set()
        release.wait(5)
        return fetch_live(rows)

    setup.buses.fetch_live = slow
    poll = threading.Thread(target=setup.collector.poll_buses)
    poll.start()
    assert started.wait(5)
    bus_lock = setup.collector._bus_lock
    waiting = threading.Event()

    @contextmanager
    def observed_lock():
        assert bus_lock.locked()
        waiting.set()
        with bus_lock:
            yield

    monkeypatch.setattr(setup.collector, "_bus_lock", observed_lock())
    aside = threading.Thread(target=setup.collector.set_timetable_aside, args=(True,))
    aside.start()
    try:
        assert waiting.wait(5)
        assert aside.is_alive()  # waiting for the poll
    finally:
        release.set()
    poll.join(5)
    aside.join(5)
    assert not poll.is_alive() and not aside.is_alive()
    assert setup.snapshot()["buses"]["rows"] == [] and setup.buses.let_go_calls == 1


def test_the_timetable_is_missing_after_a_failed_build(tmp_path):
    setup = Setup(tmp_path, reason="there is no bus timetable yet")
    setup.collector.upkeep()  # the fake builds nothing
    setup.collector.poll_buses()
    buses = setup.snapshot()["buses"]
    assert buses["timetable"] == {"state": "missing", "built": None, "valid_until": None, "journeys": None}
    assert buses["status"]["note"] == "There is no bus timetable yet"


def test_buses_show_once_the_timetable_is_built(tmp_path):
    setup = Setup(tmp_path, reason="there is no bus timetable yet")
    setup.upkeep_buses.on_refresh = lambda: setattr(setup.buses, "reason", None)
    setup.collector.upkeep()
    setup.collector.poll_buses()
    assert setup.snapshot()["buses"]["timetable"]["state"] == "ready"


# Weather


def test_weather_is_published_and_kept_on_error(tmp_path):
    setup = Setup(tmp_path, now=datetime(2026, 10, 9, 8, 20, tzinfo=LONDON))
    setup.collector.poll_weather()
    weather = setup.snapshot()["weather"]
    assert weather["now"]["text"] == "Light rain" and weather["hours"]
    setup.weather.error = ValueError("Forecast is not JSON")
    with pytest.raises(ValueError):
        setup.collector.poll_weather()
    stale = setup.snapshot()["weather"]
    assert stale["now"] == weather["now"] and stale["status"]["stale"]


def test_without_bods_buses_the_buses_say_why_and_nothing_polls_them(tmp_path):
    # The board's buses come from TransportAPI, which the dashboard never uses.
    from dataclasses import replace

    from twobells.dashboard.collector import Collector
    from twobells.dashboard.config import BUS_NOTE

    setup = Setup(tmp_path, buses=False)
    settings = replace(setup.settings, bus_note=BUS_NOTE)
    collector = Collector(settings, setup.hub, setup.history, clock=setup.clock, fetch_holidays=setup._holidays,
                          random=lambda: 0.5, monotonic=setup.monotonic)
    buses = setup.snapshot()["buses"]
    assert buses["rows"] == [] and buses["stops"] == {}
    assert buses["status"]["note"] == BUS_NOTE and buses["status"]["error"] is None
    assert buses["timetable"]["state"] == "missing"
    assert "buses" not in collector.pollers()


def test_sections_not_configured_stay_null(tmp_path):
    setup = Setup(tmp_path, train=False, buses=False)
    body = setup.snapshot()
    assert body["trains"] is None and body["buses"] is None and body["weather"] is not None
    assert set(setup.collector.pollers()) == {"weather", "upkeep", "heartbeat"}


# Upkeep


def test_upkeep_refreshes_holidays_timetable_and_history(tmp_path):
    setup = Setup(tmp_path, options=DashboardOptions(history_days=30))
    setup.collector.upkeep()
    assert setup.holiday_calls == [(tmp_path, datetime(2026, 10, 9, 10, 14), "england-and-wales")]
    assert setup.upkeep_buses.refreshes == [False]  # never forced: rebuilt only when due
    assert setup.history.swept == [datetime(2026, 10, 9, 10, 14, tzinfo=LONDON)]
    assert setup.history.purged == [(datetime(2026, 10, 9, 10, 14, tzinfo=LONDON), 30)]


def test_upkeep_builds_the_timetable_within_the_limits_it_was_given(tmp_path):
    # The install's (settings/installs.py): Docker's fit its container's memory.
    setup = Setup(tmp_path)
    limits = DocumentLimits(read=100_000_000, parse=40_000_000)
    collector = Collector(setup.settings, setup.hub, setup.history, clock=setup.clock,
                          fetch_holidays=setup._holidays, random=lambda: 0.5, monotonic=setup.monotonic,
                          timetable_limits=limits)
    collector.upkeep()
    assert setup.upkeep_buses.limits == [limits]


def test_upkeep_asks_for_the_configured_bank_holiday_division(tmp_path):
    setup = Setup(tmp_path, division="scotland")
    setup.collector.upkeep()
    assert [call[2] for call in setup.holiday_calls] == ["scotland"]


def test_upkeep_runs_at_start_then_hourly_even_when_quiet(tmp_path):
    setup = Setup(tmp_path, now=at(3, 0))
    upkeep = setup.collector.pollers()["upkeep"]
    assert upkeep.step() == 3600
    assert setup.upkeep_buses.refreshes == [False]


def test_upkeep_carries_on_after_a_failure_and_reports_it(tmp_path):
    setup = Setup(tmp_path)

    def broken():
        raise RuntimeError("BODS down")

    setup.upkeep_buses.on_refresh = broken
    with pytest.raises(RuntimeError, match="BODS down"):
        setup.collector.upkeep()
    assert setup.history.swept  # the history was still looked after


def _not_building(setup):
    return Collector(setup.settings, setup.hub, setup.history, clock=setup.clock, fetch_holidays=setup._holidays,
                     random=lambda: 0.5, monotonic=setup.monotonic, build_timetable=False)


def test_upkeep_without_build_timetable_never_downloads_one(tmp_path):
    # A Pi's fetch service: its timer and the setup search build the timetable.
    setup = Setup(tmp_path, reason="there is no bus timetable yet", options=DashboardOptions(history_days=30))
    collector = _not_building(setup)
    collector.upkeep()
    assert collector.pollers()["upkeep"].step() == 3600
    assert setup.upkeep_buses.refreshes == []
    assert len(setup.holiday_calls) == 2 and len(setup.history.swept) == 2  # the rest of upkeep still runs
    collector.poll_buses()
    buses = setup.snapshot()["buses"]
    assert buses["timetable"]["state"] == "missing"  # not "building": nothing here will build it
    assert buses["status"]["note"] == "There is no bus timetable yet"


def test_upkeep_without_build_timetable_shows_the_timetable_others_build(tmp_path):
    setup = Setup(tmp_path, reason="there is no bus timetable yet")
    collector = _not_building(setup)
    setup.buses.reason = None  # the timer saved one
    collector.poll_buses()
    assert setup.snapshot()["buses"]["timetable"]["state"] == "ready"


def test_upkeep_skips_the_timetable_while_another_build_runs(tmp_path, caplog):
    from twobells.timetable.build import TimetableBusy

    setup = Setup(tmp_path, reason="there is no bus timetable yet")

    def busy():
        raise TimetableBusy("Another bus timetable build is running")

    setup.upkeep_buses.on_refresh = busy
    with caplog.at_level("INFO"):
        setup.collector.upkeep()  # not a failure to back off from
    assert "another bus timetable build is running" in caplog.text
    assert setup.history.swept
    setup.collector.poll_buses()
    buses = setup.snapshot()["buses"]
    assert buses["timetable"]["state"] == "building"  # until the other build saves it
    assert buses["status"]["note"].startswith("Building the bus timetable")


# Quiet windows


def test_quiet_windows_stop_polling_unless_a_browser_is_about(tmp_path):
    setup = Setup(tmp_path, now=at(3, 0))
    trains = setup.collector.pollers()["trains"]
    assert setup.collector.quiet()
    assert trains.step() == 5.0 and setup.trains.calls == 0

    setup.hub.touch()
    assert not setup.collector.quiet()
    trains.step()
    assert setup.trains.calls == 1

    setup.monotonic.now += 601
    assert setup.collector.quiet()


def test_outside_the_quiet_windows_polling_goes_on(tmp_path):
    setup = Setup(tmp_path, now=at(5, 1))
    assert not setup.collector.quiet()


def test_the_heartbeat_says_whether_a_quiet_window_is_on_browser_or_not(tmp_path):
    # The wall-tablet page dims in a quiet window, though it keeps the feeds going.
    setup = Setup(tmp_path, now=at(4, 59))
    assert setup.snapshot()["quiet"] is False  # until the first heartbeat
    setup.hub.touch()
    setup.collector.pollers()["heartbeat"].step()
    assert setup.snapshot()["quiet"] is True and not setup.collector.quiet()
    setup.clock.now = at(5, 1)
    setup.collector.heartbeat()
    assert setup.snapshot()["quiet"] is False


def test_quiet_windows_come_from_the_options(tmp_path):
    from twobells.core.polling import parse_window

    setup = Setup(tmp_path, now=at(12, 0), options=DashboardOptions(quiet_windows=(parse_window("Fri 11:00-13:00"),)))
    assert setup.collector.quiet()


# Running


def test_start_stop_and_health(tmp_path, monkeypatch):
    # A poller's first publish would reset the snapshot age while we advance the clock.
    release = threading.Event()
    step = Poller.step

    def after_health_check(poller):
        assert release.wait(5)
        return step(poller)

    monkeypatch.setattr(Poller, "step", after_health_check)
    setup = Setup(tmp_path)
    collector = setup.collector
    assert not collector.healthy()  # not started
    collector.start()
    try:
        assert collector.healthy()
        setup.monotonic.now += 181  # nothing rebuilt for over three minutes
        assert not collector.healthy()
        setup.hub.refresh()
        assert collector.healthy()
    finally:
        release.set()
        started = time.monotonic()
        assert collector.stop(timeout=3)
        assert time.monotonic() - started < 3
    assert not collector.healthy()


# Disruptions


class Feed:
    """A disruption feed: the real fixture, parsed, or an error."""

    def __init__(self, parse, path):
        self.parse, self.path = parse, path
        self.calls = 0
        self.error = None

    def fetch(self):
        self.calls += 1
        if self.error:
            raise self.error
        return self.parse(self.path.read_bytes())


def disrupted(tmp_path, now=datetime(2026, 10, 9, 23, 14, tzinfo=LONDON), bus=True, train=True):
    from twobells.sources.disruptions import parse_kb_incidents, parse_siri_sx

    setup = Setup(tmp_path, now=now)
    setup.situations = Feed(parse_siri_sx, FIXTURES / "bods_siri_sx_glossop.xml")
    setup.incidents = Feed(parse_kb_incidents, FIXTURES / "kb_incidents_synthetic.xml")
    setup.settings.bus_disruptions = setup.situations if bus else None
    setup.settings.train_incidents = setup.incidents if train else None
    setup.collector = Collector(setup.settings, setup.hub, setup.history, clock=setup.clock,
                                fetch_holidays=setup._holidays, random=lambda: 0.5, monotonic=setup.monotonic)
    return setup


def titles(setup, mode=None):
    items = setup.snapshot()["disruptions"]["items"]
    return [i["title"] for i in items if mode is None or i["mode"] == mode]


def test_without_disruption_feeds_there_is_no_section(tmp_path):
    setup = Setup(tmp_path)
    assert "bus-disruptions" not in setup.collector.pollers()
    assert setup.snapshot()["disruptions"] is None


def test_disruption_feeds_are_polled_every_ten_and_thirty_minutes(tmp_path):
    pollers = disrupted(tmp_path).collector.pollers()
    assert pollers["bus-disruptions"].step() == 600 and pollers["train-incidents"].step() == 1800


# The day before Remembrance Sunday, whose road closures are at our stops.
REMEMBRANCE_EVE = datetime(2026, 11, 7, 12, 0, tzinfo=LONDON)


def test_bus_disruptions_wait_for_the_timetable_to_know_what_is_ours(tmp_path):
    setup = disrupted(tmp_path, now=REMEMBRANCE_EVE)
    setup.collector.poll_bus_disruptions()
    part = setup.snapshot()["disruptions"]
    assert part["status"]["bus"]["note"] == "Waiting for the bus timetable" and part["items"] == []
    assert part["status"]["bus"]["last_success"] == "2026-11-07T12:00:00+00:00"
    setup.collector.poll_buses()  # the timetable: 341 and 237, both BNML's
    assert titles(setup, "bus") == ["Glossop Remembrance Sunday"]
    assert setup.snapshot()["disruptions"]["items"][0]["relevance"] == "your_stop"
    assert setup.snapshot()["disruptions"]["status"]["bus"]["note"] is None
    assert setup.situations.calls == 1  # filtered again without asking again


def test_bus_disruptions_far_from_our_stops_are_left_out(tmp_path):
    # The capture's Stockport Road closure names our 394 (not in this
    # timetable) and its Hadfield roadworks our 237, but neither has a stop
    # in our area.
    setup = disrupted(tmp_path)
    setup.collector.poll_buses()
    setup.collector.poll_bus_disruptions()
    assert titles(setup, "bus") == []


def test_a_failed_disruption_poll_keeps_what_was_known_without_the_key(tmp_path):
    setup = disrupted(tmp_path, now=REMEMBRANCE_EVE)
    setup.collector.poll_buses()
    setup.collector.poll_bus_disruptions()
    setup.situations.error = RuntimeError("HTTP 500 for https://data.bus-data.dft.gov.uk/x?api_key=sekrit")
    with pytest.raises(RuntimeError):
        setup.collector.poll_bus_disruptions()
    part = setup.snapshot()["disruptions"]
    assert titles(setup, "bus") == ["Glossop Remembrance Sunday"]
    assert part["status"]["bus"]["stale"] is True and "sekrit" not in json.dumps(part)


def test_rail_incidents_are_filtered_by_the_train_board(tmp_path):
    setup = disrupted(tmp_path, now=datetime(2026, 10, 9, 22, 3, tzinfo=LONDON))
    setup.collector.poll_train_incidents()
    assert titles(setup, "train") == []
    assert setup.snapshot()["disruptions"]["status"]["train"]["note"] == "Waiting for the train board"
    setup.collector.poll_trains()  # Northern trains via Dinting and Guide Bridge
    # The works name Glossop, our own station, so they come before the signals at Dinting.
    assert titles(setup, "train") == [
        "Engineering works between Manchester Piccadilly and Glossop / Hadfield", "Disruption at Dinting",
    ]
    assert [i["relevance"] for i in setup.snapshot()["disruptions"]["items"]] == ["your_stop", "line"]
    # An empty board late at night keeps what is ours.
    setup.trains.payload = {"locationName": "Glossop", "trainServices": []}
    setup.collector.poll_trains()
    assert len(titles(setup, "train")) == 2


def test_without_the_knowledgebase_only_bus_disruptions_are_published(tmp_path):
    # No train feed means no train status: the dashboard never carries setup advice.
    setup = disrupted(tmp_path, train=False)
    assert "train-incidents" not in setup.collector.pollers()
    assert setup.snapshot()["disruptions"]["status"]["train"] is None


# The area map


def test_each_bus_poll_keeps_the_area_map_without_asking_again(tmp_path):
    setup = Setup(tmp_path)
    assert setup.hub.get("area") is None
    setup.collector.poll_buses()
    area = setup.hub.get("area")
    assert [(v["line"], v["next_stop"]) for v in area["vehicles"]] == [("341", "St Marys Road")]
    assert [s["label"] for s in area["stops"]] == ["A", "B"]
    setup.buses.error = RuntimeError("down")
    with pytest.raises(RuntimeError):
        setup.collector.poll_buses()
    assert setup.hub.get("area") == area  # the last one stays, its reports ageing
    setup.buses.reason = "the bus timetable has run out"
    setup.collector.poll_buses()
    assert setup.hub.get("area") is None


def test_timetable_changes_are_worked_out_once_per_timetable_and_day(tmp_path, monkeypatch):
    from twobells.dashboard import collector as module

    calls = []
    monkeypatch.setattr(module, "timetable_changes",
                        lambda schedule, day: calls.append(day) or [{"line": "341", "operator": "BNML",
                                                                    "from": "2026-10-25"}])
    plan = schedule()
    monkeypatch.setitem(globals(), "schedule", lambda: plan)  # the fake reads the same timetable each poll
    setup = Setup(tmp_path)
    assert setup.snapshot()["timetable_changes"] is None
    setup.collector.poll_buses()
    setup.collector.poll_buses()
    assert setup.snapshot()["timetable_changes"] == [{"line": "341", "operator": "BNML", "from": "2026-10-25"}]
    assert len(calls) == 1
    setup.clock.now += timedelta(days=1)
    setup.collector.poll_buses()
    assert len(calls) == 2
    setup.buses.reason = "the bus timetable has run out"
    setup.collector.poll_buses()
    assert setup.snapshot()["timetable_changes"] is None


# What the dashboard shows: a feed it shows nothing from isn't fetched


def showing(tmp_path, *shown, history=None):
    """A collector over every feed, with a Service Details key and a filter
    station, for a dashboard showing only `shown`; `history` if given."""
    from twobells.sources.disruptions import parse_kb_incidents, parse_siri_sx

    setup = Setup(tmp_path, now=TONIGHT, options=DashboardOptions(show=frozenset(shown)), details=True)
    setup.situations = Feed(parse_siri_sx, FIXTURES / "bods_siri_sx_glossop.xml")
    setup.incidents = Feed(parse_kb_incidents, FIXTURES / "kb_incidents_synthetic.xml")
    setup.settings.bus_disruptions, setup.settings.train_incidents = setup.situations, setup.incidents
    setup.collector = Collector(setup.settings, setup.hub, history or setup.history, clock=setup.clock,
                                fetch_holidays=setup._holidays, random=lambda: 0.5, monotonic=setup.monotonic)
    return setup


def test_just_the_times_fetches_only_the_departures_and_their_history_still_records(tmp_path):
    setup = showing(tmp_path, "next_to_catch")
    pollers = setup.collector.pollers()
    assert set(pollers) == {"trains", "buses", "upkeep", "heartbeat"}
    for poller in pollers.values():
        assert poller.step() > 0 and poller.failures == 0
    assert setup.details.asked == []
    assert (setup.situations.calls, setup.incidents.calls) == (0, 0)
    body = setup.snapshot()
    assert body["weather"] is None and body["disruptions"] is None and body["trains"]["positions"] is None
    assert body["trains"]["rows"] and body["buses"]["rows"]
    assert all(row["position"] is None for row in body["trains"]["rows"])
    assert [mode for mode, _, _ in setup.history.observed] == ["train", "bus"]


def test_the_weather_is_fetched_while_the_dashboard_shows_it(tmp_path):
    setup = showing(tmp_path, "weather")
    assert set(setup.collector.pollers()) == {"trains", "buses", "weather", "upkeep", "heartbeat"}
    setup.collector.poll_weather()
    assert setup.snapshot()["weather"]["now"]["text"] == "Light rain"


def test_the_disruptions_are_fetched_while_the_dashboard_shows_them(tmp_path):
    setup = showing(tmp_path, "disruptions")
    pollers = setup.collector.pollers()
    assert {"bus-disruptions", "train-incidents"} <= set(pollers) and "weather" not in pollers
    pollers["bus-disruptions"].step()
    pollers["train-incidents"].step()
    assert (setup.situations.calls, setup.incidents.calls) == (1, 1)
    assert setup.snapshot()["disruptions"] is not None


@pytest.mark.parametrize("item", ["where", "area_map"])
def test_where_the_trains_are_is_asked_for_where_it_is_and_around_here(tmp_path, item):
    setup = showing(tmp_path, item)
    setup.collector.poll_trains()
    assert setup.details.asked == IDS[:3]
    assert positions(setup)[0]["where"] == "At Glossop now"


@pytest.mark.parametrize("item, watched", [("performance", True), ("where", False)])
def test_trains_that_have_left_are_followed_only_for_the_performance_page(tmp_path, item, watched):
    history = History(tmp_path / "history")
    setup = showing(tmp_path, item, history=history)
    setup.collector.poll_trains()
    leave_first_train(setup)
    setup.clock.now = datetime(2026, 10, 9, 22, 50, tzinfo=LONDON)
    setup.collector.poll_trains()
    # The 22:25, due at the filter station at 22:57, is asked about once it has left only by the watch.
    asked_on_the_board = 1 if item == "where" else 0
    assert setup.details.asked.count(IDS[1]) - asked_on_the_board == (1 if watched else 0)
    assert bool(history.following(datetime(2026, 10, 9, 23, 30, tzinfo=LONDON))) == watched
    history.close()


# Trams, from the tram timetable (sources/trams.py).


def _tram_collector(tmp_path, build_timetable=True, saved=True):
    from dataclasses import replace

    from tests.timetable.test_trams import NOW, STOPS, read
    from twobells.sources.trams import TramTimetableSource
    from twobells.timetable import trams

    if saved:
        trams.save(tmp_path, read())
    clock = Clock(NOW.replace(tzinfo=LONDON))
    source = TramTimetableSource(tmp_path, STOPS, LONDON, rows=10, clock=clock)
    setup = Setup(tmp_path, train=False, buses=False, weather=False)
    settings = replace(setup.settings, metro=source, metro_upkeep=source, metro_stops=STOPS,
                       walk=WalkTimes(metro={"A": 5}))
    hub = Hub("Glossop", settings.walk, clock=clock, monotonic=setup.monotonic)
    collector = Collector(settings, hub, None, clock=clock, fetch_holidays=setup._holidays, random=lambda: 0.5,
                          monotonic=setup.monotonic, build_timetable=build_timetable)
    return collector, hub


def test_trams_are_polled_every_minute_from_the_timetable(tmp_path):
    collector, hub = _tram_collector(tmp_path)
    assert collector.pollers()["trams"].step() == 60
    part = json.loads(hub.current()[1])["metro"]
    assert part["label"] == "Trams" and part["timetable"]["state"] == "ready"
    assert part["timetable"]["built"] == "2026-10-19T07:55:00+01:00"
    assert [(r["scheduled"], r["destination"]) for r in part["rows"][:3]] == [
        ("08:05", "Altrincham"), ("08:09", "Bury"), ("00:10", "Bury")]
    assert part["stops"]["A"] == {"name": "Piccadilly", "code": "9400ZZMAPIC", "walk_min": 5}


def test_without_a_tram_timetable_the_trams_say_why(tmp_path):
    collector, hub = _tram_collector(tmp_path, build_timetable=False, saved=False)
    collector.poll_trams()
    part = json.loads(hub.current()[1])["metro"]
    assert part["rows"] == [] and part["timetable"]["state"] == "missing"
    assert part["status"]["note"] == "There is no tram timetable yet"
    collector, hub = _tram_collector(tmp_path, saved=False)
    collector.poll_trams()
    assert json.loads(hub.current()[1])["metro"]["timetable"]["state"] == "building"  # until upkeep has tried


def test_upkeep_builds_the_tram_timetable_and_only_with_build_timetable(tmp_path, monkeypatch):
    from twobells.timetable import trams

    built = []
    monkeypatch.setattr(trams, "refresh", lambda folder, stops, now, force=False: built.append(stops))
    collector, _ = _tram_collector(tmp_path, build_timetable=False)
    collector.upkeep()
    assert built == []
    collector, _ = _tram_collector(tmp_path)
    collector.upkeep()
    assert built == [{"A": "9400ZZMAPIC"}]


# London's metro, live from TfL (sources/tfl.py).


def _london_collector(tmp_path, http=None, rows=10):
    from dataclasses import replace

    from tests.sources.test_tfl import LINES, NOW, STOPS, Http
    from twobells.sources.tfl import TflSource

    clock = Clock(NOW.astimezone(LONDON))
    source = TflSource(STOPS, LONDON, rows=rows, lines=LINES, http_get=http or Http(), clock=clock)
    setup = Setup(tmp_path, train=False, buses=False, weather=False)
    settings = replace(setup.settings, metro_live=source, metro_stops=STOPS, walk=WalkTimes(metro={"T": 4}),
                       options=DashboardOptions(metro_rows=rows))
    hub = Hub("Bank", settings.walk, clock=clock, monotonic=setup.monotonic)
    collector = Collector(settings, hub, None, clock=clock, fetch_holidays=setup._holidays, random=lambda: 0.5,
                          monotonic=setup.monotonic)
    return collector, hub, clock


def test_london_s_times_are_polled_every_half_minute_and_the_status_every_five(tmp_path):
    collector, hub, _ = _london_collector(tmp_path)
    pollers = collector.pollers()
    assert (pollers["trams"].step(), pollers["tfl-status"].step()) == (30, 300)
    part = json.loads(hub.current()[1])["metro"]
    assert part["label"] == "Metro" and part["live"] is True
    assert [(r["scheduled"], r["line"], r["destination"]) for r in part["rows"]][:3] == [
        ("08:00", "Waterloo & City line", "Check Front of Train"), ("08:01", "Northern line", "Edgware"),
        ("08:01", "DLR", "Bank")]
    assert [m["kind"] for m in part["messages"]] == ["service", "service", "station"]
    assert part["stops"]["U"] == {"name": "Canary Wharf DLR", "code": "940GZZDLCAN", "walk_min": None}


def test_a_failing_tfl_status_keeps_the_times_and_its_messages_go_after_half_an_hour(tmp_path):
    from tests.sources.test_tfl import Http

    collector, hub, clock = _london_collector(tmp_path)
    collector.poll_live_trams()
    collector.poll_tfl_status()
    assert len(json.loads(hub.current()[1])["metro"]["messages"]) == 3
    collector._settings.metro_live._http_get = Http(fail="Status")
    with pytest.raises(RuntimeError):
        collector.poll_tfl_status()
    part = json.loads(hub.current()[1])["metro"]
    assert len(part["messages"]) == 3 and part["status"]["error"] is None  # the times are fine
    clock.now += timedelta(minutes=31)
    collector.poll_live_trams()
    assert json.loads(hub.current()[1])["metro"]["messages"] == []


def test_without_a_rail_key_the_trains_say_why_and_nothing_polls_them(tmp_path):
    from dataclasses import replace

    from twobells.dashboard.collector import Collector
    from twobells.sources.darwin import TRAINS_NEED_KEY

    setup = Setup(tmp_path, train=False)
    settings = replace(setup.settings, train_note=TRAINS_NEED_KEY)
    collector = Collector(settings, setup.hub, setup.history, clock=setup.clock, fetch_holidays=setup._holidays,
                          random=lambda: 0.5, monotonic=setup.monotonic)
    trains = setup.snapshot()["trains"]
    assert trains["rows"] == [] and trains["station"] == "GLO"
    assert trains["status"]["note"] == TRAINS_NEED_KEY and trains["status"]["error"] is None
    assert "trains" not in collector.pollers()


@pytest.mark.parametrize("watch_only", [False, True])
def test_a_blocked_lookup_never_holds_up_the_next_train_board(tmp_path, watch_only):
    options = DashboardOptions(train_interval_seconds=0.02,
                               show=frozenset({"performance"} if watch_only else {"where", "performance"}))
    setup, history, collector = watching(tmp_path, options=options)
    started, release, moved = threading.Event(), threading.Event(), threading.Event()
    fetch, details = setup.trains.fetch_board, setup.details.details

    def board():
        if started.is_set():
            setup.trains.payload["trainServices"][0]["platform"] = "9"
            if not watch_only:
                leave_first_train(setup)
        return fetch()

    def blocked(identity):
        started.set()
        release.wait(5)
        return details(identity)

    publish = setup.hub.publish
    seen = []

    def record(part, data, *args):
        result = publish(part, data, *args)
        if part == "trains":
            seen.append(data["rows"][0]["platform"])
            if seen[-1] == "9":
                moved.set()
        return result

    if watch_only:
        collector.poll_trains()
        leave_first_train(setup)
        setup.clock.now = TONIGHT.replace(minute=50)
    setup.trains.fetch_board = board
    setup.details.details = blocked
    setup.hub.publish = record
    collector.start()
    try:
        assert started.wait(2)
        assert moved.wait(1), "the train board stalled behind an optional lookup"
        assert collector.healthy()
        # The first board may be gone by the time the worker catches up.
        assert "22:25" in [t.scheduled for t in history.following(TONIGHT.replace(hour=23, minute=30))]
        assert not collector.stop(timeout=0.05)
    finally:
        release.set()
        assert collector.stop(timeout=3)
        history.close()
    assert set(seen[seen.index("9"):]) == {"9"}
    assert not collector.healthy()


def test_late_positions_publish_only_the_latest_board(tmp_path):
    setup = Setup(tmp_path, now=TONIGHT, details=True, options=DashboardOptions(train_interval_seconds=0.02))
    started, release, updated = threading.Event(), threading.Event(), threading.Event()
    fetch, details = setup.trains.fetch_board, setup.details.details
    publish = setup.hub.publish
    seen = []

    def board():
        if started.is_set():
            setup.trains.payload["trainServices"][0]["platform"] = "8"
        return fetch()

    def blocked(identity):
        started.set()
        release.wait(5)
        return details(identity)

    def record(part, data, *args):
        result = publish(part, data, *args)
        if part == "trains":
            row = data["rows"][0]
            seen.append(row["platform"])
            if row["platform"] == "8":
                release.set()
            if row["position"]:
                updated.set()
        return result

    setup.trains.fetch_board = board
    setup.details.details = blocked
    setup.hub.publish = record
    setup.collector.start()
    try:
        assert updated.wait(2)
    finally:
        release.set()
        assert setup.collector.stop(timeout=3)
    assert seen[0] == "2" and set(seen[seen.index("8"):]) == {"8"}
    assert setup.details.asked == IDS[:3]


def test_anonymous_london_predictions_only_follow_a_unique_match(tmp_path):
    from tests.sources.test_tfl import good

    times = [8]

    def predictions(url, headers):
        if "LUBNK" not in url:
            return []
        return [good(vehicleId=None, expectedArrival=f"2026-10-19T07:{minute:02}:00Z")[0] for minute in times]

    collector, hub, clock = _london_collector(tmp_path, predictions)

    def poll(*minutes):
        times[:] = minutes
        clock.now += timedelta(seconds=30)
        collector.poll_live_trams()
        return json.loads(hub.current()[1])["metro"]["rows"]

    [first] = poll(8)
    [later] = poll(9)
    assert later["id"] == first["id"] and later["leave_at"] != first["leave_at"]
    nearby = poll(8, 10)
    assert first["id"] not in {r["id"] for r in nearby}
    [single] = poll(9)
    assert single["id"] not in {r["id"] for r in nearby}
    [distant] = poll(19)
    assert distant["id"] != single["id"]


@pytest.mark.parametrize("before,after", [([9], [8, 10]), ([8, 10], [9]), ([8], [9, 12])])
def test_london_prediction_checks_both_sides_of_the_row_limit(tmp_path, before, after):
    from tests.sources.test_tfl import good

    times = before

    def predictions(url, headers):
        if "LUBNK" not in url:
            return []
        return [good(vehicleId=None, expectedArrival=f"2026-10-19T07:{minute:02}:00Z")[0] for minute in times]

    collector, hub, clock = _london_collector(tmp_path, predictions, rows=1)
    collector.poll_live_trams()
    [old] = json.loads(hub.current()[1])["metro"]["rows"]
    times = after
    clock.now += timedelta(seconds=30)
    collector.poll_live_trams()
    [new] = json.loads(hub.current()[1])["metro"]["rows"]
    assert (old["id"] == new["id"]) == (after == [9, 12])
