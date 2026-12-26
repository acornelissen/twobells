"""One tick of the board: fetch whatever is due, redraw only if something changed."""

from __future__ import annotations

import hashlib
import json
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Protocol, cast
from zoneinfo import ZoneInfo

from PIL.Image import Image

from ..core.budget import DailyBudget
from ..core.errors import safe_message
from ..core.model import Departure, mark_platform_changes, sane_time
from ..core.polling import PollPolicy, Window
from ..core.walk import WalkTimes, minutes_to_leave
from ..settings import show as show_items
from ..settings.resetcodes import ResetCodes, spaced
from ..sources.bods import Vehicle
from ..sources.lastbus import screen_line
from ..sources.weather import WMO_TEXT, Hour, hours_from_dicts, hours_to_dicts, rain_line
from ..timetable.route import RouteStrip, locate, where
from . import positions as row_positions
from .ahead import Ahead, Tick, show_ahead
from .panel import Panel
from .platformclock import ClockView, clock_view, render_clock
from .positions import Positions
from .render import Palette
from .route import RouteView, target
from .scroll import Frame, board_seconds
from .speaker import Speaker
from .state import (
    BIG_BOX,
    MEMORY_ONLY,
    NOT_UPDATING,
    big_box_from_dict,
    big_box_to_dict,
    departure_to_dict,
    departures_from_dicts,
    from_iso,
    to_iso,
    vehicle_to_dict,
    vehicles_from_dicts,
)
from .themes import THEMES, Theme
from .view import BoardView, CodeView, SetupView, build_view, stop_names_shown

log = logging.getLogger(__name__)


class DepartureSource(Protocol):
    name: str

    def fetch(self) -> list[Departure]: ...


class Display(Protocol):
    palette: Palette
    panel: Panel

    def show(self, image: Image) -> None: ...


class ScrollingDisplay(Display, Protocol):
    """A screen that can scroll text between redraws: it takes a Frame, and
    `scroll` moves its scrolling fields, and the split-flap look's turning
    tiles, to a time on the board's clock. `scrolling` says whether
    anything is moving."""

    @property
    def scrolling(self) -> bool: ...

    def show_frame(self, frame: Frame, seconds: float) -> None: ...

    def scroll(self, seconds: float) -> None: ...


@dataclass(frozen=True)
class SourceConfig:
    source: DepartureSource
    policy: PollPolicy
    stale_after: timedelta
    daily_budget: int | None = None
    # While the source says it is `falling_back` to a costlier one (the bus
    # timetable to TransportAPI), it is polled at this pace instead.
    fallback_policy: PollPolicy | None = None
    identity: str | None = None  # configured sources only, set by board/config.py

    def current_policy(self) -> PollPolicy:
        if self.fallback_policy is not None and getattr(self.source, "falling_back", False):
            return self.fallback_policy
        return self.policy


class RemembersBigBox(Protocol):
    """A source that remembers a box found too big for one answer, and
    when, by the board's clock (sources/bodsbus.py's BodsBusSource)."""

    big_box: tuple[tuple[float, float, float, float], datetime] | None


class VehicleSource(Protocol):
    def fetch(self) -> list[Vehicle]: ...


@dataclass(frozen=True)
class Tracker:
    """Live bus positions for the route strip page, on screens only."""

    source: VehicleSource
    routes: dict[str, RouteStrip]  # by line
    policy: PollPolicy
    stale_after: timedelta = timedelta(minutes=2)


class WeatherSource(Protocol):
    def fetch(self) -> list[Hour]: ...


@dataclass(frozen=True)
class Weather:
    """The rain warning: an hourly forecast, polled while any source's window is open."""

    source: WeatherSource
    policy: PollPolicy
    threshold: int = 50  # per cent chance of rain worth a warning
    # A forecast this old is no longer shown; it should be renewed every 30 minutes.
    max_age: timedelta = timedelta(hours=3)
    identity: str | None = None


# Without walk times, how far ahead the rain warning looks.
_RAIN_LOOKAHEAD = timedelta(minutes=60)


# A screen shows departures for 15 s, then each other page it has for 10 s:
# the bus page while there is a bus to follow, and the clock page if it is on.
_DEPARTURES_S = 15
_PAGE_S = 10


@dataclass(frozen=True)
class PagePause:
    """How long an HDMI screen keeps departures in view instead of other pages."""

    before_leave: timedelta
    after_change: timedelta


@dataclass(frozen=True)
class Board:
    title: str
    sources: list[SourceConfig]
    # E-paper refreshes are slow and wear the panel: never redraw more often than this.
    # A screen has no such limit.
    min_redraw: timedelta = timedelta(minutes=2)
    walk: WalkTimes = field(default_factory=WalkTimes)
    theme: Theme = THEMES["plain"]
    tracker: Tracker | None = None
    weather: Weather | None = None
    # The settings site's reset code, while one is waiting to be read off the board.
    reset_code: Callable[[], CodeView | None] | None = None
    # Until the board is set up: where to do it, shown instead of departures
    # (a waiting reset code still comes first, for claiming the settings site).
    setup: SetupView | None = None
    # Where each shown train and bus is, for a screen's rows; e-paper never asks.
    positions: Positions | None = None
    # What the board shows of what it can leave out ([board] show, settings/show.py):
    # by default all of it but the clock page. E-paper leaves out what only a
    # screen draws, whatever this says. The positions and the forecast are
    # asked for only while it shows what they are for (run_once).
    show: frozenset[str] = field(default_factory=lambda: show_items.default("board"))
    # The quiet hours ([dashboard] quiet_windows), when a screen's speaker
    # says nothing; read only while it is on.
    quiet: tuple[Window, ...] = ()
    # Whether a screen scrolls text too long for its space (the scrolling
    # setting); off, it cuts it short with "…", as e-paper always does.
    scrolling: bool = True
    # The modes it shows, a section each, in order ([board] modes,
    # settings/modes.py); each has a source in `sources`.
    modes: tuple[str, ...] = ("train", "bus")
    # The modes it says when to leave for ([board] leave_modes,
    # settings/modes.py); None for every one.
    leave: tuple[str, ...] | None = None
    pause: PagePause | None = None
    empty_state: str = "platform"
    weather_effects: bool = False
    lightning_flashes: bool = False


def reset_code_page(folder: Path, timezone: str) -> Callable[[], CodeView | None]:
    """Asks the settings site's handover in `folder` for a code to show,
    giving its expiry in the board's own time zone."""
    codes, zone = ResetCodes(folder), ZoneInfo(timezone)

    def page() -> CodeView | None:
        pending = codes.pending(time.time())
        if pending is None:
            return None
        until = datetime.fromtimestamp(pending.expires, zone)
        return CodeView(spaced(pending.code), until.strftime("%H:%M"), pending.expires)

    return page


@dataclass
class Started:
    """What a board has done since it started: a running screen, from its own
    start (run_loop); the e-paper timer, from the Pi's (board/sinceboot.py).
    `fetched` is the sources fetched since, whose saved departures until
    then aren't to be trusted (_untrusted); `tried`, those given their one
    fetch for the start outside their windows (_start_fetch)."""

    fetched: set[str] = field(default_factory=set)
    tried: set[str] = field(default_factory=set)


@dataclass(frozen=True)
class RunResult:
    view: BoardView
    rendered: bool
    route: RouteView | None = None
    page: str = "departures"


def _poll(config: SourceConfig, state: dict, now: datetime, prime: bool = False,
          save: Callable[[dict], bool] | None = None, free: bool = False) -> bool:
    """Fetch if due, saying whether a fetch succeeded. `prime` fetches
    regardless of windows; the budget still applies. With `save`, a fetch
    that costs some of a daily budget has the state saved as spent before
    it is made, and isn't made if that fails. A fetch charged nothing of a
    budget is made through the source's fetch_free, which can't spend any
    (the bus timetable's never falls back to TransportAPI), so a timetable
    that has gone unusable since `cost` was read fails until the next
    check, which is charged. `free` (a start's fetch, _start_fetch) may
    cost nothing at all: one that would is not made."""
    name = config.source.name
    entry = state.setdefault("sources", {}).setdefault(name, {})
    if not prime and not config.current_policy().is_due(now, _saved_time(entry, "last_attempt")):
        # Not checked because the fallback is waiting for its own windows: say why.
        if config.fallback_policy is not None and getattr(config.source, "falling_back", False):
            idle = getattr(config.source, "idle_note", None)
            note = idle() if idle else None
            if note:
                entry["note"] = safe_message(note)
        return False

    # A fetch that costs nothing (the bus timetable) has nothing to spend or to save as spent.
    cost = getattr(config.source, "cost", 1) if config.daily_budget is not None else 0
    fetch = config.source.fetch
    if config.daily_budget is not None and cost == 0:
        fetch = getattr(config.source, "fetch_free", None) or (None if free else config.source.fetch)
    if fetch is None or (free and cost != 0):
        log.debug("%s: not fetched for the start, as it would cost some of its daily budget", name)
        return False
    if config.daily_budget is not None and cost != 0:
        budgets = state.setdefault("budgets", {})
        budget = DailyBudget.from_dict(budgets.get(name), config.daily_budget)
        if not budget.try_spend(now.date(), cost):
            # Warned of once, as the last of it was spent (below), not at every check refused since.
            log.debug("%s: daily budget of %d spent, skipping", name, config.daily_budget)
            return False
        before = budgets.get(name)
        budgets[name] = budget.to_dict()
        entry["last_attempt"] = to_iso(now)
        # Saved as spent before it is: on a full or read-only SD card the
        # e-paper timer, which reads the state afresh each run, would forget
        # the spend and spend it again every minute.
        if save is not None and not save(state):
            if before is None:
                del budgets[name]
            else:
                budgets[name] = before
            log.warning("%s: not fetched, as the state can't be saved with the daily budget spent", name)
            return False
        if budget.remaining(now.date()) < cost:
            log.warning("%s: daily budget of %d spent; no more fetches until tomorrow", name, config.daily_budget)

    entry["last_attempt"] = to_iso(now)
    try:
        departures = fetch()
    except Exception as error:  # noqa: BLE001 - keep showing last good data on any failure
        # The settings site shows the last error; neither it nor the log may carry a key.
        message = safe_message(error)
        log.warning("%s: fetch failed: %s", name, message)
        entry["last_error"] = {"at": to_iso(now), "message": message}
        return False
    # A train whose platform isn't the one the last fetch gave says so.
    departures = mark_platform_changes(_departures(state, name, now), departures)
    entry["departures"] = [departure_to_dict(d) for d in departures]
    entry["last_success"] = to_iso(now)
    entry.pop("last_error", None)
    entry.pop(NOT_UPDATING, None)
    # A source that got there the long way round (the bus timetable's fallback)
    # says so, for the settings site.
    note = getattr(config.source, "note", None)
    if note:
        entry["note"] = safe_message(note)
    else:
        entry.pop("note", None)
    return True


def _saved_time(entry: dict, key: str) -> datetime | None:
    """A time saved in the state, or None if there is none. One that isn't a
    time by the board's clock (local, with no offset), from a hand-edited or
    corrupt state.json, would stop the board when compared with it, as would
    one that can't be real (year 9999: sane_time) when a day is added: it
    reads as missing, and is dropped with a warning, so it is warned of only
    once."""
    value = entry.get(key)
    try:
        moment = from_iso(value)
    except (TypeError, ValueError):
        moment = None
    else:
        if moment is None or (moment.tzinfo is None and sane_time(moment)):
            return moment
    log.warning("Ignoring a saved %s that isn't a time by the board's clock: %r", key, value)
    del entry[key]
    return None


def _fresh(config: SourceConfig, fetched: datetime | None, now: datetime) -> bool:
    """Whether data from `fetched` is recent enough to trust. Data from after
    now (the clock went back, as when summer time ends) can't say how old it
    is, so it doesn't count (PollPolicy.is_due fetches again then, too)."""
    return fetched is not None and fetched <= now and now - fetched <= config.stale_after


def _is_stale(config: SourceConfig, entry: dict, now: datetime, untrusted: bool = False) -> bool:
    """Whether a source's section says "not updating". In its windows: when
    what it has is older than stale_after, or is `untrusted` (_untrusted).
    Outside them it isn't trying, so it shows what it last knew unmarked,
    unless the mark was showing as the window closed: that stays until a
    fetch succeeds, as nothing has come since. It is saved with the
    last_success it was made against (none, if nothing ever came), so a
    success by any version of the board, one from before the mark included,
    ends it; this one's _poll also clears it. A source that never asks
    anything (no rail key yet) is never marked, nor keeps one left by the
    source it stands in for."""
    if not getattr(config.source, "fetches", True):
        entry.pop(NOT_UPDATING, None)
        return False
    if not config.policy.is_active(now):
        mark = entry.get(NOT_UPDATING)
        return untrusted or (isinstance(mark, dict) and mark.get("last_success") == entry.get("last_success"))
    stale = untrusted or not _fresh(config, _saved_time(entry, "last_success"), now)
    if stale:
        entry[NOT_UPDATING] = {"last_success": entry.get("last_success")}
    else:
        entry.pop(NOT_UPDATING, None)
    return stale


def _untrusted(config: SourceConfig, started: Started | None) -> bool:
    """Whether a board hasn't yet fetched this source since it started
    (Started), so what it saved isn't to be trusted, however recent the
    clock makes it: a Pi with no clock battery can start with its clock near
    when it last saved. A source that never asks anything (no rail key yet)
    has nothing that can be out of date."""
    if started is None or not getattr(config.source, "fetches", True):
        return False
    return config.source.name not in started.fetched


def _start_fetch(config: SourceConfig, state: dict, now: datetime, started: Started | None) -> bool:
    """Whether a source not yet fetched since the board started (_untrusted)
    is fetched now though its windows are shut, so a start at night (an
    update, a power cut) doesn't leave it marked until they open. Once for
    each start, worked or not; only when it costs none of a daily budget,
    which is for the windows (TransportAPI's: the bus timetable costs
    nothing); and never within an interval of its last try, saved in the
    state, so a screen systemd restarts over and over doesn't ask each
    time. In its windows it is fetched as it is due, as ever."""
    name = config.source.name
    if not _untrusted(config, started) or started is None or name in started.tried:
        return False
    policy = config.current_policy()
    if policy.is_active(now):
        return False
    if config.daily_budget is not None and getattr(config.source, "cost", 1) != 0:
        return False
    entry = state.setdefault("sources", {}).setdefault(name, {})
    return policy.waited(now, _saved_time(entry, "last_attempt"))


def _departures(state: dict, name: str, now: datetime) -> list[Departure]:
    """What was last fetched, less anything that has left since. Clock times
    alone can't tell this morning from tonight, so each is dated by its fetch."""
    entry = state.get("sources", {}).get(name, {})
    fetched = _saved_time(entry, "last_success")
    if fetched is None:
        return []
    departures = departures_from_dicts(entry.get("departures", []))
    return [d for d in departures if not d.has_left(now, fetched)]


def _keep_messages(config: SourceConfig, state: dict, before: str | None) -> None:
    """A source with messages (Darwin's disruption notices) has them saved beside
    the departures from the same fetch, once that fetch has succeeded."""
    messages = getattr(config.source, "messages", None)
    entry = state.get("sources", {}).get(config.source.name, {})
    if messages is None or entry.get("last_success") in (None, before):
        return
    entry["messages"] = [m for m in messages if isinstance(m, str)]


def _notices(board: Board, state: dict, now: datetime, started: Started | None = None) -> list[str]:
    """Messages from fetches that are still fresh. They age out with the feed:
    once its data is older than stale_after, a notice may no longer be true,
    and a morning's disruption must not still be showing in the evening.
    Nor do they show from a source a board hasn't fetched since it started
    (_untrusted)."""
    notices = []
    for config in board.sources:
        entry = state.get("sources", {}).get(config.source.name, {})
        if not _fresh(config, _saved_time(entry, "last_success"), now) or _untrusted(config, started):
            continue
        messages = entry.get("messages")
        if isinstance(messages, list):
            notices.extend(m for m in messages if isinstance(m, str) and m)
    return notices


def _poll_weather(weather: Weather, state: dict, now: datetime) -> None:
    entry = state.get("weather")
    if not isinstance(entry, dict):
        entry = state["weather"] = {}
    if weather.identity is not None and entry.get("identity") != weather.identity:
        entry.clear()
        entry["identity"] = weather.identity
    if not weather.policy.is_due(now, _saved_time(entry, "last_attempt")):
        return
    entry["last_attempt"] = to_iso(now)
    try:
        hours = weather.source.fetch()
    except Exception as error:  # noqa: BLE001 - keep the last forecast until it is too old
        log.warning("weather: fetch failed: %s", error)
        return
    entry["hours"] = hours_to_dicts(hours)
    entry["daylight"] = getattr(weather.source, "daylight", {})
    current = getattr(weather.source, "current", None)
    entry["observed"] = to_iso(current.at) if current else None
    entry["code"] = current.code if current else None
    entry["wind"] = getattr(current, "wind", None)
    entry["gust"] = getattr(current, "gust", None)
    entry["last_success"] = to_iso(now)


def _effect(state: dict, now: datetime) -> str | None:
    """Stop showing current conditions after two missed half-hourly polls."""
    entry = state.get("weather")
    if not isinstance(entry, dict):
        return None
    observed = _saved_time(entry, "observed")
    if observed is None or not timedelta() <= now - observed < timedelta(hours=1):
        return None
    code = entry.get("code")
    if type(code) is not int or code not in WMO_TEXT:
        return None
    if code <= 1:
        return "clear"
    if code <= 3:
        return "cloud"
    if code in (45, 48):
        return "fog"
    if code in (71, 73, 75, 77, 85, 86):
        return "snow"
    return "storm" if code >= 95 else "rain"


def _wind(entry: dict) -> tuple[bool, bool]:
    """Classify current mph readings, including those restored from disk."""
    def mph(key: str) -> float:
        value = entry.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return 0
        return value if 0 <= value <= 250 else 0

    speed = mph("wind")
    return speed >= 8, speed >= 20 or mph("gust") >= 30


def _daylight(board: Board, state: dict, now: datetime) -> tuple[int, int] | None:
    """Use today's local sunrise and sunset even if a later forecast failed."""
    entry = state.get("weather")
    if board.weather is None or not isinstance(entry, dict) or ("rain" not in board.show and not board.weather_effects):
        return None
    days = entry.get("daylight")
    pair = days.get(now.date().isoformat()) if isinstance(days, dict) else None
    if (isinstance(pair, list) and len(pair) == 2 and all(type(n) is int for n in pair)
            and 0 <= pair[0] < pair[1] < 1440):
        return pair[0], pair[1]
    return None


def _rain_until(board: Board, departures: list[Departure], now: datetime) -> datetime:
    """When you would reach the next train or bus you can still catch: its
    leave time plus the walk, which is when it goes. Without walk times, or
    with nothing to catch in the next 12 hours, the next hour."""
    hhmm = now.strftime("%H:%M")
    reachable = []
    for dep in departures:
        left = minutes_to_leave(dep, board.walk, hhmm, now.date())
        if left is not None and left >= 0 and not dep.is_far(hhmm, now.date()):
            reachable.append((left, dep))
    if not reachable:
        return now + _RAIN_LOOKAHEAD
    _, dep = min(reachable, key=lambda pair: pair[0])
    return now.replace(second=0, microsecond=0) + timedelta(minutes=dep.minutes_until(hhmm, now.date()))


def _rain(board: Board, state: dict, departures: list[Departure], now: datetime, live: bool) -> str | None:
    weather = board.weather
    entry = state.get("weather")
    if weather is None or not isinstance(entry, dict):
        return None
    fetched = _saved_time(entry, "last_success")
    if fetched is None or now - fetched > weather.max_age:
        return None
    upcoming = [d for d in departures if not d.is_gone(now.strftime("%H:%M"), now.date())]
    until = _rain_until(board, upcoming, now)
    return rain_line(hours_from_dicts(entry.get("hours")), now, until, weather.threshold, live)


def _poll_vehicles(tracker: Tracker, state: dict, now: datetime) -> None:
    entry = state.setdefault("vehicles", {})
    if not tracker.policy.is_due(now, _saved_time(entry, "last_attempt")):
        return
    entry["last_attempt"] = to_iso(now)
    try:
        vehicles = tracker.source.fetch()
    except Exception as error:  # noqa: BLE001 - the page says positions have stopped
        message = safe_message(error)
        log.warning("vehicles: fetch failed: %s", message)
        entry["last_error"] = {"at": to_iso(now), "message": message}
        return
    entry["items"] = [vehicle_to_dict(v) for v in vehicles]
    entry["last_success"] = to_iso(now)
    entry.pop("last_error", None)


def _route_view(board: Board, state: dict, view: BoardView, now: datetime, clock: str | None) -> RouteView | None:
    """The page for the next bus you can catch that has a route strip, if any."""
    tracker = board.tracker
    if tracker is None or "bus" not in board.modes or not tracker.policy.is_active(now):
        return None
    hhmm = now.strftime("%H:%M")
    upcoming = [d for d in _departures(state, "bus", now) if not d.is_gone(hhmm, now.date())]

    def catchable(dep: Departure) -> bool:
        strip = tracker.routes.get(dep.service)
        if strip is None or strip.stop != dep.stop or dep.is_far(hhmm, now.date()):
            return False  # a bus on the road now isn't one that leaves days ahead
        left = minutes_to_leave(dep, board.walk, hhmm, now.date())
        return left is None or left >= 0

    chosen = next((d for d in upcoming if catchable(d)), None)
    if chosen is None:
        return None
    row = view.section("bus").rows[upcoming.index(chosen)]
    strip = tracker.routes[chosen.service]
    entry = state.get("vehicles", {})
    last_success = _saved_time(entry, "last_success")
    stale = last_success is None or now - last_success > tracker.stale_after
    vehicles = [] if stale else vehicles_from_dicts(entry.get("items", []))
    bus_at = None if stale else locate(strip, vehicles, target(upcoming, chosen))
    names = tuple(s.name for s in strip.stops)
    return RouteView(
        title=f"{chosen.service} to {chosen.destination}",
        due=row.right,
        leave=row.leave,
        stops=names,
        bus_at=bus_at,
        where=where(names, bus_at, stale),
        clock=clock,
        scroll=board.scrolling,
    )


def _labels(board: Board) -> dict[str, tuple[str, str]]:
    """A section's own heading and empty words, by mode, where its source
    has them: London's metro is "Underground", "DLR" and the like."""
    found = {}
    for config in board.sources:
        label, empty = getattr(config.source, "label", None), getattr(config.source, "empty", None)
        if isinstance(label, str) and isinstance(empty, str):
            found[config.source.name] = (label, empty)
    return found


def _stop_names(board: Board) -> dict[str, str]:
    """What a screen's bus rows call your stops, by label, from the bus
    source's timetable (sources/bodsbus.py); none when it has none to give,
    and the rows show their labels."""
    for config in board.sources:
        names = getattr(config.source, "stop_names", None)
        if names is None:
            continue
        try:
            return stop_names_shown(names())
        except Exception as error:  # noqa: BLE001 - a name is never worth the board
            log.debug("bus stop names not shown: %s", safe_message(error))
            return {}
    return {}


def _last_bus(board: Board, now: datetime) -> str | None:
    """"Last bus 23:05" for a screen in the hour before the last bus of all
    goes, from the bus source's timetable (sources/bodsbus.py); None
    otherwise, and from a source without one."""
    for config in board.sources:
        find = getattr(config.source, "last_buses", None)
        if find is None:
            continue
        try:
            return screen_line(find(now), now.replace(tzinfo=None))
        except Exception as error:  # noqa: BLE001 - the last bus is never worth the board
            log.debug("last bus not shown: %s", safe_message(error))
            return None
    return None


def _hold_departures(board: Board, state: dict, departures: dict[str, list[Departure]],
                     view: BoardView, panel: Panel, now: datetime) -> bool:
    """Pause the page cycle, never the checks or the countdowns. A change
    stays marked on the train until it leaves, so time each new platform
    once. Keep only the current trains, in memory like their positions."""
    pause = board.pause
    if pause is None:
        return False
    limits = board.theme.row_limits(view, panel)
    minute = now.replace(second=0, microsecond=0)
    hold = False
    for section in view.sections:
        mode = section.mode
        rows = [d for d in departures[mode] if not d.is_gone(view.updated, now.date())]
        if mode == "train" and "platforms" in board.show:
            entry = state.setdefault(MEMORY_ONLY, {}).setdefault("train", {})
            earlier = entry.get("changes", {})
            changes = {}
            for index, dep in enumerate(rows):
                if not section.rows[index].platform_changed:
                    continue
                key = dep.service, dep.destination, dep.scheduled, dep.platform
                changes[key] = earlier.get(key, now)
                recent = timedelta(0) <= now - changes[key] < pause.after_change
                if index < limits[mode] and not section.stale and recent:
                    hold = True
            entry["changes"] = changes
        if section.stale or (board.leave is not None and mode not in board.leave):
            continue
        for dep in rows[:limits[mode]]:
            left = minutes_to_leave(dep, board.walk, view.updated, now.date())
            if left is None or not dep.can_be_next(minute, minute):
                continue
            until = timedelta(minutes=left)
            if minute + until - now <= pause.before_leave:
                hold = True
    return hold


def _screen_page(seconds: int, route: bool, clock: bool) -> str:
    """Which page a screen shows `seconds` into the hour: the departures for
    _DEPARTURES_S, then the bus page and the clock page, those it has, for
    _PAGE_S each, and round again."""
    pages = [("departures", _DEPARTURES_S)]
    pages += [(page, _PAGE_S) for page, on in (("route", route), ("clock", clock)) if on]
    at = seconds % sum(length for _, length in pages)
    for page, length in pages:
        if at < length:
            return page
        at -= length
    return "departures"


def _render_key(shown: BoardView | RouteView | CodeView | SetupView | ClockView, theme: Theme,
                display: Display) -> str:
    """What is on the panel: the words, and how they are drawn. A new look, accent
    or rotation has to reach e-paper even when the words have not changed."""
    # The display classes keep their rotation private; a public `rotate` wins if there is one.
    rotate = getattr(display, "rotate", getattr(display, "_rotate", 0))
    if display.panel.epaper and isinstance(shown, BoardView):
        # Compare only what fits, holding the update time constant. A change
        # below the last visible row needn't put the panel through a refresh.
        image = theme.render(replace(shown, updated="00:00"), display.palette, display.panel)
        signature = hashlib.sha256(image.tobytes()).hexdigest()
    else:
        signature = shown.signature()
    parts = [signature, theme.name, str(theme.text_size), repr(display.panel), repr(display.palette), rotate]
    return hashlib.sha256(json.dumps(parts, default=str).encode()).hexdigest()


def run_once(
    board: Board, state: dict, display: Display, now: datetime, prime: bool = False,
    save: Callable[[dict], bool] | None = None, started: Started | None = None,
) -> RunResult:
    """One tick. `save` writes the state, saying whether it could: given, a
    source with a daily budget is saved as spent before it fetches (_poll).
    `started`, from a running board or the e-paper timer on a Pi, is what
    it has done since it started (Started), added to as it goes: until a
    source is fetched since, its saved departures are marked not updating,
    and its notices left out (_untrusted); outside its windows it has one
    fetch for the start (_start_fetch)."""
    result, frame, drawn = _make(board, state, display, now, prime, save, started)
    if frame is not None:
        _present(display, frame, now)
        state["last_render"] = drawn
    return result


def give_big_box(board: Board, state: dict) -> None:
    """Gives each source that remembers a box found too big for one answer
    (sources/bodsbus.py's BodsBusSource.big_box) the one its entry in the
    state keeps, or none if that isn't of the shape (board/state.py's
    big_box_from_dict). For the e-paper timer, a new process each run
    (cli/run.py), with take_big_box after it; a running screen's sources
    keep their own in memory, and are given nothing."""
    for config in board.sources:
        if hasattr(config.source, "big_box"):
            entry = state.get("sources", {}).get(config.source.name)
            matches = isinstance(entry, dict) and entry.get("identity") == config.identity
            found = big_box_from_dict(entry.get(BIG_BOX)) if matches else None
            cast(RemembersBigBox, config.source).big_box = found


def take_big_box(board: Board, state: dict) -> None:
    """Saves in each such source's entry the box it now remembers (give_big_box), or none."""
    for config in board.sources:
        if not hasattr(config.source, "big_box"):
            continue
        found = cast(RemembersBigBox, config.source).big_box
        if found is not None:
            state.setdefault("sources", {}).setdefault(config.source.name, {})[BIG_BOX] = big_box_to_dict(*found)
        elif isinstance(entry := state.get("sources", {}).get(config.source.name), dict):
            entry.pop(BIG_BOX, None)


def _check_sources(board: Board, state: dict, started: Started | None) -> bool:
    """Forget removed or changed sources before any fetch saves the state,
    keeping spent budgets. Say whether to bypass the e-paper redraw gap.
    Older versions saved no identity so their rows cannot be verified."""
    identities = {c.source.name: c.identity for c in board.sources}
    if not any(identities.values()):
        return False  # no configured sources
    entries = state.setdefault("sources", {})
    changed = set(entries) - identities.keys()
    for name, identity in identities.items():
        if identity is not None and entries.get(name, {}).get("identity") != identity:
            changed.add(name)
    for name in changed:
        if name in identities:
            entries[name] = {"identity": identities[name]}
        else:
            del entries[name]
        state.get(MEMORY_ONLY, {}).pop(name, None)
        if name == "bus":
            state.pop("vehicles", None)
        if started is not None:
            started.fetched.discard(name)
            started.tried.discard(name)
    return bool(changed)


def _make(board: Board, state: dict, display: Display, now: datetime, prime: bool,
          save: Callable[[dict], bool] | None = None,
          started: Started | None = None) -> tuple[RunResult, Frame | None, dict | None]:
    """run_once's work but for showing it: fetch whatever is due, and draw the
    board if it has changed. Gives what it found, the Frame to show (None
    if nothing changed) and what to save as the last redraw once it is
    shown. It reads the display's panel, palette and rotation, and never
    draws on it, so it can run off the screen's thread (board/ahead.py)."""
    # A screen can redraw every second, so it gets a running clock and countdowns.
    live = not display.panel.epaper
    sources_changed = _check_sources(board, state, started)
    fetched = set()
    for config in board.sources:
        before = state.get("sources", {}).get(config.source.name, {}).get("last_success")
        once = _start_fetch(config, state, now, started)
        if once and started is not None:
            started.tried.add(config.source.name)
        if _poll(config, state, now, prime or once, save, free=once and not prime):
            fetched.add(config.source.name)
        _keep_messages(config, state, before)
    if started is not None:
        started.fetched |= fetched
    # What the board doesn't show isn't asked for: the bus page's positions,
    # the rows' strips (where each is) and the forecast (the rain warning).
    if "bus_page" not in board.show:
        state.pop("vehicles", None)  # nor said to be, on the settings site
    elif live and board.tracker is not None:
        _poll_vehicles(board.tracker, state, now)
    strips = None
    if live and board.positions is not None and "where" in board.show:
        row_positions.poll(board.positions, board.sources, state, now, fetched)
        strips = row_positions.strips(board.positions, board.sources, state, now)
    effects = board.weather_effects and live and board.theme.name == "sign" and board.weather is not None
    if board.weather is not None and ("rain" in board.show or effects):
        _poll_weather(board.weather, state, now)
    entries = state.get("sources", {})
    stale = {
        c.source.name for c in board.sources
        if _is_stale(c, entries.get(c.source.name, {}), now, _untrusted(c, started))
    }
    departures = {mode: _departures(state, mode, now) for mode in board.modes}
    effect = _effect(state, now) if effects else None
    slant_rain, strong_wind = _wind(state["weather"]) if effect else (False, False)
    view = build_view(
        title=board.title,
        departures=departures,
        now=now.strftime("%H:%M"),
        today=now.date(),
        stale=stale,
        walk=board.walk,
        wording=board.theme.wording,
        clock=now.strftime("%H:%M:%S") if live else None,
        notices=_notices(board, state, now, started),
        rain=_rain(board, state, [d for found in departures.values() for d in found], now, live),
        strips=strips,
        # Only a screen wide enough draws them; e-paper never asks.
        stop_names=_stop_names(board) if live else None,
        last_bus=_last_bus(board, now) if live and "last_bus" in board.show else None,
        show=board.show,
        scroll=board.scrolling,
        labels=_labels(board),
        empty_state=board.empty_state,
        daylight=_daylight(board, state, now),
        lightning_flashes=effects and board.lightning_flashes,
        weather_effect=effect,
        slant_rain=slant_rain,
        strong_wind=strong_wind,
        leave=board.leave,
    )

    code = _reset_code(board)
    departures_page = code is None and board.setup is None
    hold = live and _hold_departures(board, state, departures, view, display.panel, now)
    route = (_route_view(board, state, view, now, view.clock)
             if live and departures_page and "bus_page" in board.show else None)
    clock = live and departures_page and "clock_page" in board.show
    page = "departures"
    if live and not hold:
        page = _screen_page(now.minute * 60 + now.second, route is not None, clock)
    shown: BoardView | RouteView | CodeView | SetupView | ClockView
    if code is not None:
        page, shown = "code", code
    elif board.setup is not None:
        page, shown = "setup", board.setup
    elif page == "route" and route is not None:
        shown = route
    elif page == "clock":
        shown = clock_view(now)
    else:
        page, shown = "departures", view

    last = state.get("last_render", {})
    last_at = _saved_time(last, "at")
    key = _render_key(shown, board.theme, display)
    changed = key != last.get("signature")
    # Someone is waiting at the settings site for the code, or has just used
    # it, or has just set the board up: on and off the panel straight away,
    # whatever min_redraw says.
    # Replace a wrong station promptly too, but still compare the pixels:
    # an unwritable card may give us the old sources on every run.
    urgent = sources_changed or page == "code" or last.get("page") in ("code", "setup")
    # A last redraw in the future means the clock went back (summer time ending): not too soon.
    too_soon = (not live and not urgent and last_at is not None
                and timedelta(0) <= now - last_at < board.min_redraw)

    if changed and not too_soon:
        frame = _draw(board.theme, page, shown, display, live)
        drawn = {"signature": key, "at": to_iso(now), "page": page}
        return RunResult(view, rendered=True, route=route, page=page), frame, drawn
    return RunResult(view, rendered=False, route=route, page=page), None, None


def _draw(theme: Theme, page: str, shown, display: Display, live: bool) -> Frame:
    """`shown` drawn for the display. A screen's departures and route pages
    come as a Frame, with any text too long for its space scrolling; any
    other page is a still image. The clock page is the same in every look."""
    if live and page in ("departures", "route"):
        draw_frame = theme.frame if page == "departures" else theme.route_frame
        return draw_frame(shown, display.palette, display.panel)
    draw = {"code": theme.render_code, "route": theme.render_route,
            "setup": theme.render_setup, "clock": render_clock}.get(page, theme.render)
    return Frame(draw(shown, display.palette, display.panel))


def _present(display: Display, frame: Frame, now: datetime) -> None:
    """Put `frame` on the display: as a Frame, its text scrolling from the
    board's clock, for a display that can scroll it; any other display
    gets the still image."""
    show_frame = getattr(display, "show_frame", None)
    if show_frame is not None:
        show_frame(frame, board_seconds(now))
    else:
        display.show(frame.image)


def _reset_code(board: Board) -> CodeView | None:
    """The reset code page, if a code is waiting. A fault reading it must not
    stop the departures."""
    if board.reset_code is None:
        return None
    try:
        return board.reset_code()
    except Exception as error:  # noqa: BLE001 - the board goes on without the code
        log.warning("Can't check for a settings reset code: %s", type(error).__name__)
        return None


_SAVE_EVERY = timedelta(minutes=5)


def _fetched(state: dict) -> str:
    """The part of the state worth keeping: not the last redraw, nor bus positions
    or row strips, which change every poll and are useless a few minutes later
    (row strips are never saved at all: see StateStore.save)."""
    kept = {k: v for k, v in state.items() if k not in ("last_render", "vehicles", MEMORY_ONLY)}
    return json.dumps(kept, sort_keys=True)


class _Saves:
    """Writes the state when what was fetched changes: a screen redraws every
    second, and writing the SD card that often would wear it out. Also every
    few minutes, so the settings site's status (last redraw, bus positions)
    doesn't go stale while nothing new is fetched.

    A full or read-only SD card never stops the board: it is warned of once,
    not every tick, and a save is tried again when what was fetched next
    changes, or in _SAVE_EVERY."""

    def __init__(self, store) -> None:
        self._store = store
        self._saved: str | None = None
        self._at: datetime | None = None
        self._failing = False

    def tick(self, state: dict, now: datetime) -> None:
        if self._store is None:
            return
        overdue = self._at is None or not timedelta(0) <= now - self._at < _SAVE_EVERY
        if _fetched(state) != self._saved or overdue:
            self.write(state, now)

    def write(self, state: dict, now: datetime | None = None) -> bool:
        """Writes the state now, saying whether it could."""
        if self._store is None:
            return True
        try:
            self._store.save(state)
        except OSError as error:
            if not self._failing:
                log.warning("Can't save the board's state; it carries on, and tries again later: %s", error)
            self._failing = True
        else:
            if self._failing:
                log.info("The board's state saves again")
            self._failing = False
        self._saved = _fetched(state)
        if now is not None:
            self._at = now
        return not self._failing


def run_loop(
    board: Board,
    state: dict,
    display: Display,
    clock,
    tick_seconds: float,
    ticks: int | None = None,
    sleep=None,
    on_tick=None,
    store=None,
    prime: bool = False,
    reload: Callable[[], Board | None] | None = None,
    frame_seconds: float | None = None,
    wall: Callable[[], float] = time.time,
    speaker: Speaker | None = None,
) -> None:
    """Tick forever (or `ticks` times). A clock with `advance()` is simulated.
    With `prime`, the first tick fetches every source so the board starts filled.
    State is written only when what was fetched changes (_Saves), and before
    a source with a daily budget fetches (_poll). `reload`, if
    given, is asked each tick for a new Board when the settings have changed.

    With `frame_seconds`, a display that can scroll text (or turn tiles
    over, in the split-flap look) gets a frame that often between ticks
    while anything moves, and each tick's board is made a tick ahead on a
    thread of its own, so the frames never wait for it (board/ahead.py).
    Fetching, stale checks and saving keep to the tick either way.

    With a `speaker`, a screen says station announcements each tick, while
    the board shows them (_announce)."""
    sleep = sleep or time.sleep
    saves = _Saves(store)
    # What it saved before this start counts as not updating until fetched
    # afresh (_untrusted); outside its windows, each source is tried once (_start_fetch).
    started = Started()
    if not display.panel.epaper:
        # A screen starts blank: what the last run drew isn't on it, whatever
        # the state says. E-paper keeps its image, so it skips an unchanged one.
        state.pop("last_render", None)

    def current_board() -> Board:
        new = reload() if reload is not None else None
        if new is None:
            return board
        if speaker is not None:
            old_train = next((c.identity for c in board.sources if c.source.name == "train"), None)
            new_train = next((c.identity for c in new.sources if c.source.name == "train"), None)
            if old_train != new_train or "announce_speaker" in board.show - new.show:
                speaker.discard_waiting(reset=True)
        return new

    if frame_seconds and hasattr(display, "scroll") and round(tick_seconds / frame_seconds) >= 2:

        def make(now: datetime, first: bool) -> Tick:
            # On the worker's thread, which owns the board, the state, the store and the speaker until it stops.
            nonlocal board
            began = time.perf_counter()
            board = current_board()
            result, frame, drawn = _make(board, state, display, now, first, saves.write, started)
            if drawn is not None:
                state["last_render"] = drawn  # before it is shown: see below for a fault showing it
            if speaker is not None:
                _announce(board, state, display, speaker, now, result.view)
            saves.tick(state, now)
            return Tick(now, result, frame, time.perf_counter() - began)

        ahead = Ahead(make)
        try:
            show_ahead(cast(ScrollingDisplay, display), ahead, clock, tick_seconds, frame_seconds, sleep, wall,
                       ticks, on_tick, prime)
        except Exception:
            ahead.stop()  # the state is this thread's again
            # The board last made may never have reached the screen: the next start draws afresh.
            # Keep what was fetched, so a fault doesn't cost a refetch on restart.
            state.pop("last_render", None)
            saves.write(state)  # a card that can't be written mustn't hide the fault
            raise
        finally:
            ahead.stop()
        return

    count = 0
    while ticks is None or count < ticks:
        board = current_board()
        now = clock()
        try:
            result = run_once(board, state, display, now, prime=prime and count == 0, save=saves.write,
                              started=started)
        except Exception:
            # Keep what was fetched, so a display fault doesn't cost a refetch on restart.
            saves.write(state)  # a card that can't be written mustn't hide the fault
            raise
        if speaker is not None:
            _announce(board, state, display, speaker, now, result.view)
        saves.tick(state, now)
        if on_tick is not None:
            on_tick(now, result)
        sleep(tick_seconds)
        if hasattr(clock, "advance"):
            clock.advance()
        count += 1


def _quiet(board: Board, now: datetime) -> bool:
    """Whether a screen's speaker keeps quiet: outside the train windows,
    when the board doesn't check for trains, or in the quiet hours."""
    trains = [config for config in board.sources if config.source.name == "train"]
    if not any(config.current_policy().is_active(now) for config in trains):
        return True
    holidays = trains[0].policy.holidays
    return any(window.contains(now, holidays) for window in board.quiet)


def _announce(board: Board, state: dict, display: Display, speaker: Speaker, now: datetime,
              view: BoardView) -> None:
    """Station announcements through a screen's speaker (board/speaker.py),
    while [board] show has them and the departures are up. Queued, never
    waited for, so the frame loop keeps its time."""
    if display.panel.epaper or board.setup is not None or "announce_speaker" not in board.show:
        return
    quiet = _quiet(board, now) or "train" not in board.modes or view.section("train").stale
    speaker.tick(_departures(state, "train", now), now, quiet)
