"""Where each shown train and bus is, for a screen's rows. E-paper never asks.

Buses: the bus source's live board (sources/bodsbus.py), as the dashboard's
rows say it ("3 stops away", "At your stop"). The board's own departures fetch
brings one; between those it is asked for again every BUS_EVERY, while the bus
windows are open.

Trains: Darwin's service details for the first few trains, asked for by the
board itself, during the train windows, with the dashboard's rules
(sources.darwin.TrainDetails: each train at most once a minute, six hours off
after a refused key). After any failure nothing more is asked for a minute,
as the screen ticks every second.

A local dashboard or the Pi fetch service can share a private train report
file. The screen reads it without joining Kafka or needing the subscription.

The pollers keep their state in memory only, under state["strips"], which is never
saved (board/state.py): it changes every few seconds, and the SD card would
wear. A strip older than MAX_AGE is dropped rather than shown stale; a failure
gives no strip, never a guess.
"""

from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Protocol

from ..core.errors import safe_message
from ..core.model import SignalText, Status, Strip, StripKey, strip_key
from ..core.places import CRS, bundled_stations
from ..core.polling import PollPolicy
from ..sources import td, trainmap
from ..sources.darwin import DETAILS_TTL, DetailsUnavailable, ServiceDetails, ServiceGone, TrainDetails, train_position
from .runfolder import RunFile
from .state import MEMORY_ONLY

log = logging.getLogger(__name__)

BUS_EVERY = timedelta(seconds=30)
MAX_AGE = timedelta(minutes=2)
# After a failed ask, how long before the trains are asked about again.
PAUSE = timedelta(seconds=DETAILS_TTL)


class ScreenReports:
    """A private, bounded handoff from the process following the signals."""

    def __init__(self, folder: Path, station: str):
        self.station = station
        self.file = RunFile(folder, "train-reports.json", 16384, self.valid, "train reports", quiet=True)

    def valid(self, data: object) -> bool:
        if not isinstance(data, list) or len(data) > 10:
            return False
        for item in data:
            if not isinstance(item, list) or len(item) != 6:
                return False
            station, scheduled, destination, code, near, stamp = item
            if (station != self.station or type(scheduled) is not int or type(stamp) is not int
                    or not 0 < stamp < 10**10 or not 0 < scheduled < 10**10
                    or not isinstance(destination, str) or not CRS.fullmatch(destination)
                    or not isinstance(code, str) or not td.HEADCODE.fullmatch(code)
                    or not isinstance(near, str) or not any(name == near for name, *_ in bundled_stations())):
                return False
        return True

    def publish(self, signals: dict) -> None:
        items = [[self.station, scheduled, dest, signal["headcode"], signal["station"], int(signal["timestamp"])]
                 for (scheduled, dest), signal in signals.items() if "timestamp" in signal]
        self.file.keep(items)

    def read(self, now: datetime) -> dict[tuple[int, str], SignalText]:
        items = self.file.read()
        found = {}
        if isinstance(items, list):
            for _, scheduled, dest, code, near, stamp in items:
                if not 0 <= now.timestamp() - stamp < trainmap.MAX_AGE:
                    continue
                clock = datetime.fromtimestamp(stamp, now.tzinfo).strftime("%H:%M")
                found[scheduled, dest] = SignalText(f"{code} near {near} {clock}")
        return found


@dataclass(frozen=True)
class Positions:
    """Optional Darwin details and the local dashboard's signal reports."""

    details: TrainDetails | None = None
    reports: ScreenReports | None = None


class _Config(Protocol):
    @property
    def source(self) -> object: ...

    @property
    def policy(self) -> PollPolicy: ...


def _entry(state: dict, name: str) -> dict:
    return state.setdefault(MEMORY_ONLY, {}).setdefault(name, {})


def poll(positions: Positions, sources: Iterable[_Config], state: dict, now: datetime, fetched: set[str]) -> None:
    """Asks where the buses and trains are, if due. `fetched` names the
    sources whose departures were fetched this tick."""
    for config in sources:
        name = getattr(config.source, "name", "")
        if hasattr(config.source, "live_strips"):
            _poll_buses(config, state, now, name in fetched)
        if positions.details is not None and hasattr(config.source, "services"):
            _poll_trains(positions.details, config, state, now)


def _poll_buses(config: _Config, state: dict, now: datetime, fetched: bool) -> None:
    entry = _entry(state, "bus")
    last = entry.get("last_attempt")
    due = last is None or not timedelta(0) <= now - last < BUS_EVERY
    if not fetched and not (due and config.policy.is_active(now)):
        return
    entry["last_attempt"] = now
    try:
        # Just fetched: its live board is fresh, so BODS isn't asked again.
        found = config.source.live_strips(reuse=fetched)  # type: ignore[attr-defined]
    except Exception as error:  # noqa: BLE001 - no strip rather than an old one
        message = safe_message(error)
        if entry.get("last_error") != message:  # once, not every 30 s
            log.warning("bus positions failed: %s", message)
        entry.update(last_error=message, items={}, at=None)
        return
    entry.update(last_error=None, at=now, items={
        key: strip for key, strip in dict(found).items() if isinstance(strip, Strip)
    })


def _poll_trains(details: TrainDetails, config: _Config, state: dict, now: datetime) -> None:
    if not config.policy.is_active(now):
        return
    entry = _entry(state, "train")
    paused = entry.get("paused_until")
    if paused is not None and now < paused <= now + PAUSE:
        return
    # Only the trains still to leave, as the board shows: not ones a failed
    # fetch has left in the list.
    hhmm = now.strftime("%H:%M")
    shown = [s for s in config.source.services if not s.departure.is_gone(hhmm)]  # type: ignore[attr-defined]
    errors = [error for _, error in details.refresh(shown) if error is not None]
    for error in errors:
        if isinstance(error, DetailsUnavailable):
            log.warning("train positions off for 6 hours: %s", safe_message(error))
        elif not isinstance(error, ServiceGone):
            log.warning("train position skipped: %s", safe_message(error))
    # A train Darwin has forgotten stays on the board until its next fetch:
    # waiting a minute keeps it from being asked about every second.
    entry["paused_until"] = now + PAUSE if errors else None


def strips(positions: Positions, sources: Iterable[_Config], state: dict,
           now: datetime) -> dict[StripKey, Strip | SignalText]:
    """Draw fresh reports in preference to Darwin strips, keyed by departure."""
    found: dict[StripKey, Strip | SignalText] = {}
    bus = state.get(MEMORY_ONLY, {}).get("bus", {})
    at = bus.get("at")
    if at is not None and timedelta(0) <= now - at <= MAX_AGE:
        found.update(bus.get("items", {}))
    reports = positions.reports.read(now) if positions.reports else {}
    known = positions.details.known(max_age=MAX_AGE.total_seconds()) if positions.details else {}
    for config in sources:
        services = getattr(config.source, "services", ())
        keys = Counter(strip_key(s.departure) for s in services)
        journeys = Counter((s.departure.scheduled, s.calling_points[-1].crs)
                           for s in services if s.calling_points) if reports else {}
        for service in services:
            dep = service.departure
            key = strip_key(dep)
            if keys[key] != 1 or not dep.is_train or dep.status == Status.CANCELLED:
                continue
            if (reports and service.calling_points
                    and journeys.get((dep.scheduled, service.calling_points[-1].crs)) == 1):
                scheduled = int(dep.times(now)[0].timestamp())
                report = reports.get((scheduled, service.calling_points[-1].crs))
                if report:
                    found[key] = report
                    continue
            strip = _train_strip(known.get(service.service_id or ""), now)
            if strip is not None:
                found[key] = strip
    return found


def _train_strip(details: ServiceDetails | None, now: datetime) -> Strip | None:
    """Where the train is, in the dashboard row's strip and a few of its
    words; None if that isn't known or a row can't draw it."""
    if details is None:
        return None
    try:
        found = train_position(details, now)
        if found is None:
            return None
        # The short words: a row has room for "3 stops away", 12 characters,
        # and more on a wider screen; longer scrolls.
        return Strip(found.short, len(found.strip_stops), found.yours, found.train_at)
    except Exception as error:  # noqa: BLE001 - a position is never worth the board
        log.debug("train position not drawn: %s", safe_message(error))
        return None
