import dataclasses
import itertools
import threading
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from tests.paths import FIXTURES
from twobells.board.app import Board, SourceConfig, run_once
from twobells.board.panel import HDMI_1280X400, PHAT
from twobells.board.render import Palette
from twobells.board.state import StateStore
from twobells.board.view import CodeView, SetupView
from twobells.core.model import Departure, Status
from twobells.core.polling import PollPolicy, parse_window

THU_0700 = datetime(2026, 10, 8, 7, 0)


class FakeSource:
    def __init__(self, name, departures=()):
        self.name = name
        self.departures = list(departures)
        self.calls = 0
        self.error = None

    def fetch(self):
        self.calls += 1
        if self.error:
            raise self.error
        return list(self.departures)


class FakeDisplay:
    palette = Palette(white=0, black=1, accent=2)
    panel = PHAT

    def __init__(self):
        self.shown = []

    def show(self, image):
        self.shown.append(image)


def train(scheduled="07:12", expected=None, status=Status.ON_TIME):
    return Departure("train", "Northern", "Manchester Piccadilly", scheduled, expected, status)


def bus(scheduled="07:20"):
    return Departure("bus", "341", "Hyde", scheduled, None, Status.ON_TIME)


def morning(minutes):
    return PollPolicy((parse_window("Mon-Fri 06:45-09:00"),), timedelta(minutes=minutes))


def make_board(trains, buses, bus_budget=28):
    return Board(
        title="GLO > MAN",
        sources=[
            SourceConfig(trains, morning(2), stale_after=timedelta(minutes=6)),
            SourceConfig(buses, morning(5), stale_after=timedelta(minutes=15), daily_budget=bus_budget),
        ],
    )


def setup(bus_budget=28):
    trains = FakeSource("train", [train()])
    buses = FakeSource("bus", [bus()])
    return trains, buses, make_board(trains, buses, bus_budget), FakeDisplay(), {}


def test_first_run_fetches_everything_and_renders():
    trains, buses, board, display, state = setup()
    result = run_once(board, state, display, THU_0700)
    assert (trains.calls, buses.calls) == (1, 1)
    assert result.rendered
    assert len(display.shown) == 1
    assert [r.left for r in result.view.section("train").rows] == ["07:12"]


def test_the_board_draws_a_section_for_each_of_its_modes_in_order():
    trains, buses, board, display, state = setup()
    view = run_once(board, state, display, THU_0700).view
    assert [(s.mode, s.label) for s in view.sections] == [("train", "Trains"), ("bus", "Buses")]
    buses_alone = dataclasses.replace(board, sources=board.sources[1:], modes=("bus",))
    view = run_once(buses_alone, {}, FakeDisplay(), THU_0700).view
    assert [s.mode for s in view.sections] == ["bus"]
    assert [r.left for r in view.section("bus").rows] == ["341"]


def test_unchanged_data_within_interval_neither_fetches_nor_renders():
    trains, buses, board, display, state = setup()
    run_once(board, state, display, THU_0700)
    result = run_once(board, state, display, THU_0700 + timedelta(minutes=1))
    assert (trains.calls, buses.calls) == (1, 1)
    assert not result.rendered


def test_each_source_follows_its_own_interval():
    trains, buses, board, display, state = setup()
    run_once(board, state, display, THU_0700)
    run_once(board, state, display, THU_0700 + timedelta(minutes=2))
    assert (trains.calls, buses.calls) == (2, 1)


def test_changed_data_triggers_render():
    trains, buses, board, display, state = setup()
    run_once(board, state, display, THU_0700)
    trains.departures = [train(expected="07:19", status=Status.LATE)]
    result = run_once(board, state, display, THU_0700 + timedelta(minutes=2))
    assert result.rendered
    assert result.view.section("train").rows[0].right == "Exp 07:19"


def test_unchanged_data_never_redraws_however_long_it_has_been():
    trains, buses, board, display, state = setup()
    trains.departures = [train("08:30")]
    buses.departures = [bus("08:40")]
    run_once(board, state, display, THU_0700)
    for minutes in range(1, 60):
        assert not run_once(board, state, display, THU_0700 + timedelta(minutes=minutes)).rendered
    assert len(display.shown) == 1


def test_bus_fetch_refused_when_daily_budget_spent():
    trains, buses, board, display, state = setup(bus_budget=1)
    run_once(board, state, display, THU_0700)
    run_once(board, state, display, THU_0700 + timedelta(minutes=5))
    assert buses.calls == 1


def test_budget_is_charged_one_hit_per_stop():
    trains, buses, board, display, state = setup(bus_budget=3)
    buses.cost = 2
    run_once(board, state, display, THU_0700)
    run_once(board, state, display, THU_0700 + timedelta(minutes=5))
    assert buses.calls == 1


def test_failed_fetch_keeps_previous_departures():
    trains, buses, board, display, state = setup()
    trains.departures = [train("08:30")]
    run_once(board, state, display, THU_0700)
    trains.error = OSError("network down")
    result = run_once(board, state, display, THU_0700 + timedelta(minutes=2))
    assert [r.left for r in result.view.section("train").rows] == ["08:30"]
    assert not result.view.section("train").stale


def test_source_marked_stale_when_failures_outlast_threshold():
    trains, buses, board, display, state = setup()
    trains.departures = [train("08:30")]
    run_once(board, state, display, THU_0700)
    trains.error = OSError("network down")
    result = None
    for minutes in (2, 4, 6, 8):
        result = run_once(board, state, display, THU_0700 + timedelta(minutes=minutes))
    assert result.view.section("train").stale
    assert result.rendered


def test_nothing_fetched_outside_windows():
    trains, buses, board, display, state = setup()
    saturday = datetime(2026, 10, 10, 7, 0)
    result = run_once(board, state, display, saturday)
    assert (trains.calls, buses.calls) == (0, 0)
    assert not result.view.section("train").stale


def test_state_survives_a_round_trip_through_disk(tmp_path):
    trains, buses, board, display, state = setup()
    run_once(board, state, display, THU_0700)
    store = StateStore(tmp_path / "state.json")
    store.save(state)

    restored = store.load()
    result = run_once(board, restored, display, THU_0700 + timedelta(minutes=1))

    assert (trains.calls, buses.calls) == (1, 1)
    assert not result.rendered
    assert [r.left for r in result.view.section("train").rows] == ["07:12"]


def at_platform(platform, scheduled="08:30"):
    return dataclasses.replace(train(scheduled), platform=platform)


def test_a_platform_unlike_the_last_fetchs_is_marked_changed_across_runs(tmp_path):
    trains, buses, board, display, state = setup()
    store = StateStore(tmp_path / "state.json")
    trains.departures = [at_platform("1")]
    result = run_once(board, state, display, THU_0700)
    assert result.view.section("train").rows[0].platform == "Plat 1"
    # The board's timer starts afresh each run: what was fetched comes from the file.
    store.save(state)
    state = store.load()
    trains.departures = [at_platform("2")]
    result = run_once(board, state, display, THU_0700 + timedelta(minutes=2))
    assert result.view.section("train").rows[0].platform == "Plat 2 (changed)"
    store.save(state)
    state = store.load()
    # Still marked while it stays on its new platform.
    result = run_once(board, state, display, THU_0700 + timedelta(minutes=4))
    assert result.view.section("train").rows[0].platform == "Plat 2 (changed)"


def test_a_platform_is_never_compared_with_yesterdays_train():
    trains, buses, board, display, state = setup()
    trains.departures = [at_platform("1")]
    run_once(board, state, display, THU_0700)
    # The same time next morning is another train.
    trains.departures = [at_platform("2")]
    result = run_once(board, state, display, THU_0700 + timedelta(days=1))
    assert result.view.section("train").rows[0].platform == "Plat 2"


def test_run_loop_ticks_and_advances_a_simulated_clock():
    from twobells.board.app import run_loop
    from twobells.emulator.fake import SimClock

    trains, buses, board, display, state = setup()
    clock = SimClock(THU_0700)
    seen, sleeps = [], []
    run_loop(
        board,
        state,
        display,
        clock,
        tick_seconds=2,
        ticks=3,
        sleep=sleeps.append,
        on_tick=lambda now, result: seen.append(now),
    )
    assert seen == [THU_0700 + timedelta(minutes=m) for m in range(3)]
    assert sleeps == [2, 2, 2]


def test_run_loop_saves_state_each_tick(tmp_path):
    from twobells.board.app import run_loop

    trains, buses, board, display, state = setup()
    store = StateStore(tmp_path / "state.json")
    run_loop(board, state, display, lambda: THU_0700, 0, ticks=1, sleep=lambda s: None, store=store)
    assert store.load()["sources"]["train"]["departures"]


def test_failed_fetch_logs_one_line_without_traceback(caplog):
    trains, buses, board, display, state = setup()
    trains.error = OSError("network down")
    with caplog.at_level("WARNING"):
        run_once(board, state, display, THU_0700)
    [record] = [r for r in caplog.records if "train" in r.getMessage()]
    assert "network down" in record.getMessage()
    assert record.exc_info is None


def minutely(**overrides):
    """Board whose trains poll every minute, so changes land between redraws."""
    trains, buses, board, display, state = setup()
    sources = [SourceConfig(trains, morning(1), stale_after=timedelta(minutes=6))]
    board = dataclasses.replace(board, sources=sources, **overrides)
    return trains, board, display, state


def test_changes_within_two_minutes_of_a_redraw_are_held_back():
    trains, board, display, state = minutely()
    run_once(board, state, display, THU_0700)
    trains.departures = [train(expected="07:19", status=Status.LATE)]
    held = run_once(board, state, display, THU_0700 + timedelta(minutes=1))
    assert trains.calls == 2
    assert held.view.section("train").rows[0].right == "Exp 07:19"
    assert not held.rendered
    assert len(display.shown) == 1


def test_held_change_is_drawn_once_two_minutes_have_passed():
    trains, board, display, state = minutely()
    run_once(board, state, display, THU_0700)
    trains.departures = [train(expected="07:19", status=Status.LATE)]
    run_once(board, state, display, THU_0700 + timedelta(minutes=1))
    result = run_once(board, state, display, THU_0700 + timedelta(minutes=2))
    assert result.rendered
    assert len(display.shown) == 2


def test_minimum_redraw_gap_is_configurable():
    trains, board, display, state = minutely(min_redraw=timedelta(minutes=5))
    run_once(board, state, display, THU_0700)
    trains.departures = [train(expected="07:19", status=Status.LATE)]
    assert not run_once(board, state, display, THU_0700 + timedelta(minutes=4)).rendered
    assert run_once(board, state, display, THU_0700 + timedelta(minutes=5)).rendered


def test_board_walk_times_produce_leave_text():
    from twobells.core.walk import WalkTimes

    trains, buses, board, display, state = setup()
    board = dataclasses.replace(board, walk=WalkTimes(train=7, bus={"*": 5}))
    result = run_once(board, state, display, THU_0700)
    assert result.view.section("train").leave == "Leave by 07:05 (07:12)"
    assert result.view.section("bus").rows[0].leave == "Leave by 07:15"


def test_board_theme_picks_wording_and_renderer():
    from twobells.board.themes import theme_named

    trains, buses, board, display, state = setup()
    trains.departures = [train(status=Status.CANCELLED)]
    board = dataclasses.replace(board, theme=theme_named("sign"))
    result = run_once(board, state, display, THU_0700)
    assert result.view.section("train").rows[0].right == "Cancelled"
    counts = {c: n for n, c in display.shown[0].getcolors()}
    assert counts[display.palette.black] > counts.get(display.palette.white, 0)


SATURDAY = datetime(2026, 10, 10, 12, 0)


def test_prime_fetches_every_source_outside_its_windows():
    trains, buses, board, display, state = setup()
    trains.departures = [train("12:30")]
    result = run_once(board, state, display, SATURDAY, prime=True)
    assert (trains.calls, buses.calls) == (1, 1)
    assert result.view.section("train").rows


def test_prime_still_respects_the_daily_bus_budget():
    trains, buses, board, display, state = setup(bus_budget=1)
    buses.cost = 2
    run_once(board, state, display, SATURDAY, prime=True)
    assert buses.calls == 0
    assert trains.calls == 1


def test_without_prime_nothing_is_fetched_outside_windows():
    trains, buses, board, display, state = setup()
    run_once(board, state, display, SATURDAY)
    assert (trains.calls, buses.calls) == (0, 0)


def test_run_loop_primes_only_the_first_tick():
    from twobells.board.app import run_loop
    from twobells.emulator.fake import SimClock

    trains, buses, board, display, state = setup()
    run_loop(board, state, display, SimClock(SATURDAY), 0, ticks=3, sleep=lambda s: None, prime=True)
    assert (trains.calls, buses.calls) == (1, 1)


class FakeScreen(FakeDisplay):
    from twobells.board.panel import HDMI_1280X400 as panel  # noqa: N811 - the display's panel attribute


def test_screen_gets_a_running_clock():
    trains, buses, board, display, state = setup()
    result = run_once(board, state, FakeScreen(), THU_0700 + timedelta(seconds=15))
    assert result.view.clock == "07:00:15"


def test_epaper_gets_no_clock():
    trains, buses, board, display, state = setup()
    assert run_once(board, state, display, THU_0700).view.clock is None


def test_screen_redraws_every_second_without_a_minimum_gap():
    trains, buses, board, display, state = setup()
    screen = FakeScreen()
    for second in range(3):
        assert run_once(board, state, screen, THU_0700 + timedelta(seconds=second)).rendered
    assert len(screen.shown) == 3
    assert screen.shown[0].size == (1280, 400)


def test_screen_does_not_redraw_when_nothing_changed():
    trains, buses, board, display, state = setup()
    screen = FakeScreen()
    run_once(board, state, screen, THU_0700)
    assert not run_once(board, state, screen, THU_0700).rendered


class CountingStore:
    def __init__(self):
        self.saves = 0

    def save(self, state):
        self.saves += 1


def test_loop_writes_state_only_when_fetched_data_changes():
    from twobells.board.app import run_loop

    trains, buses, board, display, state = setup()
    store = CountingStore()
    times = iter(THU_0700 + timedelta(seconds=s) for s in range(30))
    run_loop(board, state, FakeScreen(), lambda: next(times), 0, ticks=30, sleep=lambda s: None, store=store)
    # Redrawn 30 times, but both sources were fetched only on the first tick:
    # saved with the bus budget spent before its fetch, then with what was fetched.
    assert store.saves == 2


# --- Route strip page (screens only) ---

from twobells.board.app import Tracker  # noqa: E402
from twobells.sources.bods import Vehicle  # noqa: E402
from twobells.timetable.route import RouteStop, RouteStrip  # noqa: E402

STRIP = RouteStrip(
    "341",
    "A",
    (
        RouteStop("The Junction", 53.444467, -1.965966),
        RouteStop("Grapes Inn", 53.444223, -1.962774),
        RouteStop("Sunlaws Street", 53.443494, -1.959026),
        RouteStop("St Marys Road", 53.443511, -1.955759),
        RouteStop("Arundel Street", 53.443519, -1.95326),
        RouteStop("Henry Street", 53.44384, -1.948999),
    ),
)


class FakeVehicles:
    def __init__(self, vehicles=()):
        self.vehicles = list(vehicles)
        self.calls = 0
        self.error = None

    def fetch(self):
        self.calls += 1
        if self.error:
            raise self.error
        return list(self.vehicles)


def vehicle_at(index, line="341"):
    stop = STRIP.stops[index]
    return Vehicle(line, "Hyde", "inbound", stop.lat, stop.lon, "2026-10-08T07:00:00+01:00", 90.0)


def bus_on(line, scheduled, stop="A"):
    return Departure("bus", line, "Hyde", scheduled, None, Status.ON_TIME, stop=stop)


def tracked_setup(buses_due, vehicles=()):
    trains, buses, board, display, state = setup()
    buses.departures = list(buses_due)
    positions = FakeVehicles(vehicles)
    tracker = Tracker(positions, {"341": STRIP}, morning(0.5))
    board = dataclasses.replace(board, tracker=tracker)
    return board, positions, state


# 07:00:05 is in the departures part of the 25 s cycle; 07:00:20 in the bus part.
DEPARTURES_TIME = THU_0700 + timedelta(seconds=5)
ROUTE_TIME = THU_0700 + timedelta(seconds=20)


def test_screen_alternates_between_departures_and_the_bus():
    board, _, state = tracked_setup([bus_on("341", "07:20")], [vehicle_at(2)])
    screen = FakeScreen()
    first = run_once(board, state, screen, DEPARTURES_TIME)
    second = run_once(board, state, screen, ROUTE_TIME)
    assert (first.page, second.page) == ("departures", "route")
    assert second.rendered
    assert second.route.title == "341 to Hyde"
    assert second.route.bus_at == pytest.approx(2, abs=0.01)
    assert second.route.where == "3 stops away"


def test_epaper_never_shows_the_bus_page_or_polls_positions():
    board, positions, state = tracked_setup([bus_on("341", "07:20")], [vehicle_at(2)])
    result = run_once(board, state, FakeDisplay(), ROUTE_TIME)
    assert (result.page, result.route) == ("departures", None)
    assert positions.calls == 0


def test_no_bus_page_without_a_tracked_bus_to_catch():
    board, _, state = tracked_setup([bus_on("237", "07:20")])
    result = run_once(board, state, FakeScreen(), ROUTE_TIME)
    assert (result.page, result.route) == ("departures", None)


def test_bus_page_follows_the_next_bus_you_can_still_reach():
    from twobells.core.walk import WalkTimes

    # Walk 7 min: the 07:05 has gone by the time you'd get there, the 07:25 has not.
    board, _, state = tracked_setup([bus_on("341", "07:05"), bus_on("341", "07:25")], [vehicle_at(4), vehicle_at(1)])
    board = dataclasses.replace(board, walk=WalkTimes(bus={"*": 7}))
    route = run_once(board, state, FakeScreen(), ROUTE_TIME).route
    assert route.due == "07:25"
    # The nearer bus is the 07:05; the one wanted is the one behind it.
    assert route.bus_at == pytest.approx(1, abs=0.01)


def test_bus_page_says_when_positions_stop_arriving():
    board, positions, state = tracked_setup([bus_on("341", "07:20")], [vehicle_at(2)])
    run_once(board, state, FakeScreen(), THU_0700)
    positions.error = OSError("down")
    route = run_once(board, state, FakeScreen(), THU_0700 + timedelta(minutes=3, seconds=20)).route
    assert route.bus_at is None
    assert route.where == "Position not updating"


def test_no_bus_page_outside_the_bus_windows():
    board, positions, state = tracked_setup([bus_on("341", "12:20")], [vehicle_at(2)])
    result = run_once(board, state, FakeScreen(), SATURDAY + timedelta(seconds=20), prime=True)
    assert result.route is None
    assert positions.calls == 0


def pages(board, state, display, start, seconds):
    return [run_once(board, state, display, start + timedelta(seconds=s)).page for s in seconds]


def test_the_clock_page_is_off_unless_asked_for():
    trains, buses, board, display, state = setup()
    assert "clock_page" not in board.show
    assert set(pages(board, state, FakeScreen(), THU_0700, range(60))) == {"departures"}


def test_a_screen_shows_the_clock_for_10_s_after_the_departures():
    trains, buses, board, display, state = setup()
    board = dataclasses.replace(board, show=board.show | {"clock_page"})
    shown = pages(board, state, FakeScreen(), THU_0700, range(50))
    assert shown == (["departures"] * 15 + ["clock"] * 10) * 2
    clock = FakeScreen()
    result = run_once(board, state, clock, THU_0700 + timedelta(seconds=15))
    assert result.rendered and clock.shown[-1].size == (1280, 400)
    # A new second, a new picture: the seconds hand moves.
    assert run_once(board, state, clock, THU_0700 + timedelta(seconds=16)).rendered


def test_with_a_bus_to_follow_the_clock_comes_after_the_bus_page():
    board, _, state = tracked_setup([bus_on("341", "07:20")], [vehicle_at(2)])
    board = dataclasses.replace(board, show=board.show | {"clock_page"})
    shown = pages(board, state, FakeScreen(), THU_0700, range(35))
    assert shown == ["departures"] * 15 + ["route"] * 10 + ["clock"] * 10


def test_e_paper_never_shows_the_clock_page():
    trains, buses, board, display, state = setup()
    board = dataclasses.replace(board, show=board.show | {"clock_page"})
    assert run_once(board, state, display, THU_0700 + timedelta(seconds=20)).page == "departures"


def test_the_code_page_beats_the_clock_page():
    trains, buses, board, display, state = setup()
    board = dataclasses.replace(board, show=board.show | {"clock_page"}, reset_code=Waiting(CODE))
    assert run_once(board, state, FakeScreen(), THU_0700 + timedelta(seconds=20)).page == "code"


def test_positions_are_polled_on_their_own_interval():
    board, positions, state = tracked_setup([bus_on("341", "07:20")])
    for second in range(0, 61, 5):
        run_once(board, state, FakeScreen(), THU_0700 + timedelta(seconds=second))
    assert positions.calls == 3  # at 0, 30 and 60 s


def test_without_the_bus_page_its_positions_are_not_asked_for():
    board, positions, state = tracked_setup([bus_on("341", "07:20")], [vehicle_at(2)])
    run_once(board, state, FakeScreen(), THU_0700)  # with the bus page, they are
    assert positions.calls == 1 and "vehicles" in state
    board = dataclasses.replace(board, show=board.show - {"bus_page"})
    for second in range(0, 121, 5):
        result = run_once(board, state, FakeScreen(), ROUTE_TIME + timedelta(seconds=second))
        assert result.route is None
    assert positions.calls == 1
    assert "vehicles" not in state  # nor does the settings site say how asking for them goes


def test_positions_are_not_written_to_disk():
    from twobells.board.app import _fetched

    board, _, state = tracked_setup([bus_on("341", "07:20")], [vehicle_at(2)])
    run_once(board, state, FakeScreen(), THU_0700)
    assert "vehicles" in state
    assert "vehicles" not in _fetched(state)


def test_positions_with_their_journey_start_save_and_read_back(tmp_path):
    # Live positions name the timetabled journey they run, with its start time
    # (a datetime); saving the state with them must not fail, and the bus page
    # must still place the bus from the saved state.
    aimed = datetime(2026, 10, 8, 6, 40, tzinfo=ZoneInfo("Europe/London"))
    tracked = dataclasses.replace(vehicle_at(2), operator="BNML", origin_ref="1800SB12345", origin_aimed=aimed)
    board, positions, state = tracked_setup([bus_on("341", "07:20")], [tracked])
    run_once(board, state, FakeScreen(), THU_0700)
    store = StateStore(tmp_path / "state.json")
    store.save(state)
    saved = store.load()
    positions.vehicles = []
    positions.error = OSError("down")  # so the page can only use what was saved
    route = run_once(board, saved, FakeScreen(), ROUTE_TIME).route
    assert route.bus_at == pytest.approx(2, abs=0.01)


def test_a_saved_position_that_doesnt_read_back_is_skipped():
    board, positions, state = tracked_setup([bus_on("341", "07:20")], [vehicle_at(2)])
    run_once(board, state, FakeScreen(), THU_0700)
    state["vehicles"]["items"].append({"line": "341", "origin_aimed": "not a time"})
    positions.error = OSError("down")
    route = run_once(board, state, FakeScreen(), ROUTE_TIME).route
    assert route.bus_at == pytest.approx(2, abs=0.01)


@pytest.mark.parametrize("change", [{"lat": 10**400}, {"lat": "53.4"}, {"operator": 5}, {"bearing": "east"}])
def test_the_bus_page_skips_a_bad_saved_position_and_places_the_good_one(change):
    board, positions, state = tracked_setup([bus_on("341", "07:20")], [vehicle_at(2)])
    run_once(board, state, FakeScreen(), THU_0700)
    good = state["vehicles"]["items"][0]
    state["vehicles"]["items"].insert(0, {**good, **change})
    positions.error = OSError("down")
    route = run_once(board, state, FakeScreen(), ROUTE_TIME).route
    assert route.bus_at == pytest.approx(2, abs=0.01)


# A hand-edited or corrupt state.json: a number, not a time, or a time with an
# offset, which can't be compared with the board's clock (local, with none).
BAD_SAVED_TIMES = [5, "garbage", "2026-10-08T06:58:00+01:00", ["07:00"]]


@pytest.mark.parametrize("saved", BAD_SAVED_TIMES)
def test_a_bad_saved_position_time_reads_as_never_rather_than_stopping_the_board(saved):
    board, positions, state = tracked_setup([bus_on("341", "07:20")], [vehicle_at(2)])
    run_once(board, state, FakeScreen(), THU_0700)
    state["vehicles"].update(last_success=saved, last_attempt=saved)
    positions.error = OSError("down")
    route = run_once(board, state, FakeScreen(), ROUTE_TIME).route
    assert route.bus_at is None  # no time it was fetched: too old to show
    assert positions.calls == 2  # never asked counts as due


def test_run_loop_switches_to_reloaded_settings():
    from twobells.board.app import run_loop

    trains, buses, board, display, state = setup()
    renamed = dataclasses.replace(board, title="Renamed")
    answers = iter([None, renamed, None])
    titles = []
    times = iter(THU_0700 + timedelta(minutes=m) for m in range(0, 30, 3))
    run_loop(board, state, display, lambda: next(times), 0, ticks=3, sleep=lambda s: None,
             on_tick=lambda now, result: titles.append(result.view.title), reload=lambda: next(answers))
    assert titles == ["GLO > MAN", "Renamed", "Renamed"]


# --- Departures age out (oz5.2) ---


def test_morning_departures_do_not_come_back_in_the_evening():
    trains, buses, board, display, state = setup()
    trains.departures = [train("08:45")]
    buses.departures = [bus("08:40")]
    run_once(board, state, display, THU_0700.replace(hour=8, minute=30))
    # 08:40 is within 12 hours of 20:41 on the clock, but it was this morning.
    result = run_once(board, state, display, THU_0700.replace(hour=20, minute=41))
    assert result.view.section("train").rows == ()
    assert result.view.section("bus").rows == ()
    assert not result.view.section("bus").stale


def test_departures_after_midnight_stay_until_they_leave():
    trains, buses, board, display, state = setup()
    trains.departures = []
    buses.departures = [bus("00:20")]
    run_once(board, state, display, THU_0700.replace(hour=23, minute=50), prime=True)
    friday = THU_0700 + timedelta(days=1)
    assert [r.left for r in run_once(board, state, display, friday.replace(hour=0, minute=10)).view.section("bus").rows] == ["341"]
    assert run_once(board, state, display, friday.replace(hour=12, minute=30)).view.section("bus").rows == ()


# --- A failed draw keeps what was fetched (oz5.3) ---


class BrokenDisplay(FakeDisplay):
    def show(self, image):
        raise OSError("GPIO busy")


def test_failed_draw_is_not_recorded_so_the_next_run_draws_again():
    trains, buses, board, display, state = setup()
    with pytest.raises(OSError):
        run_once(board, state, BrokenDisplay(), THU_0700)
    assert "last_render" not in state
    assert state["sources"]["bus"]["last_attempt"]
    assert run_once(board, state, display, THU_0700 + timedelta(minutes=1)).rendered


def test_run_loop_saves_state_before_a_draw_failure_escapes():
    from twobells.board.app import run_loop

    trains, buses, board, display, state = setup()
    store = CountingStore()
    with pytest.raises(OSError):
        run_loop(board, state, BrokenDisplay(), lambda: THU_0700, 0, ticks=1, sleep=lambda s: None, store=store)
    assert store.saves == 2  # the bus budget before its fetch; then all of it as the fault escapes


def test_malformed_saved_departures_are_skipped():
    trains, buses, board, display, state = setup()
    run_once(board, state, display, THU_0700)
    state["sources"]["train"]["departures"].append({"mode": "train", "unexpected": True})
    result = run_once(board, state, display, THU_0700 + timedelta(minutes=1))
    assert [r.left for r in result.view.section("train").rows] == ["07:12"]


# --- How the board is drawn counts as a change (oz5.12) ---


def test_new_look_alone_redraws_epaper_once_the_gap_has_passed():
    from twobells.board.themes import theme_named

    trains, buses, board, display, state = setup()
    run_once(board, state, display, THU_0700)
    signed = dataclasses.replace(board, theme=theme_named("sign"))
    assert not run_once(signed, state, display, THU_0700 + timedelta(minutes=1)).rendered
    assert run_once(signed, state, display, THU_0700 + timedelta(minutes=2)).rendered
    assert not run_once(signed, state, display, THU_0700 + timedelta(minutes=4)).rendered


def test_new_accent_or_rotation_redraws_epaper():
    trains, buses, board, display, state = setup()
    run_once(board, state, display, THU_0700)
    yellow = FakeDisplay()
    yellow.palette = Palette(white=0, black=1, accent=3)
    assert run_once(board, state, yellow, THU_0700 + timedelta(minutes=2)).rendered
    turned = FakeDisplay()
    turned.palette = yellow.palette
    turned.rotate = 180
    assert run_once(board, state, turned, THU_0700 + timedelta(minutes=4)).rendered


def test_turning_a_real_inky_round_redraws_it():
    from twobells.board.displays.display import InkyDisplay

    class Inky:
        WHITE, BLACK, RED = 0, 1, 2

        def set_image(self, image):
            pass

        def show(self):
            pass

    trains, buses, board, display, state = setup()
    run_once(board, state, InkyDisplay(device=Inky()), THU_0700)
    assert not run_once(board, state, InkyDisplay(device=Inky()), THU_0700 + timedelta(minutes=2)).rendered
    assert run_once(board, state, InkyDisplay(device=Inky(), rotate_180=True), THU_0700 + timedelta(minutes=4)).rendered


def test_clock_going_back_an_hour_does_not_pause_the_board():
    # At the end of summer time the local clock goes from 01:59 back to 01:00.
    trains, board, display, state = minutely()
    run_once(board, state, display, THU_0700.replace(hour=7, minute=59))
    trains.departures = [train("08:30", expected="08:37", status=Status.LATE)]
    result = run_once(board, state, display, THU_0700)
    assert trains.calls == 2
    assert result.rendered


def test_a_failed_fetch_records_a_short_error_without_keys():
    trains, buses, board, display, state = setup()
    trains.error = OSError("GET https://api.example/board?x=1 failed: x-apikey: secret-rdm-key")
    run_once(board, state, display, THU_0700)
    error = state["sources"]["train"]["last_error"]
    assert error["at"] == "2026-10-08T07:00:00"
    assert "secret-rdm-key" not in error["message"] and "x=1" not in error["message"]
    assert error["message"].startswith("GET https://api.example/board?…")


def test_a_failed_fetch_logs_no_keys(caplog):
    trains, buses, board, display, state = setup()
    buses.error = OSError("https://transportapi.com/v3/x.json?app_id=myid&app_key=tapi-secret refused")
    with caplog.at_level("WARNING"):
        run_once(board, state, display, THU_0700)
    assert "tapi-secret" not in caplog.text and "myid" not in caplog.text


def test_a_successful_fetch_clears_the_last_error():
    trains, buses, board, display, state = setup()
    trains.error = OSError("network down")
    run_once(board, state, display, THU_0700)
    trains.error = None
    run_once(board, state, display, THU_0700 + timedelta(minutes=2))
    assert "last_error" not in state["sources"]["train"]
    assert state["sources"]["train"]["last_success"] == "2026-10-08T07:02:00"


def test_a_failed_position_fetch_records_an_error_and_success_clears_it():
    board, positions, state = tracked_setup([bus_on("341", "07:20")])
    positions.error = RuntimeError("https://data.bus-data.dft.gov.uk/api/v1/datafeed/?api_key=bods-secret timed out")
    run_once(board, state, FakeScreen(), THU_0700)
    error = state["vehicles"]["last_error"]
    assert error["at"] == "2026-10-08T07:00:00" and "bods-secret" not in error["message"]
    positions.error = None
    run_once(board, state, FakeScreen(), THU_0700 + timedelta(seconds=30))
    assert "last_error" not in state["vehicles"]


class NoticeSource(FakeSource):
    """Like DarwinSource: messages from the last successful fetch."""

    def __init__(self, name, departures=(), messages=()):
        super().__init__(name, departures)
        self.next_messages = list(messages)
        self.messages = []

    def fetch(self):
        departures = super().fetch()
        self.messages = list(self.next_messages)
        return departures


def notice_setup(messages=("Lifts out of use.",)):
    trains = NoticeSource("train", [train()], messages)
    buses = FakeSource("bus", [bus()])
    return trains, make_board(trains, buses), FakeDisplay(), {}


def test_disruption_messages_are_kept_with_the_train_data_and_shown():
    trains, board, display, state = notice_setup()
    result = run_once(board, state, display, THU_0700)
    assert state["sources"]["train"]["messages"] == ["Lifts out of use."]
    assert result.view.notice == "Lifts out of use."


def test_a_cleared_message_goes_from_the_board():
    trains, board, display, state = notice_setup()
    run_once(board, state, display, THU_0700)
    trains.next_messages = []
    result = run_once(board, state, display, THU_0700 + timedelta(minutes=2))
    assert result.view.notice is None
    assert result.rendered


def test_a_failed_fetch_keeps_the_last_messages_until_the_data_ages_out():
    trains, board, display, state = notice_setup()
    run_once(board, state, display, THU_0700)
    trains.error = OSError("down")
    trains.next_messages = []
    assert run_once(board, state, display, THU_0700 + timedelta(minutes=2)).view.notice == "Lifts out of use."
    assert run_once(board, state, display, THU_0700 + timedelta(minutes=6)).view.notice == "Lifts out of use."
    # Older than the train feed's stale_after (6 min): it may no longer be true.
    assert run_once(board, state, display, THU_0700 + timedelta(minutes=7)).view.notice is None


def test_data_from_after_now_counts_as_stale_once_the_clock_goes_back():
    # As PollPolicy.is_due does: a last success later than now (the clock went
    # back) can't say how old the data is, so it isn't taken as fresh.
    trains, buses, board, display, state = setup()
    run_once(board, state, display, THU_0700 + timedelta(hours=1))
    trains.error = OSError("network down")
    result = run_once(board, state, display, THU_0700)
    assert trains.calls == 2  # fetched again straight away, and failed
    assert result.view.section("train").stale


def test_messages_from_after_now_are_not_kept_once_the_clock_goes_back():
    trains, board, display, state = notice_setup()
    run_once(board, state, display, THU_0700 + timedelta(hours=1))
    trains.error = OSError("down")
    assert run_once(board, state, display, THU_0700).view.notice is None


def test_messages_age_out_after_the_polling_window_too():
    trains, board, display, state = notice_setup()
    run_once(board, state, display, THU_0700.replace(hour=8, minute=58))
    assert run_once(board, state, display, THU_0700.replace(hour=9, minute=10)).view.notice is None


def test_sources_without_messages_store_none():
    trains, buses, board, display, state = setup()
    result = run_once(board, state, display, THU_0700)
    assert "messages" not in state["sources"]["train"]
    assert result.view.notice is None


def test_saved_messages_that_are_not_text_are_ignored():
    trains, board, display, state = notice_setup(messages=())
    run_once(board, state, display, THU_0700)
    state["sources"]["train"]["messages"] = [3, None, "Lifts out of use."]
    assert run_once(board, state, display, THU_0700 + timedelta(minutes=1)).view.notice == "Lifts out of use."
    state["sources"]["train"]["messages"] = "not a list"
    assert run_once(board, state, display, THU_0700 + timedelta(minutes=1)).view.notice is None


def test_darwin_messages_reach_the_board():
    import json

    from twobells.sources.darwin import DarwinSource

    payload = json.loads((FIXTURES / "ldbws_glossop_nrcc.json").read_text())
    source = DarwinSource(api_key="k", crs="GLO", http_get=lambda url, headers: payload)
    board = make_board(source, FakeSource("bus", [bus()]))
    result = run_once(board, {}, FakeDisplay(), THU_0700.replace(hour=11, minute=45), prime=True)
    assert result.view.notice.startswith("Engineering work between Dinting and Guide Bridge")
    assert " / Ticket machines at Glossop & Dinting take cards only." in result.view.notice


from twobells.board.app import Weather  # noqa: E402
from twobells.core.walk import WalkTimes  # noqa: E402
from twobells.sources.weather import Hour  # noqa: E402


class FakeWeather:
    """Dry until 07:00, 30% from 07:00, 70% from 08:00, on THU_0700's day."""

    def __init__(self):
        self.calls = 0
        self.error = None

    def fetch(self):
        self.calls += 1
        if self.error:
            raise self.error
        chances = {7: 30, 8: 70, 9: 85}
        return [Hour(THU_0700.replace(hour=h), chances.get(h, 5), 0.0) for h in range(24)]


WEATHER_WALK = WalkTimes(train=7, bus={"*": 5})


def weather_setup(trains=(), buses=(), walk=WEATHER_WALK, threshold=50):
    weather = FakeWeather()
    board = dataclasses.replace(
        make_board(FakeSource("train", trains), FakeSource("bus", buses)),
        walk=walk,
        weather=Weather(weather, morning(30), threshold),
    )
    return weather, board, FakeDisplay(), {}


def at(hhmm):
    hour, minute = map(int, hhmm.split(":"))
    return THU_0700.replace(hour=hour, minute=minute)


def test_without_weather_settings_there_is_no_forecast_and_no_rain_line():
    trains, buses, board, display, state = setup()
    result = run_once(board, state, display, THU_0700)
    assert "weather" not in state
    assert result.view.rain is None


def test_weather_is_polled_every_30_minutes_inside_the_windows_only():
    weather, board, display, state = weather_setup()
    run_once(board, state, display, at("06:40"))  # before any window opens
    assert weather.calls == 0
    for minute in range(45, 60):
        run_once(board, state, display, at(f"06:{minute}"))
    assert weather.calls == 1
    run_once(board, state, display, at("07:14"))
    assert weather.calls == 1
    run_once(board, state, display, at("07:15"))
    assert weather.calls == 2
    run_once(board, state, display, at("09:30"))  # windows closed
    assert weather.calls == 2


def test_without_the_rain_warning_the_forecast_is_not_asked_for():
    weather, board, display, state = weather_setup(trains=[train("08:12")])
    board = dataclasses.replace(board, show=board.show - {"rain"})
    for minute in range(0, 60, 5):
        assert run_once(board, state, display, at(f"07:{minute:02}")).view.rain is None
    assert weather.calls == 0 and "weather" not in state


def test_rain_before_you_reach_the_train_is_shown():
    weather, board, display, state = weather_setup(trains=[train("08:12")])
    # Leave 08:05, at the station 08:12: rain is likely from 08:00.
    assert run_once(board, state, display, at("07:50")).view.rain == "Rain from 08:00 (70%)"


def test_rain_after_you_reach_the_train_is_not():
    weather, board, display, state = weather_setup(trains=[train("07:42")])
    # At the station 07:42; 07:00-08:00 is only 30%.
    assert run_once(board, state, display, at("07:20")).view.rain is None


def test_the_next_departure_you_can_catch_sets_the_window():
    # The 07:42 is out of reach at 07:40 with a 7 minute walk; the 08:12 is next.
    weather, board, display, state = weather_setup(trains=[train("07:42"), train("08:12")])
    assert run_once(board, state, display, at("07:40")).view.rain == "Rain from 08:00 (70%)"


def test_a_bus_you_can_catch_sooner_sets_the_window():
    # The bus at 07:55 (5 min walk) comes before the 08:12 train: at the stop before the rain.
    weather, board, display, state = weather_setup(trains=[train("08:12")], buses=[bus("07:55")])
    assert run_once(board, state, display, at("07:40")).view.rain is None


def test_without_walk_times_the_next_hour_counts():
    weather, board, display, state = weather_setup(trains=[train("09:12")], walk=WalkTimes())
    assert run_once(board, state, display, at("07:05")).view.rain == "Rain from 08:00 (70%)"
    weather, board, display, state = weather_setup(walk=WalkTimes())
    assert run_once(board, state, display, at("06:55")).view.rain is None  # 08:00 is over an hour away


def test_with_nothing_left_to_catch_the_next_hour_counts():
    weather, board, display, state = weather_setup(trains=[])
    assert run_once(board, state, display, at("07:05")).view.rain == "Rain from 08:00 (70%)"


def test_already_raining_says_from_now_on_a_screen():
    weather, board, display, state = weather_setup(trains=[train("08:42")])
    screen = FakeDisplay()
    screen.panel = HDMI_1280X400
    assert run_once(board, state, screen, at("08:10")).view.rain == "Rain from 08:10 (70%)"


def test_already_raining_on_epaper_gives_the_hours_start_so_it_need_not_redraw():
    weather, board, display, state = weather_setup(trains=[train("08:42")])
    assert run_once(board, state, display, at("08:10")).view.rain == "Rain from 08:00 (70%)"
    assert run_once(board, state, display, at("08:11")).view.rain == "Rain from 08:00 (70%)"


def test_threshold_comes_from_the_settings():
    weather, board, display, state = weather_setup(trains=[train("07:42")], threshold=30)
    assert run_once(board, state, display, at("07:20")).view.rain == "Rain from 07:00 (30%)"


def test_a_failed_forecast_keeps_the_last_one_until_it_is_too_old():
    weather, board, display, state = weather_setup(walk=WalkTimes())
    run_once(board, state, display, at("07:05"))
    weather.error = OSError("down")
    assert run_once(board, state, display, at("07:40")).view.rain == "Rain from 08:00 (70%)"
    assert weather.calls == 2
    # Older than max_age (3 hours; 30 minutes here), it isn't trusted, though it covers the time.
    later = dataclasses.replace(board, weather=dataclasses.replace(board.weather, max_age=timedelta(minutes=30)))
    assert run_once(later, state, display, at("07:40")).view.rain is None


def test_a_malformed_saved_forecast_is_replaced():
    weather, board, display, state = weather_setup(walk=WalkTimes())
    state["weather"] = "nonsense"
    assert run_once(board, state, display, at("07:05")).view.rain == "Rain from 08:00 (70%)"
    state["weather"]["hours"] = [{"start": 3}]
    weather.error = OSError("down")
    assert run_once(board, state, display, at("07:40")).view.rain is None


def test_rain_line_redraws_the_board():
    weather, board, display, state = weather_setup(walk=WalkTimes())
    run_once(board, state, display, at("06:45"))  # 07:00-08:00 is 30%: dry enough
    result = run_once(board, state, display, at("07:05"))
    assert result.view.rain and result.rendered


def test_loop_also_saves_every_few_minutes_so_the_status_panel_keeps_up():
    from twobells.board.app import run_loop

    trains, buses, board, display, state = setup()
    store = CountingStore()
    # Saturday: outside every window, so nothing is fetched, but the screen keeps
    # redrawing; the saved redraw time must not go stale for the status panel.
    times = iter(SATURDAY + timedelta(seconds=s) for s in range(0, 11 * 60, 10))
    run_loop(board, state, FakeScreen(), lambda: next(times), 0, ticks=66, sleep=lambda s: None, store=store)
    assert store.saves >= 3  # at the start, then at least every 5 minutes


def test_changing_the_text_size_redraws_the_epaper():
    from twobells.board.themes import theme_named, with_text_size

    trains, buses, board, display, state = setup()
    board = dataclasses.replace(board, theme=theme_named("plain"))
    run_once(board, state, display, THU_0700)
    bigger = dataclasses.replace(board, theme=with_text_size(theme_named("plain"), 12))
    assert run_once(bigger, state, display, THU_0700 + timedelta(minutes=3)).rendered


def fallback_board(buses):
    trains = FakeSource("train", [train()])
    return Board(
        title="GLO > MAN",
        sources=[
            SourceConfig(trains, morning(2), stale_after=timedelta(minutes=6)),
            SourceConfig(buses, morning(2), stale_after=timedelta(minutes=30), daily_budget=28,
                         fallback_policy=morning(12)),
        ],
    )


def test_a_source_falling_back_is_polled_at_the_fallback_pace():
    buses = FakeSource("bus", [bus()])
    buses.falling_back = True
    board, display, state = fallback_board(buses), FakeDisplay(), {}
    for minutes in range(0, 13):
        run_once(board, state, display, THU_0700 + timedelta(minutes=minutes))
    assert buses.calls == 2  # 07:00 and 07:12


def test_a_source_not_falling_back_is_polled_at_its_own_pace():
    buses = FakeSource("bus", [bus()])
    buses.falling_back = False
    board, display, state = fallback_board(buses), FakeDisplay(), {}
    for minutes in range(0, 13):
        run_once(board, state, display, THU_0700 + timedelta(minutes=minutes))
    assert buses.calls == 7  # every 2 minutes


def test_a_source_that_costs_nothing_never_spends_the_budget():
    buses = FakeSource("bus", [bus()])
    buses.cost = 0
    board, display, state = fallback_board(buses), FakeDisplay(), {}
    for minutes in range(0, 120, 2):
        run_once(board, state, display, THU_0700 + timedelta(minutes=minutes))
    assert buses.calls == 60
    assert state.get("budgets", {}).get("bus", {}).get("used", 0) == 0  # nothing spent: none kept


def test_a_source_s_note_is_saved_with_its_departures_and_cleared_after():
    buses = FakeSource("bus", [bus()])
    buses.note = "From TransportAPI: there is no bus timetable yet, key=abc"
    board, display, state = fallback_board(buses), FakeDisplay(), {}
    run_once(board, state, display, THU_0700)
    assert state["sources"]["bus"]["note"] == "From TransportAPI: there is no bus timetable yet, key=REDACTED"
    buses.note = None
    run_once(board, state, display, THU_0700 + timedelta(minutes=2))
    assert "note" not in state["sources"]["bus"]


def test_a_source_falling_back_is_only_polled_in_the_fallback_windows():
    buses = FakeSource("bus", [bus()])
    buses.falling_back = True
    trains = FakeSource("train", [train()])
    board = Board(
        title="GLO > MAN",
        sources=[
            SourceConfig(trains, morning(2), stale_after=timedelta(minutes=6)),
            SourceConfig(buses, PollPolicy((parse_window("Mon-Sun 06:00-23:00"),), timedelta(minutes=2)),
                         stale_after=timedelta(minutes=30), daily_budget=28,
                         fallback_policy=PollPolicy((parse_window("Mon-Fri 17:00-18:00"),), timedelta(minutes=12))),
        ],
    )
    display, state = FakeDisplay(), {}
    run_once(board, state, display, THU_0700, prime=False)
    for minutes in range(1, 60):
        run_once(board, state, display, THU_0700 + timedelta(minutes=minutes))
    assert buses.calls == 0
    run_once(board, state, display, THU_0700.replace(hour=17))
    assert buses.calls == 1


class WaitingBuses(FakeSource):
    """A bus source with no timetable, whose fallback isn't due."""

    falling_back = True

    def __init__(self):
        super().__init__("bus", [bus()])
        self.waiting = "There is no bus timetable yet; TransportAPI stands in only at its own checking times"

    def idle_note(self):
        return self.waiting


def test_a_source_not_polled_while_falling_back_saves_why():
    buses = WaitingBuses()
    trains = FakeSource("train", [train()])
    board = Board(
        title="GLO > MAN",
        sources=[
            SourceConfig(trains, morning(2), stale_after=timedelta(minutes=6)),
            SourceConfig(buses, morning(2), stale_after=timedelta(minutes=30), daily_budget=28,
                         fallback_policy=PollPolicy((parse_window("Mon-Fri 17:00-18:00"),), timedelta(minutes=12))),
        ],
    )
    state = {}
    run_once(board, state, FakeDisplay(), THU_0700)
    assert buses.calls == 0
    assert state["sources"]["bus"]["note"] == buses.waiting
    buses.waiting = None  # the timetable arrived: the note stays until a fetch says otherwise
    run_once(board, state, FakeDisplay(), THU_0700 + timedelta(minutes=1))
    assert state["sources"]["bus"]["note"].startswith("There is no bus timetable yet")


# --- The settings reset code page ---


class Waiting:
    """A reset_code hook: the code page while `code` is set."""

    def __init__(self, code=None):
        self.code = code
        self.fail = False

    def __call__(self):
        if self.fail:
            raise PermissionError("reset.lock")
        return self.code


CODE = CodeView("123 456", "07:10", 1_800_000_600.0)


def pixels(image):
    return image.tobytes()


def test_a_waiting_code_takes_the_panel_straight_away():
    trains, board, display, state = minutely(reset_code=Waiting())
    first = run_once(board, state, display, THU_0700)
    assert first.page == "departures"
    board.reset_code.code = CODE
    # A minute later, inside min_redraw: drawn anyway, someone is waiting for it.
    result = run_once(board, state, display, THU_0700 + timedelta(minutes=1))
    assert result.rendered and result.page == "code"
    assert pixels(display.shown[-1]) == pixels(board.theme.render_code(CODE, display.palette, display.panel))
    assert pixels(display.shown[-1]) != pixels(display.shown[0])


def test_the_code_page_is_drawn_once_and_departures_come_back_when_it_goes():
    trains, board, display, state = minutely(reset_code=Waiting(CODE))
    assert run_once(board, state, display, THU_0700).page == "code"
    assert not run_once(board, state, display, THU_0700 + timedelta(minutes=1)).rendered
    board.reset_code.code = None
    back = run_once(board, state, display, THU_0700 + timedelta(minutes=2, seconds=-59))
    assert back.rendered and back.page == "departures"
    assert pixels(display.shown[-1]) == pixels(board.theme.render(back.view, display.palette, display.panel))
    assert len(display.shown) == 2


def test_a_new_code_replaces_the_one_on_the_panel():
    trains, board, display, state = minutely(reset_code=Waiting(CODE))
    run_once(board, state, display, THU_0700)
    board.reset_code.code = CodeView("654 321", "07:11", CODE.expires + 60)
    assert run_once(board, state, display, THU_0700 + timedelta(minutes=1)).rendered


def test_departures_are_still_fetched_while_the_code_shows():
    trains, board, display, state = minutely(reset_code=Waiting(CODE))
    run_once(board, state, display, THU_0700)
    run_once(board, state, display, THU_0700 + timedelta(minutes=1))
    assert trains.calls == 2
    assert state["sources"]["train"]["departures"]


def test_the_code_never_reaches_the_saved_state():
    trains, board, display, state = minutely(reset_code=Waiting(CODE))
    run_once(board, state, display, THU_0700)
    import hashlib
    import json

    saved = json.dumps(state)
    assert "123" not in saved.replace(str(CODE.expires), "")
    assert hashlib.sha256(b"123 456").hexdigest() not in saved


def test_a_fault_checking_for_a_code_leaves_the_departures_showing():
    trains, board, display, state = minutely(reset_code=Waiting(CODE))
    board.reset_code.fail = True
    result = run_once(board, state, display, THU_0700)
    assert result.rendered and result.page == "departures"


def test_the_code_page_beats_the_bus_page_on_a_screen():
    trains, buses, board, display, state = setup()
    board = dataclasses.replace(board, reset_code=Waiting(CODE))
    screen = FakeScreen()
    result = run_once(board, state, screen, THU_0700 + timedelta(seconds=20))
    assert result.page == "code" and result.route is None
    assert screen.shown[-1].size == (1280, 400)


@pytest.mark.parametrize("panel", ["inky-phat", "inky-phat-v1", "waveshare-10in85g", "hdmi-1280x400"])
@pytest.mark.parametrize("look", ["plain", "sign"])
def test_every_panel_and_look_draws_the_code_page(panel, look):
    from twobells.board.panel import PANELS
    from twobells.board.themes import THEMES

    trains, buses, board, _, state = setup()
    board = dataclasses.replace(board, theme=THEMES[look], reset_code=Waiting())

    class Display(FakeDisplay):
        pass

    Display.panel = PANELS[panel]
    display = Display()
    departures = run_once(board, state, display, THU_0700)
    board.reset_code.code = CODE
    code = run_once(board, state, display, THU_0700 + timedelta(minutes=1))
    assert departures.rendered and code.rendered
    image = display.shown[-1]
    assert image.size == PANELS[panel].size and image.mode == "P"
    assert pixels(image) != pixels(display.shown[0])
    assert len(image.getcolors()) >= 2  # something drawn, not a blank panel


def test_the_board_reads_the_code_the_settings_page_left(tmp_path):
    import time

    from twobells.board.app import reset_code_page
    from twobells.settings.resetcodes import ResetCodes

    page = reset_code_page(tmp_path, "Europe/London")
    assert page() is None
    codes = ResetCodes(tmp_path)
    now = time.time()
    code = codes.issue(now)
    shown = page()
    expected = datetime.fromtimestamp(now + 600, ZoneInfo("Europe/London")).strftime("%H:%M")
    assert shown == CodeView(f"{code[:3]} {code[3:]}", expected, now + 600)
    codes.verify(code, now + 1)
    assert page() is None


@pytest.mark.parametrize("panel", ["inky-phat-v1", "hdmi-1280x400"])
def test_the_emulator_shows_the_code_page(panel):
    import io

    from PIL import Image

    from twobells.board.panel import PANELS
    from twobells.emulator.server import EmulatorDisplay

    trains, buses, board, _, state = setup()
    board = dataclasses.replace(board, reset_code=Waiting(CODE))
    display = EmulatorDisplay(panel=PANELS[panel])
    assert run_once(board, state, display, THU_0700).page == "code"
    frame = Image.open(io.BytesIO(display.frame_png()))
    assert frame.size == PANELS[panel].size


# --- The set-me-up page, until the board is set up ---

SETUP_PAGE = SetupView("http://raspberrypi.local:8091/settings")


def first_run(**overrides):
    """A board not yet set up: nothing to fetch, and where to set it up."""
    return Board(title="Departures", sources=[], setup=SETUP_PAGE, **overrides), FakeDisplay(), {}


def test_a_board_not_yet_set_up_shows_where_to_do_it_once():
    board, display, state = first_run()
    result = run_once(board, state, display, THU_0700)
    assert result.rendered and result.page == "setup"
    assert pixels(display.shown[-1]) == pixels(board.theme.render_setup(SETUP_PAGE, display.palette, display.panel))
    for minutes in (1, 5, 60):  # e-paper wears: drawn once, not every tick
        assert not run_once(board, state, display, THU_0700 + timedelta(minutes=minutes)).rendered
    assert len(display.shown) == 1


def test_a_code_asked_for_to_claim_the_page_comes_before_the_setup_page():
    board, display, state = first_run(reset_code=Waiting())
    assert run_once(board, state, display, THU_0700).page == "setup"
    board.reset_code.code = CODE
    code = run_once(board, state, display, THU_0700 + timedelta(seconds=30))
    assert code.rendered and code.page == "code"
    board.reset_code.code = None
    back = run_once(board, state, display, THU_0700 + timedelta(minutes=1))
    assert back.rendered and back.page == "setup"  # straight back, whatever min_redraw says


def test_departures_take_over_straight_away_once_set_up():
    board, display, state = first_run()
    run_once(board, state, display, THU_0700)
    trains, set_up, _, _ = minutely()
    result = run_once(set_up, state, display, THU_0700 + timedelta(seconds=30))
    assert result.rendered and result.page == "departures"


def test_a_screen_not_yet_set_up_shows_no_bus_page():
    trains, buses, board, display, state = setup()
    board = dataclasses.replace(board, setup=SETUP_PAGE)
    result = run_once(board, state, FakeScreen(), THU_0700 + timedelta(seconds=20))
    assert result.page == "setup" and result.route is None


@pytest.mark.parametrize("panel", ["inky-phat", "inky-phat-v1", "waveshare-10in85g", "hdmi-1280x400"])
@pytest.mark.parametrize("look", ["plain", "sign"])
def test_every_panel_and_look_draws_the_setup_page(panel, look):
    from twobells.board.panel import PANELS
    from twobells.board.themes import THEMES

    class Display(FakeDisplay):
        pass

    Display.panel = PANELS[panel]
    board, _, state = first_run(theme=THEMES[look])
    display = Display()
    assert run_once(board, state, display, THU_0700).rendered
    image = display.shown[-1]
    assert image.size == PANELS[panel].size and image.mode == "P"
    assert len(image.getcolors()) >= 2  # something drawn, not a blank panel
    assert pixels(image) == pixels(THEMES[look].render_setup(SETUP_PAGE, display.palette, display.panel))


def test_a_delayed_train_stays_on_the_board_until_a_fetch_drops_it():
    # Darwin's "Delayed": late, with no time to go by. It must not vanish at its booked time.
    trains, buses, board, display, state = setup()
    trains.departures = [train("07:00", status=Status.LATE), train("07:30")]
    result = run_once(board, state, display, THU_0700 + timedelta(minutes=1))
    assert [r.left for r in result.view.section("train").rows] == ["07:00", "07:30"]
    assert result.view.section("train").rows[0].right == "Delayed"

    result = run_once(board, state, display, THU_0700 + timedelta(minutes=2))
    assert [r.left for r in result.view.section("train").rows] == ["07:00", "07:30"]

    trains.departures = [train("07:30")]
    result = run_once(board, state, display, THU_0700 + timedelta(minutes=3))
    assert [r.left for r in result.view.section("train").rows] == ["07:30"]


@pytest.mark.parametrize("saved", ["07:12", 5, None])
def test_malformed_saved_departures_show_none_rather_than_stopping(saved):
    trains, buses, board, display, state = setup()
    trains.error = buses.error = OSError("network down")
    entry = {"last_success": "2026-10-08T06:58:00", "departures": saved}
    state["sources"] = {"train": dict(entry), "bus": dict(entry)}
    result = run_once(board, state, display, THU_0700)
    assert result.view.section("train").rows == () and result.view.section("bus").rows == ()


@pytest.mark.parametrize("saved", BAD_SAVED_TIMES)
def test_a_bad_saved_time_reads_as_missing_with_one_warning_rather_than_stopping(saved, caplog):
    from twobells.board.state import departure_to_dict

    trains, buses, board, display, state = setup()
    trains.error = buses.error = OSError("network down")
    entry = {"last_success": saved, "last_attempt": saved, "departures": [departure_to_dict(train("07:30"))]}
    state["sources"] = {"train": dict(entry), "bus": dict(entry)}
    state["last_render"] = {"signature": "old", "at": saved, "page": "departures"}
    with caplog.at_level("WARNING"):
        result = run_once(board, state, display, THU_0700)
    assert result.rendered
    assert (trains.calls, buses.calls) == (1, 1)  # never tried counts as due
    assert result.view.section("train").rows == ()  # undated, so not shown
    # One warning for each bad time, which is dropped, so it isn't warned of again.
    warned = [r for r in caplog.records if saved in (r.args or ())]
    assert len(warned) == 5
    assert "last_success" not in state["sources"]["train"] and "last_success" not in state["sources"]["bus"]
    caplog.clear()
    with caplog.at_level("WARNING"):
        run_once(board, state, display, THU_0700 + timedelta(minutes=2))
    assert not [r for r in caplog.records if saved in (r.args or ())]


# --- Scrolling text on a screen: frames between ticks only while something scrolls ---

from twobells.board.app import board_seconds, run_loop  # noqa: E402
from twobells.board.scroll import SCROLL_FRAME_S  # noqa: E402

LONG_DESTINATION = "Manchester Piccadilly via Hadfield, Dinting, Broadbottom, Hattersley, Godley and Hyde Central"


class ScrollingScreen(FakeScreen):
    def __init__(self, scrolling=True):
        super().__init__()
        self.scrolling = scrolling
        self.frames = []
        self.scrolled = []

    def show_frame(self, frame, seconds):
        self.frames.append((frame, seconds))

    def scroll(self, seconds):
        self.scrolled.append(seconds)


class WallClock:
    """The wall clock, and a sleep that wakes at the next whole multiple of
    what it is given, as the screen loop's does; `late` makes some wake later."""

    def __init__(self, at, late=()):
        self.at, self.late, self.sleeps = at, dict(late), []

    def __call__(self):
        return self.at

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        wait = seconds - self.at % seconds
        if wait < seconds / 1000:  # as sleep_to_the_tick: a whisker short of a boundary is on it
            wait += seconds
        self.at += wait + self.late.pop(len(self.sleeps), 0)


def test_a_screen_gets_a_frame_with_the_text_that_scrolls():
    trains = FakeSource("train", [dataclasses.replace(train(), destination=LONG_DESTINATION)])
    board = make_board(trains, FakeSource("bus", [bus()]))
    screen = ScrollingScreen()
    run_once(board, {}, screen, THU_0700 + timedelta(seconds=15))
    [(frame, seconds)] = screen.frames
    assert seconds == 7 * 3600 + 15  # the board's own clock
    assert [s.text for s in frame.scrolls] == [LONG_DESTINATION]


def test_with_scrolling_off_a_screen_gets_a_still_frame_and_redraws_when_it_changes():
    trains = FakeSource("train", [dataclasses.replace(train(), destination=LONG_DESTINATION)])
    board = dataclasses.replace(make_board(trains, FakeSource("bus", [bus()])), scrolling=False)
    screen = ScrollingScreen()
    state: dict = {}
    run_once(board, state, screen, THU_0700 + timedelta(seconds=15))
    [(frame, _)] = screen.frames
    assert frame.scrolls == ()
    # Turned back on, the board redraws at once, scrolling.
    run_once(dataclasses.replace(board, scrolling=True), state, screen, THU_0700 + timedelta(seconds=15))
    assert [s.text for s in screen.frames[-1][0].scrolls] == [LONG_DESTINATION]


def test_e_paper_gets_a_still_image_with_nothing_scrolling():
    trains = FakeSource("train", [dataclasses.replace(train(), destination=LONG_DESTINATION)])
    board = make_board(trains, FakeSource("bus", [bus()]))
    display = FakeDisplay()
    run_once(board, {}, display, THU_0700)
    [image] = display.shown
    assert image.size == PHAT.size


def test_board_seconds_are_the_board_clock_into_the_day():
    assert board_seconds(datetime(2026, 10, 8, 7, 3, 15)) == 7 * 3600 + 3 * 60 + 15


def test_while_text_scrolls_the_loop_draws_frames_between_ticks():
    trains, buses, board, display, state = setup()
    screen, wall = ScrollingScreen(), WallClock(1000.0)
    times = iter([THU_0700, THU_0700 + timedelta(seconds=1)])
    run_loop(board, state, screen, lambda: next(times), 1, ticks=2, sleep=wall.sleep,
             frame_seconds=SCROLL_FRAME_S, wall=wall)
    base = board_seconds(THU_0700)
    per_second = round(1 / SCROLL_FRAME_S)
    assert screen.scrolled == [base + k * SCROLL_FRAME_S for k in range(per_second)] + [
        base + 1 + k * SCROLL_FRAME_S for k in range(per_second)]
    assert wall.sleeps == [SCROLL_FRAME_S] * 2 * per_second
    assert wall.at == 1002.0  # each tick on its whole second


def test_with_nothing_scrolling_the_loop_goes_back_to_once_a_second():
    trains, buses, board, display, state = setup()
    screen, wall = ScrollingScreen(scrolling=False), WallClock(1000.0)
    times = iter([THU_0700, THU_0700 + timedelta(seconds=1)])
    run_loop(board, state, screen, lambda: next(times), 1, ticks=2, sleep=wall.sleep,
             frame_seconds=SCROLL_FRAME_S, wall=wall)
    assert screen.scrolled == []
    assert wall.sleeps == [1, 1]


def test_a_display_that_cannot_scroll_ticks_once_a_second():
    trains, buses, board, display, state = setup()
    sleeps = []
    times = iter([THU_0700, THU_0700 + timedelta(seconds=1)])
    run_loop(board, state, FakeScreen(), lambda: next(times), 1, ticks=2, sleep=sleeps.append,
             frame_seconds=SCROLL_FRAME_S)
    assert sleeps == [1, 1]


def test_a_late_frame_is_skipped_and_the_next_tick_is_not_put_off():
    trains, buses, board, display, state = setup()
    # The third frame wakes three frames late.
    screen, wall = ScrollingScreen(), WallClock(1000.0, late={3: 3 * SCROLL_FRAME_S})
    run_loop(board, state, screen, lambda: THU_0700, 1, ticks=1, sleep=wall.sleep,
             frame_seconds=SCROLL_FRAME_S, wall=wall)
    base = board_seconds(THU_0700)
    due = [round((s - base) / SCROLL_FRAME_S) for s in screen.scrolled]
    per_second = round(1 / SCROLL_FRAME_S)
    assert due == [0, 1, 2, 6, *range(7, per_second)]  # 3, 4 and 5 skipped; each placed by its own time
    assert wall.at == 1001.0


def test_a_tick_that_ran_long_still_ends_on_its_second():
    trains, buses, board, display, state = setup()
    screen, wall = ScrollingScreen(), WallClock(1000.9)  # drawing the board took most of the second
    run_loop(board, state, screen, lambda: THU_0700, 1, ticks=1, sleep=wall.sleep,
             frame_seconds=SCROLL_FRAME_S, wall=wall)
    assert wall.at == 1001.0


class TimedScreen(ScrollingScreen):
    """A scrolling screen noting when, on the wall clock, it was moved to each moment of the board's clock."""

    def __init__(self, wall):
        super().__init__()
        self.wall, self.shown = wall, []

    def show_frame(self, frame, seconds):
        super().show_frame(frame, seconds)
        self.shown.append((self.wall(), seconds))

    def scroll(self, seconds):
        super().scroll(seconds)
        self.shown.append((self.wall(), seconds))


def slow_board(board, wall, cost=0.1):
    """`board` drawn in `cost` seconds, as the bar screen's takes up to 131 ms on a Pi 4.
    The simulated wall clock is the frame loop's: drawing on its thread moves it on;
    drawing on another thread, which the Pi's other cores run, doesn't."""
    plain = board.theme

    def frame(view, palette, panel):
        if threading.current_thread() is threading.main_thread():
            wall.at += cost
        return plain.frame(view, palette, panel)

    return dataclasses.replace(board, theme=dataclasses.replace(plain, frame=frame))


def test_a_slow_render_holds_no_scroll_step_back_at_a_tick():
    trains, buses, board, display, state = setup()
    wall = WallClock(1000.0)
    screen = TimedScreen(wall)
    times = iter([THU_0700 + timedelta(seconds=s) for s in range(3)])
    run_loop(slow_board(board, wall), state, screen, lambda: next(times), 1, ticks=3, sleep=wall.sleep,
             frame_seconds=SCROLL_FRAME_S, wall=wall)
    base = board_seconds(THU_0700)
    shown = {(round((at - 1000.0) / SCROLL_FRAME_S), round((seconds - base) / SCROLL_FRAME_S))
             for at, seconds in screen.shown}
    per_second = round(1 / SCROLL_FRAME_S)
    assert sorted(step for _, step in shown) == list(range(3 * per_second))  # every step, none skipped
    assert all(at == step for at, step in shown)  # each on its own frame time, the ticks' too
    assert len(screen.frames) == 3  # each tick's board drawn: the clock runs


def scrolling_run(board, state, screen=None, ticks=3, **kwargs):
    """`ticks` of a scrolling screen's loop, each board made ahead on the worker."""
    wall = WallClock(1000.0)
    times = iter([THU_0700 + timedelta(seconds=s) for s in range(ticks)])
    run_loop(board, state, screen or ScrollingScreen(), lambda: next(times), 1, ticks=ticks, sleep=wall.sleep,
             frame_seconds=SCROLL_FRAME_S, wall=wall, **kwargs)


def test_a_screen_s_boards_are_made_off_its_thread_with_the_speaker_saving_and_reloading_kept():
    trains, buses, board, display, state = setup()
    trains.departures = [train("07:04")]
    board = dataclasses.replace(board, show=board.show | {"announce_speaker"})
    renamed = dataclasses.replace(board, title="Renamed")
    answers = iter([None, renamed, None])
    threads, titles, speaker, store = set(), [], FakeSpeaker(), CountingStore()

    def reload():
        threads.add(threading.current_thread())
        return next(answers)

    scrolling_run(board, state, reload=reload, speaker=speaker, store=store,
                  on_tick=lambda now, result: titles.append(result.view.title))
    assert threading.main_thread() not in threads and len(threads) == 1
    assert titles == ["GLO > MAN", "Renamed", "Renamed"]
    assert [now for _, now, _ in speaker.ticks] == [THU_0700 + timedelta(seconds=s) for s in range(3)]
    # Fetched once; saved with the bus budget spent before its fetch, then with what was fetched.
    assert store.saves == 2 and (trains.calls, buses.calls) == (1, 1)
    assert state["last_render"]["at"] == "2026-10-08T07:00:02"
    assert not [t for t in threading.enumerate() if t.name == "twobells-ahead"]  # the worker has stopped


class BrokenScreen(ScrollingScreen):
    def show_frame(self, frame, seconds):
        raise OSError("screen gone")


def test_a_screen_fault_stops_the_worker_and_saves_what_was_fetched_but_not_the_redraw():
    trains, buses, board, display, state = setup()
    store = CountingStore()
    with pytest.raises(OSError, match="screen gone"):
        scrolling_run(board, state, BrokenScreen(), store=store)
    # By the worker: the bus budget before its fetch, then what was fetched; once more as the fault escapes.
    assert store.saves == 3
    assert "last_render" not in state  # never shown, so the next start draws it
    assert state["sources"]["train"]["last_success"]
    assert not [t for t in threading.enumerate() if t.name == "twobells-ahead"]


def test_a_fault_making_a_screen_s_board_reaches_the_loop_s_caller():
    trains, buses, board, display, state = setup()

    def reload():
        raise RuntimeError("restart")

    with pytest.raises(RuntimeError, match="restart"):
        scrolling_run(board, state, reload=reload)
    assert not [t for t in threading.enumerate() if t.name == "twobells-ahead"]


# A wide screen names each bus row's stop, from the bus source's timetable.


class NamedBusSource(FakeSource):
    def __init__(self, names):
        super().__init__("bus", [
            Departure("bus", "341", "Hyde", "07:20", None, Status.ON_TIME, stop="A"),
            Departure("bus", "61", "Buxton", "07:35", None, Status.ON_TIME, stop="B"),
            Departure("bus", "237", "Ashton", "07:41", None, Status.ON_TIME, stop="C"),
        ])
        self.names = names

    def stop_names(self):
        if isinstance(self.names, Exception):
            raise self.names
        return self.names


def named_board(names):
    return make_board(FakeSource("train", [train()]), NamedBusSource(names))


def test_a_screen_s_bus_rows_carry_their_stops_names_told_apart_when_they_share_one():
    board = named_board({"A": "Henry Street", "B": "Henry Street"})
    view = run_once(board, {}, FakeScreen(), THU_0700).view
    assert [(r.stop, r.stop_name) for r in view.section("bus").rows] == [
        ("A", "Henry Street A"), ("B", "Henry Street B"), ("C", None),
    ]
    assert view.section("bus").stop_names == ("Henry Street A", "Henry Street B")


def test_e_paper_never_asks_for_stop_names():
    board = named_board(AssertionError("asked"))
    view = run_once(board, {}, FakeDisplay(), THU_0700).view
    assert all(r.stop_name is None for r in view.section("bus").rows) and view.section("bus").stop_names == ()


def test_a_fault_reading_stop_names_leaves_the_labels():
    view = run_once(named_board(OSError("timetable unreadable")), {}, FakeScreen(), THU_0700).view
    assert [r.stop for r in view.section("bus").rows] == ["A", "B", "C"]
    assert all(r.stop_name is None for r in view.section("bus").rows)


class LastBusSource(FakeSource):
    """Buses, and the last bus of each line as BodsBusSource gives them."""

    def __init__(self, last):
        super().__init__("bus", [bus()])
        self.last = last
        self.asked = []

    def last_buses(self, now=None):
        self.asked.append(now)
        if isinstance(self.last, Exception):
            raise self.last
        return self.last


def last_bus_board(last):
    from twobells.sources.lastbus import LastBus

    found = [LastBus(line, "Hyde", "A", THU_0700.date(), THU_0700.replace(hour=hh, minute=mm), left)
             for line, hh, mm, left in last] if isinstance(last, list) else last
    return make_board(FakeSource("train", [train()]), LastBusSource(found))


def test_a_screen_says_the_last_bus_in_its_last_hour():
    board = last_bus_board([("341", 22, 0, 1), ("237", 23, 5, 3)])
    evening = THU_0700.replace(hour=22, minute=4)
    assert run_once(board, {}, FakeScreen(), evening).view.last_bus is None  # 61 minutes before
    assert run_once(board, {}, FakeScreen(), evening + timedelta(minutes=1)).view.last_bus == "Last bus 23:05"


def test_no_last_bus_once_it_has_gone_or_on_e_paper():
    gone = last_bus_board([("341", 22, 0, 0)])
    assert run_once(gone, {}, FakeScreen(), THU_0700.replace(hour=22, minute=30)).view.last_bus is None
    board = last_bus_board([("341", 23, 0, 1)])
    assert run_once(board, {}, FakeDisplay(), THU_0700.replace(hour=22, minute=30)).view.last_bus is None
    assert board.sources[1].source.asked == []  # e-paper never asks


def test_a_fault_finding_the_last_bus_costs_only_the_last_bus():
    board = last_bus_board(OSError("timetable unreadable"))
    view = run_once(board, {}, FakeScreen(), THU_0700).view
    assert view.last_bus is None and view.section("bus").rows


# What the board shows ([board] show, settings/show.py)


def test_without_the_bus_page_a_screen_stays_on_the_departures():
    board, _, state = tracked_setup([bus_on("341", "07:20")], [vehicle_at(2)])
    board = dataclasses.replace(board, show=board.show - {"bus_page"})
    result = run_once(board, state, FakeScreen(), ROUTE_TIME)
    assert (result.page, result.route) == ("departures", None)


def test_without_the_bus_page_the_clock_page_follows_the_departures():
    board, _, state = tracked_setup([bus_on("341", "07:20")], [vehicle_at(2)])
    board = dataclasses.replace(board, show=(board.show - {"bus_page"}) | {"clock_page"})
    shown = pages(board, state, FakeScreen(), THU_0700, range(25))
    assert shown == ["departures"] * 15 + ["clock"] * 10


def test_without_the_last_bus_a_screen_never_says_it():
    board = last_bus_board([("341", 22, 0, 1), ("237", 23, 5, 3)])
    board = dataclasses.replace(board, show=board.show - {"last_bus"})
    evening = THU_0700.replace(hour=22, minute=5)
    assert run_once(board, {}, FakeScreen(), evening).view.last_bus is None


def test_without_disruption_the_station_s_messages_are_kept_but_not_shown():
    trains, board, display, state = notice_setup()
    board = dataclasses.replace(board, show=board.show - {"disruption"})
    result = run_once(board, state, display, THU_0700)
    assert state["sources"]["train"]["messages"] == ["Lifts out of use."]
    assert result.view.notice is None


# Station announcements through a screen's speaker (board/speaker.py)


class FakeSpeaker:
    def __init__(self):
        self.ticks = []

    def tick(self, trains, now, quiet):
        self.ticks.append(([dep.scheduled for dep in trains], now, quiet))
        return []


def speaker_run(board, display, times):
    from twobells.board.app import run_loop

    speaker = FakeSpeaker()
    moments = iter(times)
    run_loop(board, {}, display, lambda: next(moments), 0, ticks=len(times), sleep=lambda s: None,
             speaker=speaker, prime=True)
    return speaker.ticks


def speaking_board(**changes):
    trains, buses, board, _, _ = setup()
    trains.departures = [train("07:04")]
    return dataclasses.replace(board, show=board.show | {"announce_speaker"}, **changes)


def test_a_screen_s_speaker_is_given_the_trains_each_tick_while_the_board_shows_it():
    ticks = speaker_run(speaking_board(), FakeScreen(), [THU_0700, THU_0700 + timedelta(seconds=1)])
    assert ticks == [(["07:04"], THU_0700, False), (["07:04"], THU_0700 + timedelta(seconds=1), False)]


def test_the_speaker_is_quiet_outside_the_train_windows_and_in_the_quiet_hours():
    assert speaker_run(speaking_board(), FakeScreen(), [THU_0700.replace(hour=6)])[0][2] is True
    quiet = speaking_board(quiet=(parse_window("Mon-Sun 06:00-07:30"),))
    assert speaker_run(quiet, FakeScreen(), [THU_0700])[0][2] is True


def test_the_speaker_says_nothing_unless_chosen_on_e_paper_or_before_setup():
    assert speaker_run(dataclasses.replace(speaking_board(), show=frozenset()), FakeScreen(), [THU_0700]) == []
    assert speaker_run(speaking_board(), FakeDisplay(), [THU_0700]) == []
    setup_page = SetupView("http://twobells.local:8091/settings/setup/")
    assert speaker_run(speaking_board(setup=setup_page), FakeScreen(), [THU_0700]) == []


# London's metro, live from TfL: its section is named for its stops, and a
# fetch without its lines' status keeps the notice it had.


class LondonSource(FakeSource):
    label = "Underground"
    empty = "No trains"

    def __init__(self, departures, messages):
        super().__init__("metro", departures)
        self.next_messages = messages
        self.messages = []

    def fetch(self):
        found = super().fetch()
        self.messages = self.next_messages
        return found


def test_london_s_section_has_its_own_heading_and_keeps_its_notice_without_a_status():
    tubes = LondonSource([Departure("metro", "Central", "Epping", "07:04", None, Status.ON_TIME, stop="T")],
                         ["Central line: Minor delays."])
    board = Board(title="Bank", sources=[SourceConfig(tubes, morning(1), stale_after=timedelta(minutes=10))],
                  modes=("metro",))
    state = {}
    result = run_once(board, state, FakeDisplay(), THU_0700)
    section = result.view.section("metro")
    assert (section.label, section.empty_text, section.rows[0].right) == ("Underground", "No trains", "Live")
    assert result.view.notice == "Central line: Minor delays."
    tubes.next_messages = None  # the status couldn't be had this time
    result = run_once(board, state, FakeDisplay(), THU_0700 + timedelta(minutes=1))
    assert result.view.notice == "Central line: Minor delays."


# Trains on with no rail key yet: the section says what to do, is not "not updating", and the state keeps the note.


def test_trains_with_no_rail_key_say_so_on_the_board_and_are_not_called_stale():
    from twobells.sources.darwin import TRAINS_NEED_KEY, NoKeyTrains

    board = Board(title="GLO", sources=[SourceConfig(NoKeyTrains(), morning(2), stale_after=timedelta(minutes=6))],
                  modes=("train",))
    state = {}
    display = FakeDisplay()
    result = run_once(board, state, display, THU_0700)
    section = result.view.section("train")
    assert (section.label, section.empty_text, section.rows, section.stale) == ("Trains", TRAINS_NEED_KEY, (), False)
    assert state["sources"]["train"]["note"] == TRAINS_NEED_KEY and "last_error" not in state["sources"]["train"]
    assert result.rendered and len(display.shown) == 1


def test_a_train_notice_saved_before_the_rail_key_went_does_not_stay_on_the_board():
    from twobells.sources.darwin import NoKeyTrains

    trains, board, display, state = notice_setup()
    run_once(board, state, display, THU_0700)
    assert state["sources"]["train"]["messages"] == ["Lifts out of use."]
    # Trains now set up with no key: every poll is a success, so the old notice would count as fresh.
    board = Board(title="GLO", sources=[SourceConfig(NoKeyTrains(), morning(2), stale_after=timedelta(minutes=6))],
                  modes=("train",))
    result = run_once(board, state, display, THU_0700 + timedelta(minutes=2))
    assert result.view.notice is None
    assert state["sources"]["train"].get("messages") == []


# --- Saving the state: a screen's restart, a card that can't be written, the bus budget ---

class FullStore:
    """A state store on a full or read-only SD card: every write fails."""

    def __init__(self):
        self.tries = 0

    def save(self, state):
        self.tries += 1
        raise OSError(28, "No space left on device")


def endless(start, step):
    """A board clock from `start`, `step` seconds a tick, for as long as it is asked."""
    moments = (start + timedelta(seconds=step * n) for n in itertools.count())
    return lambda: next(moments)


SETUP_PAGE = SetupView("http://twobells.local:8091/settings")


@pytest.mark.parametrize("scrolling", [False, True])
def test_a_screen_draws_its_page_again_after_every_restart(tmp_path, scrolling):
    # A screen starts black: what the last run drew isn't on it any more.
    board = Board(title="x", sources=[], setup=SETUP_PAGE)
    store = StateStore(tmp_path / "state.json")
    for start in range(3):
        state = store.load()
        screen, wall = (ScrollingScreen() if scrolling else FakeScreen()), WallClock(1000.0)
        run_loop(board, state, screen, endless(THU_0700 + timedelta(minutes=start), 1), 1, ticks=5,
                 sleep=wall.sleep, store=store, frame_seconds=SCROLL_FRAME_S if scrolling else None, wall=wall)
        store.save(state)
        assert len(screen.frames if scrolling else screen.shown) == 1, f"start {start + 1}"


def test_e_paper_keeps_its_last_image_across_restarts(tmp_path):
    board = Board(title="x", sources=[], setup=SETUP_PAGE)
    store = StateStore(tmp_path / "state.json")
    shown = []
    for start in range(3):
        state = store.load()
        display = FakeDisplay()
        run_loop(board, state, display, endless(THU_0700 + timedelta(minutes=5 * start), 60), 0, ticks=2,
                 sleep=lambda s: None, store=store)
        store.save(state)
        shown.append(len(display.shown))
    assert shown == [1, 0, 0]  # the panel still shows it


@pytest.mark.parametrize("scrolling", [False, True])
def test_a_full_card_never_stops_a_screen_and_is_warned_of_once(scrolling, caplog):
    trains, buses, board, display, state = setup()
    store = FullStore()
    screen, wall = (ScrollingScreen() if scrolling else FakeScreen()), WallClock(1000.0)
    with caplog.at_level("WARNING"):
        run_loop(board, state, screen, endless(THU_0700, 2), 1, ticks=600, sleep=wall.sleep, store=store,
                 frame_seconds=SCROLL_FRAME_S if scrolling else None, wall=wall)
    assert len(screen.frames if scrolling else screen.shown) == 600  # each tick's clock reached the screen
    assert len([r for r in caplog.records if "No space left" in r.getMessage()]) == 1
    # Tried again as new data comes in and every few minutes, never every tick.
    assert 2 <= store.tries <= 30
    assert buses.calls == 0  # its spend couldn't be saved
    working, _, board, _, state = setup()
    wall = WallClock(1000.0)
    run_loop(board, state, FakeScreen(), endless(THU_0700, 2), 1, ticks=600, sleep=wall.sleep, store=CountingStore())
    assert trains.calls == working.calls > 0  # the trains as on a card that works


@pytest.mark.parametrize("scrolling", [False, True])
@pytest.mark.parametrize("failing", [False, True])
def test_a_screen_on_a_full_card_asks_for_the_forecast_at_its_interval(scrolling, failing):
    # One process: what it fetched and tried stays in memory, the card or not.
    weather, board, _, state = weather_setup(trains=[train("08:12")])
    weather.error = OSError("network down") if failing else None
    screen, wall = (ScrollingScreen() if scrolling else FakeScreen()), WallClock(1000.0)
    run_loop(board, state, screen, endless(at("07:00"), 60), 1, ticks=60, sleep=wall.sleep, store=FullStore(),
             frame_seconds=SCROLL_FRAME_S if scrolling else None, wall=wall)
    assert weather.calls == 2  # 07:00 and 07:30, every 30 minutes, worked or not


@pytest.mark.parametrize("scrolling", [False, True])
def test_a_screen_fault_on_a_full_card_still_says_what_the_fault_was(scrolling):
    trains, buses, board, display, state = setup()
    if scrolling:
        with pytest.raises(OSError, match="screen gone"):
            scrolling_run(board, state, BrokenScreen(), store=FullStore())
    else:
        with pytest.raises(OSError, match="GPIO busy"):
            run_loop(board, state, BrokenDisplay(), lambda: THU_0700, 0, ticks=1, sleep=lambda s: None,
                     store=FullStore())


def test_a_budgeted_fetch_is_saved_as_spent_before_it_is_made():
    trains, buses, board, display, state = setup(bus_budget=28)
    seen = []

    def save(saved):
        seen.append((buses.calls, saved["budgets"]["bus"]["used"], saved["sources"]["bus"]["last_attempt"]))
        return True

    run_once(board, state, display, THU_0700, save=save)
    assert seen == [(0, 1, "2026-10-08T07:00:00")]  # saved as spent, then fetched
    assert (trains.calls, buses.calls) == (1, 1)


@pytest.mark.parametrize("scrolling", [False, True])
def test_a_screen_saves_a_budgeted_fetch_as_spent_before_it_is_made(scrolling):
    # One rule for the timer and a running screen: the spend is on disk before the lookup goes out.
    trains, buses, board, display, state = setup(bus_budget=28)
    seen = []

    class Store:
        def save(self, saved):
            seen.append((buses.calls, saved.get("budgets", {}).get("bus", {}).get("used")))

    wall = WallClock(1000.0)
    run_loop(board, state, ScrollingScreen() if scrolling else FakeScreen(), endless(THU_0700, 1), 1, ticks=3,
             sleep=wall.sleep, store=Store(), frame_seconds=SCROLL_FRAME_S if scrolling else None, wall=wall)
    assert seen[0] == (0, 1)  # saved as spent, then fetched
    assert buses.calls == 1


def test_a_budgeted_fetch_whose_spend_cant_be_saved_is_not_made():
    # The e-paper timer reads the state afresh each minute: a spend it can't
    # save is forgotten, and would otherwise be spent again on every run.
    trains, buses, board, display, _ = setup(bus_budget=28)
    for minute in range(120):
        state = {}  # what is on the card, which can't be written
        run_once(board, state, display, THU_0700 + timedelta(minutes=minute), prime=True, save=lambda s: False)
    assert buses.calls == 0
    assert trains.calls == 120  # not budgeted: fetched as ever


def test_a_budgeted_source_that_costs_nothing_is_fetched_though_the_state_cant_be_saved():
    # The bus timetable costs none of TransportAPI's allowance: nothing to save as spent.
    trains, buses, board, display, state = setup(bus_budget=28)
    buses.cost = 0
    saves = []
    result = run_once(board, state, display, THU_0700, save=lambda s: saves.append(1) and False)
    assert buses.calls == 1 and saves == []
    assert [r.left for r in result.view.section("bus").rows] == ["341"]
    assert "bus" not in state.get("budgets", {})  # nothing spent, so nothing to keep


def test_a_screen_whose_bus_spend_cant_be_saved_tries_again_at_the_next_check():
    trains, buses, board, display, state = setup(bus_budget=28)
    tries = []

    def save(saved):
        tries.append(saved["budgets"]["bus"]["used"])
        return False

    for second in range(6 * 60):
        run_once(board, state, FakeScreen(), THU_0700 + timedelta(seconds=second), save=save)
    assert tries == [1, 1]  # at 07:00 and at 07:05, not every second; the spend wasn't kept
    assert buses.calls == 0 and "bus" not in state["budgets"]


def test_a_spent_budget_is_warned_of_once_not_every_tick(caplog):
    trains, buses, board, display, state = setup(bus_budget=1)
    with caplog.at_level("WARNING"):
        for second in range(3600):
            run_once(board, state, FakeScreen(), THU_0700 + timedelta(seconds=second))
    assert buses.calls == 1
    assert len(caplog.records) == 1
    # Polling is as it was: the refused checks don't count as checks.
    assert state["sources"]["bus"]["last_attempt"] == "2026-10-08T07:00:00"


def test_a_budget_spent_by_a_two_stop_lookup_is_warned_of_when_the_next_wont_fit(caplog):
    trains, buses, board, display, state = setup(bus_budget=3)
    buses.cost = 2
    with caplog.at_level("WARNING"):
        run_once(board, state, display, THU_0700)
    assert len(caplog.records) == 1


def test_a_bad_saved_budget_gives_a_fresh_one_rather_than_stopping_the_board(tmp_path):
    path = tmp_path / "state.json"
    path.write_text('{"sources": {}, "budgets": {"bus": {"day": "2026-13-45", "used": 1}}}')
    trains, buses, board, display, _ = setup()
    run_once(board, StateStore(path).load(), display, THU_0700)
    assert buses.calls == 1


@pytest.mark.parametrize("when", ["9999-12-31T23:59:00", "0001-01-01T00:00:00", "2999-12-31T23:59:00"])
def test_a_saved_time_far_off_never_stops_the_board(tmp_path, when):
    # Read back from state.json, or from what was kept in memory for a card that couldn't be saved.
    import json

    from twobells.board.state import departure_to_dict

    path = tmp_path / "state.json"
    entry = {"last_success": when, "last_attempt": when, "departures": [departure_to_dict(train("07:30"))]}
    path.write_text(json.dumps({"sources": {"train": entry}, "last_render": {"at": when},
                                "weather": {"last_success": when, "last_attempt": when}}))
    trains, buses, board, display, _ = setup()
    trains.error = OSError("network down")
    for minute in range(3):
        run_once(board, StateStore(path).load(), display, THU_0700 + timedelta(minutes=minute))


def test_a_saved_forecast_hour_with_a_utc_offset_doesnt_stop_the_board():
    weather, board, display, state = weather_setup()
    weather.error = OSError("network down")
    state["weather"] = {"last_success": "2026-10-08T06:50:00",
                        "hours": [{"start": "2026-10-08T07:00:00+01:00", "probability": 90, "precipitation": 1.0}]}
    assert run_once(board, state, display, at("07:00")).view.rain is None


def test_a_saved_departure_that_doesnt_read_back_is_warned_of_once_not_every_tick(tmp_path, caplog):
    import json

    from twobells.board.state import departure_to_dict

    saturday = datetime(2026, 10, 10, 7, 0)  # outside the windows: nothing fetched replaces it
    good = departure_to_dict(train("07:30"))
    path = tmp_path / "state.json"
    path.write_text(json.dumps({"sources": {"train": {"last_success": saturday.isoformat(),
                                                      "departures": [good, {**good, "scheduled": "7:30"}]}}}))
    trains, buses, board, display, _ = setup()
    with caplog.at_level("WARNING"):
        state = StateStore(path).load()
        for second in range(60):
            result = run_once(board, state, FakeScreen(), saturday + timedelta(seconds=second))
    assert len(caplog.records) == 1
    assert [r.left for r in result.view.section("train").rows] == ["07:30"]


# --- After a start, saved departures aren't trusted until fetched: the clock may be wrong ---
# A Pi with no clock battery can boot with its clock near when it last saved,
# so departures saved hours ago would read as minutes old.


def saved_a_minute_ago():
    """The state a running board saved at 07:00, read back at 07:01 by the clock."""
    trains, buses, board, display, state = setup()
    trains.departures = [train("07:40")]
    buses.departures = [bus("07:50")]
    run_once(board, state, display, THU_0700)
    return trains, buses, board, state


def loop_results(board, state, start, ticks, scrolling, **kwargs):
    results = []
    wall = WallClock(1000.0)
    run_loop(board, state, ScrollingScreen() if scrolling else FakeScreen(), endless(start, 1), 1, ticks=ticks,
             sleep=wall.sleep, frame_seconds=SCROLL_FRAME_S if scrolling else None, wall=wall,
             on_tick=lambda now, result: results.append(result), **kwargs)
    return results


@pytest.mark.parametrize("scrolling", [False, True])
def test_a_started_screen_marks_saved_departures_until_a_fetch_succeeds(scrolling):
    trains, buses, board, state = saved_a_minute_ago()
    trains.error = OSError("network down")
    results = loop_results(board, state, THU_0700 + timedelta(minutes=1), 3, scrolling)
    assert trains.calls == 1  # not due yet: nothing extra fetched for the start
    for result in results:
        assert result.view.section("train").stale and result.view.section("bus").stale
        assert [r.left for r in result.view.section("train").rows] == ["07:40"]  # still shown, marked


@pytest.mark.parametrize("scrolling", [False, True])
def test_a_started_screen_unmarks_each_source_as_its_first_fetch_succeeds(scrolling):
    trains, buses, board, state = saved_a_minute_ago()
    # Trains are due at 07:01:48 (2 minutes, less the timer's slack); buses not until 07:04:48.
    results = loop_results(board, state, THU_0700 + timedelta(seconds=100), 10, scrolling)
    assert trains.calls == 2 and buses.calls == 1
    assert results[0].view.section("train").stale
    assert not results[-1].view.section("train").stale
    assert results[-1].view.section("bus").stale  # not yet fetched since the start


def test_a_screen_started_outside_the_windows_within_an_interval_of_the_last_try_marks_what_it_saved():
    # Its one fetch for the start waits for the interval since the last try
    # (below), and the clock that says the window is shut may be wrong.
    trains, buses, board, state = saved_a_minute_ago()
    friday_evening = datetime(2026, 10, 9, 21, 0)
    trains.departures = [train("21:30")]
    run_once(board, state, FakeDisplay(), friday_evening, prime=True)
    results = loop_results(board, state, friday_evening + timedelta(minutes=1), 2, False)
    assert trains.calls == 2  # the prime only
    assert results[-1].view.section("train").stale


def test_a_started_screen_shows_no_saved_notice_until_its_source_is_fetched():
    trains, board, display, state = notice_setup()
    run_once(board, state, display, THU_0700)
    trains.error = OSError("network down")
    results = loop_results(board, state, THU_0700 + timedelta(minutes=1), 2, False)
    assert results[-1].view.notice is None


def test_no_key_trains_are_never_marked_after_a_start():
    from twobells.sources.darwin import NoKeyTrains

    board = Board(title="GLO", sources=[SourceConfig(NoKeyTrains(), morning(2), stale_after=timedelta(minutes=6))],
                  modes=("train",))
    state = {}
    run_once(board, state, FakeDisplay(), THU_0700)
    results = loop_results(board, state, THU_0700 + timedelta(minutes=1), 2, False)
    assert not results[-1].view.section("train").stale


def test_the_e_paper_timer_trusts_what_it_saved_a_minute_ago():
    # Each run is a new process a minute after the last: it shows what it
    # saved, unmarked, until the source is next due, as ever.
    trains, buses, board, state = saved_a_minute_ago()
    trains.error = OSError("network down")
    result = run_once(board, state, FakeDisplay(), THU_0700 + timedelta(minutes=1))
    assert trains.calls == 1
    assert not result.view.section("train").stale and not result.rendered


# --- A start outside the windows fetches each free source once, so a closed window doesn't mark it all night ---

FRIDAY_EVENING = datetime(2026, 10, 9, 21, 0)


def saved_on_friday_morning(bus_cost=1):
    """The state a board saved at 08:30, with the evening's trains and buses still to come."""
    trains, buses, board, display, state = setup()
    buses.cost = bus_cost
    trains.departures = [train("21:30")]
    buses.departures = [bus("21:40")]
    run_once(board, state, display, datetime(2026, 10, 9, 8, 30))
    return trains, buses, board, state


@pytest.mark.parametrize("scrolling", [False, True])
def test_a_screen_started_outside_its_windows_fetches_each_free_source_once(scrolling):
    trains, buses, board, state = saved_on_friday_morning()
    results = loop_results(board, state, FRIDAY_EVENING, 300, scrolling)
    assert trains.calls == 2  # the morning's, and one for the start
    assert not results[0].view.section("train").stale and not results[-1].view.section("train").stale
    # TransportAPI's daily allowance is for its windows: nothing is spent on a start.
    assert buses.calls == 1 and state["budgets"]["bus"]["used"] == 1
    assert results[-1].view.section("bus").stale


@pytest.mark.parametrize("scrolling", [False, True])
def test_a_start_s_fetch_outside_the_windows_that_fails_is_not_tried_again_until_they_open(scrolling):
    trains, buses, board, state = saved_on_friday_morning()
    trains.error = OSError("network down")
    results = loop_results(board, state, FRIDAY_EVENING, 300, scrolling)
    assert trains.calls == 2  # once at the start, never every tick or every interval
    assert all(result.view.section("train").stale for result in results)


def test_a_start_s_fetch_outside_the_windows_waits_for_the_interval_since_the_last_try():
    trains, buses, board, state = saved_on_friday_morning()
    state["sources"]["train"]["last_attempt"] = "2026-10-09T20:59:30"  # by the run before this start
    results = loop_results(board, state, FRIDAY_EVENING, 120, False)
    assert trains.calls == 2
    assert results[0].view.section("train").stale and not results[-1].view.section("train").stale
    assert state["sources"]["train"]["last_success"] == "2026-10-09T21:01:18"  # 2 minutes, less the slack


def test_a_screen_systemd_restarts_over_and_over_asks_once_an_interval_not_at_each_start(tmp_path):
    trains, buses, board, state = saved_on_friday_morning()
    store = StateStore(tmp_path / "state.json")
    store.save(state)
    trains.error = OSError("network down")
    for start in range(60):  # Restart=on-failure, RestartSec=10: ten minutes of starts
        state = store.load()
        loop_results(board, state, FRIDAY_EVENING + timedelta(seconds=10 * start), 1, False, store=store)
    # Tried at 21:00:00, 21:01:50, 21:03:40, 21:05:30, 21:07:20 and 21:09:10.
    assert trains.calls - 1 == 6


def test_a_start_fetches_a_budgeted_source_outside_its_windows_only_while_it_costs_nothing():
    # The bus timetable costs nothing to read; TransportAPI, standing in for it, does.
    trains, buses, board, state = saved_on_friday_morning(bus_cost=0)
    buses.fetch_free = buses.fetch  # the timetable alone, as BodsBusSource.fetch_free reads it
    results = loop_results(board, state, FRIDAY_EVENING, 3, False)
    assert buses.calls == 2 and state.get("budgets", {}).get("bus", {}).get("used", 0) == 0
    assert not results[-1].view.section("bus").stale


class Timetable(FakeSource):
    """The bus timetable with TransportAPI to stand in: `cost` gives what
    each check finds in turn (0 while the timetable is usable), and fetch()
    falls back, a lookup, while it isn't; fetch_free() never does."""

    def __init__(self, costs, usable=True):
        super().__init__("bus", [bus("21:40")])
        self.costs, self.usable, self.lookups = list(costs), usable, 0

    @property
    def cost(self):
        return self.costs.pop(0) if len(self.costs) > 1 else self.costs[0]

    def fetch(self):
        if not self.usable:
            self.lookups += 1
        return super().fetch()

    def fetch_free(self):
        if not self.usable:
            raise OSError("no timetable")
        return super().fetch()


def timetable_board(buses):
    trains = FakeSource("train", [train("21:30")])
    return Board(title="x", sources=[
        SourceConfig(trains, morning(2), stale_after=timedelta(minutes=6)),
        SourceConfig(buses, morning(5), stale_after=timedelta(minutes=15), daily_budget=28),
    ])


@pytest.mark.parametrize("costs, usable", [
    ([0, 2], False),  # the timetable went unusable between the start's check and the charge
    ([0], False),  # and between the charge and the fetch
])
def test_a_start_s_fetch_never_spends_any_of_a_daily_budget(costs, usable):
    buses = Timetable(costs, usable)
    state = {}
    results = loop_results(timetable_board(buses), state, FRIDAY_EVENING, 3, False)
    assert buses.lookups == 0 and state.get("budgets", {}).get("bus", {}).get("used", 0) == 0
    assert results[-1].view.section("bus").stale


def test_a_check_charged_nothing_never_spends_any_of_a_daily_budget():
    # In the windows too: a timetable that goes unusable after the charge fails this check, and the next is charged.
    buses = Timetable([0, 2], usable=False)
    state = {}
    board = timetable_board(buses)
    run_once(board, state, FakeDisplay(), THU_0700)
    assert buses.lookups == 0
    run_once(board, state, FakeDisplay(), THU_0700 + timedelta(minutes=5))
    assert buses.lookups == 1 and state["budgets"]["bus"]["used"] == 2


def test_a_start_never_fetches_a_budgeted_source_with_no_way_to_fetch_for_nothing():
    # Its cost says 0, but with no fetch_free nothing says its fetch can't spend.
    trains, buses, board, state = saved_on_friday_morning(bus_cost=0)
    results = loop_results(board, state, FRIDAY_EVENING, 3, False)
    assert buses.calls == 1 and results[-1].view.section("bus").stale
    assert trains.calls == 2  # the free one still has its fetch


def test_a_start_leaves_a_source_that_never_asks_anything_alone():
    trains, buses, board, state = saved_on_friday_morning()
    trains.fetches = False  # the trains with no rail key yet
    results = loop_results(board, state, FRIDAY_EVENING, 3, False)
    assert trains.calls == 1 and not results[-1].view.section("train").stale


def test_a_start_inside_the_windows_fetches_only_as_each_source_is_due():
    trains, buses, board, state = saved_a_minute_ago()
    loop_results(board, state, THU_0700 + timedelta(minutes=1), 30, False)
    assert (trains.calls, buses.calls) == (1, 1)  # neither due yet: the 07:00 checks were a minute ago


# --- A "not updating" mark showing as the window closes stays until a fetch succeeds ---


def failing_into_the_close():
    """Trains fetched at 08:48, failing from 08:50: marked from 08:56 (6 minutes), the window shutting at 09:00."""
    trains, buses, board, display, state = setup()
    trains.departures = [train("09:05"), train("09:20")]
    run_once(board, state, display, at("08:48"))
    trains.error = OSError("network down")
    for hhmm in ("08:50", "08:52", "08:54", "08:56", "08:58"):
        run_once(board, state, display, at(hhmm))
    return trains, board, display, state


def test_a_mark_showing_as_the_window_closes_stays_after_it():
    trains, board, display, state = failing_into_the_close()
    assert run_once(board, state, display, at("08:59")).view.section("train").stale
    for hhmm in ("09:01", "09:10"):
        result = run_once(board, state, display, at(hhmm))
        assert result.view.section("train").stale, hhmm
    assert [r.left for r in result.view.section("train").rows] == ["09:20"]
    assert trains.calls == 6  # nothing fetched once the window shut


def test_a_mark_kept_past_the_close_goes_with_the_next_fetch_that_works(tmp_path):
    trains, board, display, state = failing_into_the_close()
    run_once(board, state, display, at("09:10"))
    store = StateStore(tmp_path / "state.json")
    store.save(state)
    state = store.load()  # the e-paper timer's next run, or a restart
    assert run_once(board, state, display, at("23:00")).view.section("train").stale
    trains.error = None
    friday = datetime(2026, 10, 9, 7, 0)
    assert not run_once(board, state, display, friday).view.section("train").stale
    assert not run_once(board, state, display, friday.replace(hour=9, minute=30)).view.section("train").stale


def test_a_fetch_outside_the_window_clears_the_mark():
    trains, board, display, state = failing_into_the_close()
    trains.error = None
    result = run_once(board, state, display, at("12:00"), prime=True)
    assert not result.view.section("train").stale
    assert not run_once(board, state, display, at("12:30")).view.section("train").stale


def test_data_fine_as_the_window_closes_shows_unmarked_after_it():
    trains, buses, board, display, state = setup()
    trains.departures = [train("09:05"), train("09:20")]
    run_once(board, state, display, at("08:58"))
    trains.error = OSError("network down")
    for hhmm in ("09:01", "09:10", "23:00"):
        assert not run_once(board, state, display, at(hhmm)).view.section("train").stale, hhmm


def test_a_mark_goes_with_a_fetch_made_by_any_version():
    # Rolled back to a release that knows nothing of the mark: its fetches
    # still move last_success on, and the mark was for the one before.
    from twobells.board.state import departure_to_dict, to_iso

    trains, board, display, state = failing_into_the_close()
    entry = state["sources"]["train"]
    entry["departures"] = [departure_to_dict(train("19:50"))]
    entry["last_success"] = to_iso(at("19:00"))  # as the older release's _poll leaves it
    entry.pop("last_error", None)
    result = run_once(board, state, display, at("19:40"))
    assert not result.view.section("train").stale
    assert [r.left for r in result.view.section("train").rows] == ["19:50"]


def test_a_mark_on_a_source_never_fetched_stays_until_one_is():
    trains, buses, board, display, state = setup()
    trains.error = OSError("network down")
    run_once(board, state, display, at("08:58"))  # nothing ever fetched: marked
    assert run_once(board, state, display, at("09:10")).view.section("train").stale
    state["sources"]["train"]["last_success"] = "2026-10-08T09:05:00"  # an older release's success
    assert not run_once(board, state, display, at("09:20")).view.section("train").stale


def test_no_key_trains_never_take_on_a_mark_the_keyed_trains_left():
    from twobells.sources.darwin import NoKeyTrains

    trains, board, display, state = failing_into_the_close()
    run_once(board, state, display, at("09:10"))
    assert "not_updating" in state["sources"]["train"]
    # The rail key removed: the no-key line can't be out of date.
    board = Board(title="GLO", sources=[SourceConfig(NoKeyTrains(), morning(2), stale_after=timedelta(minutes=6))],
                  modes=("train",))
    assert not run_once(board, state, display, at("12:00")).view.section("train").stale
    assert "not_updating" not in state["sources"]["train"]


# --- A box found too big for the bus source's live positions (sources/bodsbus.py's big_box) ---

from twobells.board.app import give_big_box, take_big_box  # noqa: E402

TOO_BIG = {"box": [-2.0, 53.39, -1.9, 53.5], "at": "2026-10-08T06:59:00"}


class Remembering(FakeSource):
    """A bus source that remembers a box found too big, and says when it is handed one."""

    def __init__(self, name, departures=()):
        super().__init__(name, departures)
        self.given = []
        self._big_box = None

    @property
    def big_box(self):
        return self._big_box

    @big_box.setter
    def big_box(self, value):
        self.given.append(value)
        self._big_box = value


def test_the_timer_gives_the_bus_source_the_box_its_entry_keeps_and_takes_back_what_it_has():
    buses = Remembering("bus", [bus()])
    board = make_board(FakeSource("train", [train()]), buses)
    state = {"sources": {"train": {"last_attempt": "2026-10-08T06:58:00"}, "bus": {"big_box": TOO_BIG}}}
    give_big_box(board, state)
    assert buses.big_box == ((-2.0, 53.39, -1.9, 53.5), datetime(2026, 10, 8, 6, 59))
    buses.big_box = ((-2.1, 53.39, -1.9, 53.5), datetime(2026, 10, 8, 7, 0))
    take_big_box(board, state)
    assert state["sources"] == {"train": {"last_attempt": "2026-10-08T06:58:00"},
                                "bus": {"big_box": {"box": [-2.1, 53.39, -1.9, 53.5], "at": "2026-10-08T07:00:00"}}}
    buses.big_box = None  # the one box under the cap again
    take_big_box(board, state)
    assert state["sources"]["bus"] == {}


@pytest.mark.parametrize("state", [{}, {"sources": {}}, {"sources": {"bus": None}}, {"sources": {"bus": {}}},
                                   {"sources": {"bus": {"big_box": {**TOO_BIG, "at": "soon"}}}}])
def test_with_no_box_of_the_shape_in_its_entry_the_bus_source_is_given_none(state):
    buses = Remembering("bus", [bus()])
    buses.big_box = ((-2.1, 53.39, -1.9, 53.5), datetime(2026, 10, 8, 7, 0))
    board = make_board(FakeSource("train", [train()]), buses)
    shape = {key: dict(value) for key, value in state.items()}
    give_big_box(board, state)
    assert buses.big_box is None
    take_big_box(board, state)
    assert set(state) == set(shape) and set(state.get("sources", {})) == set(shape.get("sources", {}))
    assert not isinstance(state.get("sources", {}).get("bus"), dict) or "big_box" not in state["sources"]["bus"]


@pytest.mark.parametrize("scrolling", [False, True])
def test_a_running_screen_gives_its_bus_source_nothing_from_the_state(scrolling):
    # One process: the source keeps its own in memory, as ever.
    buses = Remembering("bus", [bus()])
    board = make_board(FakeSource("train", [train()]), buses)
    state = {"sources": {"bus": {"big_box": dict(TOO_BIG)}}}
    screen, wall = (ScrollingScreen() if scrolling else FakeScreen()), WallClock(1000.0)
    run_loop(board, state, screen, endless(THU_0700, 60), 1, ticks=10, sleep=wall.sleep,
             frame_seconds=SCROLL_FRAME_S if scrolling else None, wall=wall)
    assert buses.calls > 0 and buses.given == []
    assert state["sources"]["bus"]["big_box"] == TOO_BIG


def test_station_reload_drops_old_rows_and_notices_even_when_the_new_fetch_fails(monkeypatch):
    from twobells.board.app import run_loop
    from twobells.board.config import settings_from
    from twobells.sources.darwin import DarwinSource

    def board(crs):
        return settings_from({"train": {"crs": crs, "windows": ["Mon-Fri 06:45-09:00"]}},
                             {"RDM_API_KEY": "test"}).board

    def fetch(source):
        if source is new_board.sources[0].source:
            raise OSError("offline")
        source.messages = ["Old station"]
        return [train()]

    monkeypatch.setattr(DarwinSource, "fetch", fetch)
    new_board = board("MAN")
    reloads = iter([None, new_board])
    views = []
    run_loop(board("GLO"), {}, FakeScreen(), lambda: THU_0700, 0, ticks=2, sleep=lambda s: None,
             reload=lambda: next(reloads), on_tick=lambda now, result: views.append(result.view))
    assert views[0].section("train").rows and views[0].notice == "Old station"
    assert not views[1].section("train").rows and views[1].section("train").stale
    assert views[1].notice is None


@pytest.mark.parametrize("legacy", [False, True])
def test_saved_bus_rows_must_match_the_stops_and_budget_survives(tmp_path, monkeypatch, legacy):
    from twobells.board.config import settings_from
    from twobells.sources.transportapi import TransportApiBusSource

    def board(stop):
        return settings_from({"bus": {"source": "transportapi", "stops": {"A": stop}, "daily_budget": 1,
                                      "windows": ["Mon-Fri 06:45-09:00"]}},
                             {"TAPI_APP_ID": "test", "TAPI_APP_KEY": "test"}).board

    monkeypatch.setattr(TransportApiBusSource, "fetch", lambda self: [bus()])
    state = {}
    store = StateStore(tmp_path / "state.json")
    display = FakeDisplay()
    assert run_once(board("old"), state, display, THU_0700).view.section("bus").rows
    if legacy:
        state["sources"]["bus"].pop("identity", None)
    store.save(state)
    loaded = store.load()
    result = run_once(board("old" if legacy else "new"), loaded, display, THU_0700 + timedelta(seconds=30))
    assert not result.view.section("bus").rows and result.rendered
    assert loaded["budgets"]["bus"]["used"] == 1


def test_speaker_stays_quiet_when_the_train_feed_is_stale():
    board = speaking_board()
    source = board.sources[0].source
    source.departures = [train("07:12")]

    def times():
        yield THU_0700
        source.error = OSError("offline")
        yield THU_0700 + timedelta(minutes=8)

    from twobells.board.app import run_loop

    speaker = FakeSpeaker()
    moments = times()
    run_loop(board, {}, FakeScreen(), lambda: next(moments), 0, ticks=2, speaker=speaker, sleep=lambda s: None)
    assert speaker.ticks[-1][2] is True


@pytest.mark.parametrize("look", ["plain", "sign"])
def test_an_offscreen_row_change_does_not_refresh_epaper(look):
    from twobells.board.themes import theme_named

    trains, _, board, display, state = setup()
    board = dataclasses.replace(board, theme=theme_named(look))
    trains.departures = [train(f"07:{minute}") for minute in range(12, 18)]
    run_once(board, state, display, THU_0700)
    trains.departures[-1] = train("07:18")
    assert not run_once(board, state, display, THU_0700 + timedelta(minutes=2)).rendered
    trains.departures[0] = train("07:12", status=Status.CANCELLED)
    assert run_once(board, state, display, THU_0700 + timedelta(minutes=4)).rendered


def test_a_new_location_never_reuses_the_old_forecast(monkeypatch):
    from twobells.board.config import settings_from
    from twobells.sources.weather import OpenMeteoSource

    def board(lat):
        return settings_from({"train": {"crs": "GLO", "windows": ["Mon-Fri 06:45-09:00"]},
                              "weather": {"lat": lat, "lon": -2}}, {}).board

    weather = FakeWeather()
    monkeypatch.setattr(OpenMeteoSource, "fetch", lambda self: weather.fetch())
    state = {}
    assert run_once(board(53), state, FakeScreen(), at("07:05")).view.rain
    weather.error = OSError("offline")
    assert run_once(board(54), state, FakeScreen(), at("07:06")).view.rain is None


def test_removing_a_mode_clears_its_rows_and_redraws_inside_the_epaper_gap():
    trains, buses, board, display, state = setup()
    board = dataclasses.replace(board, sources=[dataclasses.replace(c, identity=c.source.name) for c in board.sources])
    run_once(board, state, display, THU_0700)
    used = state["budgets"]["bus"]["used"]
    only_train = dataclasses.replace(board, modes=("train",), sources=board.sources[:1])
    assert run_once(only_train, state, display, THU_0700 + timedelta(minutes=1)).rendered
    assert "bus" not in state["sources"]
    assert state["budgets"]["bus"]["used"] == used
    assert trains.calls == buses.calls == 1


def test_an_unwritable_card_does_not_force_the_same_redraw_each_minute(tmp_path):
    from twobells.board.config import settings_from
    from twobells.board.unsaved import KeptSources

    board = settings_from({"bus": {"source": "transportapi", "stops": {"A": "new"},
                                   "windows": ["Mon-Fri 06:45-09:00"]}},
                          {"TAPI_APP_ID": "test", "TAPI_APP_KEY": "test"}).board
    kept = KeptSources(tmp_path, {"bus"})
    display = FakeDisplay()
    last = {}
    for minute in (5, 6, 7):
        state = {"sources": {"bus": {"identity": "a" * 64, "last_attempt": "2026-10-08T08:59:00"}},
                 "last_render": last}
        kept.carry(state)
        run_once(board, state, display, THU_0700.replace(hour=11, minute=minute))
        assert kept.keep(state)
        last = state["last_render"]
    assert len(display.shown) == 1


def pausing(board):
    from twobells.board.app import PagePause

    return dataclasses.replace(board, show=board.show | {"clock_page"},
                               pause=PagePause(timedelta(minutes=2), timedelta(seconds=30)))


def test_departures_stay_from_before_the_walk_until_the_train_has_gone():
    trains, board, _, state = minutely(walk=WalkTimes(train=2))
    trains.departures = [train("07:05")]
    # Each of these seconds would otherwise be on the clock page.
    assert pages(pausing(board), state, FakeScreen(), THU_0700, [49, 65, 190, 315, 365]) == [
        "clock", "departures", "departures", "departures", "clock"]


def test_departures_replace_the_bus_page_for_a_walk_to_the_bus():
    board, _, state = tracked_setup([bus_on("341", "07:09")])
    board = dataclasses.replace(pausing(board), walk=WalkTimes(bus={"*": 7}))
    assert run_once(board, state, FakeScreen(), ROUTE_TIME).page == "departures"
    assert run_once(dataclasses.replace(board, leave=("train",)), state, FakeScreen(), ROUTE_TIME).page == "route"


@pytest.mark.parametrize("departure", [train("07:03", "07:30", Status.LATE), train("07:03", status=Status.CANCELLED)])
def test_a_cancelled_or_retimed_train_does_not_hold_the_board_for_its_booked_time(departure):
    trains, board, _, state = minutely(walk=WalkTimes(train=2))
    trains.departures = [departure]
    assert run_once(pausing(board), state, FakeScreen(), ROUTE_TIME).page == "clock"


def test_a_platform_change_pauses_once_even_if_its_mark_stays():
    trains, board, _, state = minutely()
    board = pausing(board)
    trains.departures = [at_platform("1")]
    assert run_once(board, state, FakeScreen(), THU_0700).page == "departures"
    trains.departures = [at_platform("2")]
    assert pages(board, state, FakeScreen(), THU_0700, [65, 94, 95, 140]) == [
        "departures", "departures", "clock", "clock"]
    trains.departures = [at_platform("3")]
    assert run_once(board, state, FakeScreen(), THU_0700 + timedelta(seconds=215)).page == "departures"


def test_the_pause_never_hides_a_reset_code_or_setup():
    trains, board, _, state = minutely(walk=WalkTimes(train=2))
    trains.departures = [train("07:04")]
    board = pausing(board)
    setup_page = SetupView("http://twobells.local:8091/settings/setup/")
    waiting = dataclasses.replace(board, setup=setup_page, reset_code=Waiting(CODE))
    assert run_once(waiting, state, FakeScreen(), ROUTE_TIME).page == "code"
    assert run_once(dataclasses.replace(waiting, reset_code=None), state, FakeScreen(), ROUTE_TIME).page == "setup"


def test_a_hidden_platform_change_does_not_pause_the_clock():
    trains, board, _, state = minutely()
    board = dataclasses.replace(pausing(board), show=(board.show | {"clock_page"}) - {"platforms"})
    trains.departures = [at_platform("1")]
    run_once(board, state, FakeScreen(), THU_0700)
    trains.departures = [at_platform("2")]
    assert run_once(board, state, FakeScreen(), THU_0700 + timedelta(seconds=65)).page == "clock"


def test_a_failed_train_feed_stops_holding_the_clock_when_it_goes_stale():
    trains, board, _, state = minutely(walk=WalkTimes(train=8))
    trains.departures = [train("07:10")]
    board = pausing(board)
    run_once(board, state, FakeScreen(), THU_0700)
    trains.error = OSError("network down")
    assert pages(board, state, FakeScreen(), THU_0700, [190, 365]) == ["departures", "clock"]


@pytest.mark.parametrize("look", ["plain", "sign", "flap", "tft"])
def test_a_hidden_train_never_holds_the_departures_page(look):
    from twobells.board.themes import theme_named

    trains, _, board, _, state = setup()
    board = dataclasses.replace(pausing(board), theme=theme_named(look), walk=WalkTimes(train=2))
    # The first three rows have no leave time. The fourth doesn't fit.
    trains.departures = [train(f"07:0{i}", status=Status.CANCELLED) for i in (1, 2, 3)] + [at_platform("1", "07:04")]
    assert run_once(board, state, FakeScreen(), ROUTE_TIME).page == "clock"
    trains.departures[-1] = at_platform("2", "07:04")
    assert run_once(board, state, FakeScreen(), ROUTE_TIME, prime=True).page == "clock"


def test_the_walk_can_start_before_midnight_for_a_train_tomorrow():
    trains, board, _, state = minutely(walk=WalkTimes(train=4))
    trains.departures = [train("00:02")]
    board = pausing(board)
    now = at("23:56") + timedelta(seconds=5)  # clock page
    assert run_once(board, state, FakeScreen(), now, prime=True).page == "departures"
    midnight = THU_0700.replace(hour=0, second=20) + timedelta(days=1)
    assert run_once(board, state, FakeScreen(), midnight).page == "departures"
    assert run_once(board, state, FakeScreen(), midnight + timedelta(minutes=3, seconds=-10)).page == "clock"


def test_platform_keeps_todays_daylight_during_an_outage_and_ignores_bad_saved_times():
    weather, board, display, state = weather_setup()
    day = THU_0700.date().isoformat()
    weather.daylight = {day: [480, 970]}
    assert run_once(board, state, display, THU_0700).view.daylight == (480, 970)
    weather.error = OSError("offline")
    assert run_once(board, state, display, at("07:31")).view.daylight == (480, 970)
    for bad in ({day: [970, 480]}, {day: ["480", 970]}, {day: [0, 1440]}, {"yesterday": [480, 970]}, None):
        state["weather"]["daylight"] = bad
        assert run_once(board, state, display, at("07:32")).view.daylight is None


@pytest.mark.parametrize("code,effect", [(0, "clear"), (3, "cloud"), (45, "fog"), (61, "rain"), (85, "snow"),
                                         (99, "storm"), (None, None), (True, None), (100, None)])
def test_current_weather_is_independent_of_the_rain_warning_and_expires(code, effect):
    from types import SimpleNamespace

    from twobells.board.themes import theme_named

    weather, board, _, state = weather_setup()
    board = dataclasses.replace(board, theme=theme_named("sign"), weather_effects=True, lightning_flashes=True,
                                show=board.show - {"rain"})
    weather.current = SimpleNamespace(at=THU_0700, code=code)
    screen = FakeScreen()
    view = run_once(board, state, screen, THU_0700).view
    assert view.weather_effect == effect and view.rain is None and view.lightning_flashes
    weather.error = OSError("offline")
    assert run_once(board, state, screen, at("07:59")).view.weather_effect == effect
    assert run_once(board, state, screen, at("08:00")).view.weather_effect is None


@pytest.mark.parametrize("wind,gust,slant,strong", [
    (7.9, 29.9, False, False), (8, None, True, False), (19.9, 29, True, False),
    (20, None, True, True), (6, 30, False, True), (12, 34, True, True),
    (None, None, False, False), ("20", 251, False, False), (float("nan"), True, False, False),
])
def test_current_wind_controls_the_rain_angle_and_gusts_independently(wind, gust, slant, strong):
    from types import SimpleNamespace

    from twobells.board.themes import theme_named

    source, board, _, state = weather_setup()
    source.current = SimpleNamespace(at=THU_0700, code=61, wind=wind, gust=gust)
    board = dataclasses.replace(board, theme=theme_named("sign"), weather_effects=True)
    screen = FakeScreen()
    view = run_once(board, state, screen, THU_0700).view
    assert (view.weather_effect, view.slant_rain, view.strong_wind) == ("rain", slant, strong)
    source.error = OSError("offline")
    stale = run_once(board, state, screen, at("08:00")).view
    assert stale.weather_effect is None and not stale.slant_rain and not stale.strong_wind


def test_a_bus_days_ahead_stays_on_the_board_until_it_goes():
    monday = Departure("bus", "237", "Ashton", "07:15", None, Status.UNKNOWN, day=date(2026, 12, 28))
    fetched = datetime(2026, 12, 26, 19, 37)
    assert not monday.has_left(fetched, fetched)
    assert not monday.has_left(datetime(2026, 12, 28, 7, 15), fetched)
    assert monday.has_left(datetime(2026, 12, 28, 7, 16), fetched)


def test_a_bus_days_ahead_does_not_stretch_the_rain_warning():
    from twobells.board.app import _RAIN_LOOKAHEAD, _rain_until
    from twobells.core.walk import WalkTimes

    now = datetime(2026, 12, 26, 19, 37)
    _, _, board, _, _ = setup()
    board = dataclasses.replace(board, walk=WalkTimes(bus={"*": 5}))
    tomorrow = Departure("bus", "237", "Ashton", "07:15", None, Status.UNKNOWN, day=date(2026, 12, 27))
    assert _rain_until(board, [tomorrow], now) == datetime(2026, 12, 27, 7, 15)
    assert _rain_until(board, [dataclasses.replace(tomorrow, day=date(2026, 12, 28))], now) == now + _RAIN_LOOKAHEAD
