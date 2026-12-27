"""Optional rail reports for the map, rows and sheets."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Mapping
from contextlib import closing
from datetime import datetime
from zoneinfo import ZoneInfo

from ..core.model import clock_at, is_clock
from ..core.places import CRS
from ..sources import td, trainmap
from .config import DashboardSettings
from .enrich import train_key
from .snapshot import Hub

_KEYS = ("RDM_STAFF_API_KEY", "NROD_USERNAME", "NROD_PASSWORD", "RDM_TD_BOOTSTRAP",
         "RDM_TD_USERNAME", "RDM_TD_PASSWORD", "RDM_TD_GROUP")
log = logging.getLogger(__name__)


def configured(env: Mapping[str, str]) -> bool:
    return all(env.get(key) for key in _KEYS)


def inbound(calls: list[trainmap.Call], station: str, rows: list[dict]) -> list[trainmap.Call]:
    """The staff departure board only lists onward stops. Reuse public
    Service Details for earlier calls if the time and destination are unique."""
    result = []
    here = [c for c in calls if c.crs == station and c.scheduled]
    for call in here:
        if not call.scheduled:
            continue
        when = datetime.fromtimestamp(call.scheduled, ZoneInfo("Europe/London"))
        same = [c for c in here if c.scheduled == call.scheduled and c.destination == call.destination]
        if len(same) != 1:
            continue
        matches = [r for r in rows if train_key(r) == (call.scheduled, call.destination)]
        if len(matches) != 1 or matches[0]["status"] == "cancelled":
            continue
        for point in matches[0]["previous_points"][-30:]:
            crs = point["crs"]
            clock = point["actual"] or point["expected"] or point["scheduled"]
            if point["cancelled"] or not isinstance(crs, str) or not CRS.fullmatch(crs) or not is_clock(clock):
                continue
            stamp = int(clock_at(clock, when).timestamp())
            result.append(trainmap.Call(call.service, call.headcode, call.destination, crs, stamp, stamp))
    return result


class TrainMap:
    def __init__(self, dash: DashboardSettings, hub: Hub, quiet: Callable[[], bool], env: Mapping[str, str]):
        self.publish_screen: Callable[[dict], None] | None = None
        self.screen_lock = threading.Lock()
        self.calls: list[trainmap.Call] = []
        self.last: dict | None = None
        self.map_enabled = "area_map" in dash.options.show
        self.station = dash.train_crs
        self.towards = dash.train_filter
        self.hub = hub
        self.quiet = quiet
        self.keys = {k: env.get(k, "") for k in _KEYS}
        self.stop = threading.Event()
        self.worker = threading.Thread(target=self.run, name="train-map", daemon=True)
        self.reference: dict[str, dict[str, set[td.Step]]] = {}
        self.reload_at = 0.0

    def start(self) -> None:
        if all(self.keys.values()):
            if self.map_enabled:
                self.hub.put("train_map", [])
            self.worker.start()

    def close(self) -> None:
        self.stop.set()
        with self.screen_lock:
            self.publish_screen = None
        if self.worker.is_alive():
            self.worker.join(timeout=2)

    def refresh(self, tracker: trainmap.Tracker) -> None:
        calls = trainmap.departures(self.station, self.towards, self.keys["RDM_STAFF_API_KEY"])
        self.calls = calls.copy()
        calls.extend(inbound(calls, self.station, self.hub.train_rows()))
        stations = {c.crs for c in calls}
        if len(stations) > 200:
            stations = {self.station}
        if stations and (not stations.issubset(self.reference) or time.monotonic() >= self.reload_at):
            if time.monotonic() < self.reload_at and len(stations | self.reference.keys()) <= 200:
                stations.update(self.reference)
            self.reference = td.coverage(stations, self.keys)
            self.reload_at = time.monotonic() + 86400
        tracker.update(calls, self.reference)

    def publish(self, signals: dict[tuple[int, str], dict]) -> None:
        if signals == self.last:
            return
        self.last = signals
        self.hub.publish_signals(signals)
        with self.screen_lock:
            if self.publish_screen is not None:
                self.publish_screen(signals)

    def run(self) -> None:
        while not self.stop.is_set():
            if self.quiet():
                self.stop.wait(15)
                continue
            try:
                settings = td.kafka_settings(self.keys)
                tracker = trainmap.Tracker()
                self.refresh(tracker)
                if self.stop.is_set():
                    return
                refresh_at = time.monotonic() + 60
                with closing(td.stream(settings, trainmap.MAX_AGE)) as feed:
                    for batch in feed:
                        if self.stop.is_set() or self.quiet():
                            break
                        if time.monotonic() >= refresh_at:
                            self.refresh(tracker)
                            refresh_at = time.monotonic() + 60
                        now = time.time()
                        for move in batch:
                            tracker.record(move, now)
                        positions = tracker.positions(now)
                        if self.map_enabled:
                            self.hub.put("train_map", positions)
                        self.publish(tracker.signals(self.calls, self.station, now))
            except ImportError:
                log.warning("Train map unavailable. Install twobells[td] to enable it.")
                return
            except Exception:  # noqa: BLE001 - optional Kafka client errors must not reach thread logs
                # Broker and HTTP exceptions can contain credentials.
                log.warning("Train map unavailable. Check the subscriptions and connection. Retrying in five minutes.")
                self.publish({})
                self.stop.wait(300)
            finally:
                if self.map_enabled:
                    self.hub.put("train_map", [])
                self.publish({})
