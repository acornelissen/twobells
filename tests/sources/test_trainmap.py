"""Synthetic movement reports and staff board. No external requests."""

from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from twobells.dashboard.trainmap import inbound
from twobells.sources import td, trainmap

WHEN = "2026-12-27T11:23:29+00:00"
T = int(datetime.fromisoformat(WHEN).timestamp())
ROW = {"trainid": "2G43", "rid": "private-service", "std": WHEN, "atd": WHEN,
       "subsequentLocations": [{"crs": "DTG", "sta": "2026-12-27T11:26:00"}, {"crs": "MAN"}]}
BOARD = {"crs": "GLO", "trainServices": [ROW]}
MOVE = td.Movement("MZ", "GSSP", "DG19", "2G43", (T + 32) * 1000)
REFERENCE = {"GLO": {"32250": {td.Step("MZ", "GSSP", "DG19", "D", "1", "B", "-32")}},
             "DTG": {"32243": {td.Step("MZ", "DG19", "DG32", "C", "2", "B", "+75")}}}


def tracker():
    found = trainmap.Tracker()
    found.update(trainmap.calls(BOARD, "GLO", "MAN"), REFERENCE)
    return found


def test_map_advances_then_expires_without_exposing_service_identifiers():
    found = tracker()
    found.record(MOVE, T + 33)
    first, = found.positions(T + 33)
    assert first["station"] == "Glossop" and first["destination"] == "Manchester Piccadilly"
    assert first["headcode"] == "2G43" and 53 < first["lat"] < 54 and -2 < first["lon"] < -1
    assert set(first) == {"headcode", "destination", "station", "lat", "lon", "timestamp"}
    found.record(td.Movement("MZ", "DG19", "DG32", "2G43", (T + 90) * 1000), T + 91)
    found.record(MOVE, T + 92)
    assert [p["station"] for p in found.positions(T + 92)] == ["Dinting"]
    assert not found.positions(T + 390)


def test_route_time_direction_and_ambiguity():
    found = tracker()
    for movement in (MOVE._replace(area="MP"), MOVE._replace(headcode="2G44"),
                     MOVE._replace(origin="DG19", destination="GSSP"),
                     MOVE._replace(stamp_ms=(T + 35) * 1000)):
        found.record(movement, T + 33)
    assert not found.positions(T + 33)
    calls = trainmap.calls(BOARD, "GLO", None)
    for services in ([replace(calls[0], departure=T - 601)], [calls[0], replace(calls[0], service="another")]):
        found.update(services, REFERENCE)
        found.record(MOVE, T + 33)
        assert not found.positions(T + 33)
    found.update(calls, REFERENCE)
    found.record(MOVE, T + 33)
    found.update([], REFERENCE)
    assert not found.positions(T + 33)


def test_staff_boundary_and_filter():
    assert not trainmap.calls(BOARD, "GLO", "HDF")
    with pytest.raises(ValueError):
        trainmap.calls(BOARD, "HDF", None)
    for bad in ({"trainid": "2G43\n"}, {"isCancelled": True}, {"rid": []}, {"subsequentLocations": [None]}):
        assert not trainmap.calls(BOARD | {"trainServices": [ROW | bad]}, "GLO", None)
    with pytest.raises(ValueError):
        trainmap.departures("GLO", None, "fake\nheader")


def test_inbound_requires_unique_departure_and_destination():
    calls = trainmap.calls(BOARD, "GLO", None)
    earlier = {"crs": "HDF", "actual": "11:16", "cancelled": False}
    row = {"scheduled_at": WHEN, "status": "late", "calling_points": [{"crs": "MAN"}],
           "previous_points": [earlier, earlier | {"cancelled": True}]}
    before, = inbound(calls, "GLO", [row])
    assert before.crs == "HDF" and before.headcode == "2G43"
    assert not inbound(calls, "GLO", [row, row])
    assert not inbound(calls, "GLO", [row | {"calling_points": [{"crs": "LDS"}]}])


def test_read_only_stream_skips_malformed_batches_and_closes(monkeypatch):
    consumer = Mock()
    consumer.partitions_for_topic.return_value = {0, 1}
    kafka = SimpleNamespace(KafkaConsumer=Mock(return_value=consumer), TopicPartition=lambda topic, p: p)
    monkeypatch.setattr(td, "import_module", lambda name: kafka)
    consumer.offsets_for_times.return_value = {0: SimpleNamespace(offset=7), 1: None}
    value = b'{"CA_MSG":{"area_id":"MZ","from":"GSSP","to":"DG19","descr":"2G43","time":%d}}' % MOVE.stamp_ms
    monkeypatch.setattr(td.time, "time", lambda: T + 33)
    consumer.poll.return_value = {0: [SimpleNamespace(value=v, headers=[]) for v in (b"bad", value)]}
    stream = td.stream({}, 300)
    assert next(stream) == [MOVE]
    stream.close()
    consumer.seek.assert_called_once_with(0, 7)
    consumer.seek_to_end.assert_called_once_with(1)
    consumer.close.assert_called_once_with(autocommit=False)
    consumer.commit.assert_not_called()


def test_recent_step_survives_details_arriving_after_the_first_staff_board():
    found = trainmap.Tracker()
    calls = trainmap.calls(BOARD, "GLO", None)
    found.update(calls, {})
    found.record(MOVE, T + 33)
    assert not found.positions(T + 33)
    found.update(calls, REFERENCE)
    assert [v["station"] for v in found.positions(T + 95)] == ["Glossop"]


def test_row_signals_keep_headcodes_but_expire_locations_and_omit_ambiguous_services():
    calls = trainmap.calls(BOARD, "GLO", None)
    found = tracker()
    key = (T, "MAN")
    assert found.signals(calls, "GLO", T) == {key: {"headcode": "2G43"}}
    found.record(MOVE, T + 33)
    assert found.signals(calls, "GLO", T + 33) == {
        key: {"headcode": "2G43", "station": "Glossop", "timestamp": T + 32}}
    assert not found.signals([*calls, replace(calls[0], service="duplicate")], "GLO", T + 33)
    assert found.signals(calls, "GLO", T + 332) == {key: {"headcode": "2G43"}}
