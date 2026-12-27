"""The dashboard and HDMI use separate sources, with only the RAM file in common."""

import json
import os
from datetime import timedelta

import pytest

from tests.sources import test_bodsbus as buses
from twobells.board.busfeed import BusFeed
from twobells.sources.bods import MAX_RESPONSE_BYTES
from twobells.sources.bodsbus import MAX_SMALL_BOXES

NOW = buses.at(10, 4, 30)
BOX = (-1.96, 53.44, -1.948, 53.445)
EVERY = timedelta(seconds=30)


def pair(folder, body=buses.LATE_BUS):
    buses.timetable.save(folder, buses.schedule())
    publisher = buses.source(folder, NOW, body)
    publisher.publish_positions = BusFeed(folder).publish
    screen = buses.source(folder, NOW)
    screen.read_positions = BusFeed(folder).read
    return publisher, screen


@pytest.mark.parametrize("body,ok,count", [(buses.LATE_BUS, True, 1), (b"<Siri/>", True, 0),
                                          (TimeoutError("private detail"), False, 0)])
def test_shared_download_and_fallback(tmp_path, body, ok, count):
    publisher, screen = pair(tmp_path, body)
    board = publisher.fetch_live()
    independent = buses.source(tmp_path, NOW, body)
    assert screen.fetch() == independent.fetch()
    assert screen.live_strips(reuse=True) == independent.live_strips(reuse=True)
    assert screen.board.vehicles == board.vehicles
    assert len(board.vehicles) == count
    assert screen.board.vehicles_ok is ok
    assert len(publisher.asked) == 1 and not screen.asked
    path = tmp_path / "bus-positions.json"
    assert path.stat().st_mode & 0o777 == 0o600
    assert all(word not in path.read_text() for word in ("secret", "private detail", "boundingBox"))
    if not ok:
        with pytest.raises(RuntimeError):
            screen.shared_route(BOX, {"341"}, EVERY)
    else:
        assert screen.shared_route(BOX, {"341"}, EVERY) == board.vehicles


def test_split_boxes_share_rows_but_cannot_promise_route_coverage(tmp_path):
    first, second = buses.Bods(buses.city, NOW), buses.Bods(buses.city, NOW)
    publisher = buses.city_source(tmp_path, first)
    screen = buses.city_source(tmp_path, second)
    publisher.publish_positions = BusFeed(tmp_path).publish
    screen.read_positions = BusFeed(tmp_path).read
    board = publisher.fetch_live()
    assert screen.fetch_live().vehicles == board.vehicles
    assert len(first.asked) == MAX_SMALL_BOXES + 1 and not second.asked
    assert screen.shared_route(BOX, {"341"}, EVERY) is None


def test_route_needs_coverage_and_its_own_cadence(tmp_path):
    publisher, screen = pair(tmp_path)
    publisher.fetch_live()
    assert screen.shared_route(BOX, {"999"}, EVERY) is None
    assert screen.shared_route((-3, 53, -1, 54), {"341"}, EVERY) is None
    screen._clock = lambda: NOW + timedelta(seconds=12)
    assert screen.shared_route(BOX, {"341"}, timedelta(seconds=10)) is None
    assert screen.shared_route(BOX, {"341"}, EVERY)


@pytest.mark.parametrize("problem", ["absent", "truncated", "link", "oversize", "vehicle", "stamp",
                                      "expired", "future", "scope", "rebuilt"])
def test_screen_polls_directly_without_a_usable_feed(tmp_path, problem):
    publisher, screen = pair(tmp_path)
    publisher.fetch_live()
    path = tmp_path / "bus-positions.json"
    data = json.loads(path.read_text())
    if problem == "absent":
        path.unlink()
    elif problem == "truncated":
        path.write_bytes(b"{")
    elif problem == "link":
        path.rename(tmp_path / "other")
        path.symlink_to(tmp_path / "other")
    elif problem == "oversize":
        path.write_text(path.read_text() + " " * MAX_RESPONSE_BYTES)
    elif problem == "vehicle":
        data["items"][0]["lat"] = 91
        path.write_text(json.dumps(data))
    elif problem == "stamp":
        data["at"] = float("nan")
        path.write_text(json.dumps(data))
    elif problem == "rebuilt":
        timetable = tmp_path / buses.timetable.FILE_NAME
        stamp = timetable.stat().st_mtime_ns + 10**9
        os.utime(timetable, ns=(stamp, stamp))
    elif problem == "scope":
        data["scope"] = "different"
        path.write_text(json.dumps(data))
    else:
        screen._clock = lambda: NOW + timedelta(seconds=35 if problem == "expired" else -1)
    assert screen.fetch_live().vehicles_ok and len(screen.asked) == 1


def test_stopping_the_owner_invalidates_in_flight_downloads(tmp_path):
    owner = BusFeed(tmp_path)
    publisher, screen = pair(tmp_path)
    publisher.publish_positions = owner.publish
    publisher.fetch_live()
    owner.close()
    publisher.fetch_live()
    assert screen.fetch_live().vehicles and len(screen.asked) == 1


def test_a_failed_poll_replaces_success_and_the_next_poll_recovers(tmp_path):
    publisher, screen = pair(tmp_path)
    publisher.fetch_live()
    assert screen.fetch_live().vehicles
    failing = buses.source(tmp_path, NOW, TimeoutError())
    failing.publish_positions = publisher.publish_positions
    failing.fetch_live()
    assert not screen.fetch_live().vehicles_ok
    publisher.fetch_live()
    assert screen.fetch_live().vehicles and not screen.asked


def test_reading_a_recent_file_still_checks_the_vehicle_time(tmp_path):
    body = buses.siri(buses.at(9, 54, 35), *buses.HALFWAY, "2026-10-09T09:00:00+00:00")
    publisher, screen = pair(tmp_path, body)
    assert publisher.fetch_live().vehicles
    screen._clock = lambda: NOW + timedelta(seconds=10)
    assert not screen.fetch_live().vehicles and not screen.asked


def test_a_write_failure_does_not_lose_dashboard_positions(tmp_path, monkeypatch):
    from twobells.core import files

    publisher, screen = pair(tmp_path)

    def full(*args):
        raise OSError("full")

    monkeypatch.setattr(files, "write_atomic", full)
    assert publisher.fetch_live().vehicles
    assert screen.fetch_live().vehicles and len(screen.asked) == 1


def test_route_page_filters_other_lines_and_out_of_area_vehicles(tmp_path):
    from dataclasses import replace

    from twobells.sources.bods import BodsVehicleSource

    publisher, _ = pair(tmp_path)
    vehicle, = publisher.fetch_live().vehicles
    page = BodsVehicleSource("secret", BOX, {"341"}, bus_page=True, http_get=lambda *_: pytest.fail("duplicate"))
    page.shared = lambda: [vehicle, replace(vehicle, line="999"), replace(vehicle, lon=-3)]
    assert page.fetch() == [vehicle]
