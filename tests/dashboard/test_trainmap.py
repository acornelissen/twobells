from unittest.mock import Mock

from twobells.dashboard.trainmap import TrainMap
from twobells.sources import td, trainmap


def test_missing_credentials_leave_the_train_layer_off():
    hub = Mock()
    layer = TrainMap(Mock(options=Mock(show={"area_map"})), hub, lambda: False, {"RDM_STAFF_API_KEY": "fake"})
    layer.start()
    layer.close()
    assert not layer.worker.is_alive()
    hub.put.assert_not_called()


def test_client_failure_never_logs_credentials_or_breaks_the_bus_layer(monkeypatch, caplog):
    hub = Mock()
    layer = TrainMap(Mock(options=Mock(show={"area_map"})), hub, lambda: False, {})
    monkeypatch.setattr(td, "kafka_settings", lambda keys: {})
    monkeypatch.setattr(layer, "refresh", Mock(side_effect=RuntimeError("sensitive")))
    monkeypatch.setattr(layer.stop, "wait", lambda delay: layer.stop.set())
    layer.run()
    assert "sensitive" not in caplog.text and "Train map unavailable" in caplog.text
    hub.put.assert_called_once_with("train_map", [])


def test_reference_is_reused_across_polls(monkeypatch):
    hub = Mock()
    hub.train_rows.return_value = []
    layer = TrainMap(Mock(train_crs="GLO", train_filter="MAN", options=Mock(show={"area_map"})), hub, lambda: False, {})
    board = [trainmap.Call("fake", "2G43", "MAN", "GLO", None, 123)]
    monkeypatch.setattr(trainmap, "departures", lambda *args: list(board))
    coverage = Mock(return_value={"GLO": {}})
    monkeypatch.setattr(td, "coverage", coverage)
    tracker = trainmap.Tracker()
    layer.refresh(tracker)
    layer.refresh(tracker)
    coverage.assert_called_once()


def test_rows_can_receive_signals_with_area_map_off(monkeypatch):
    hub = Mock()
    dash = Mock()
    dash.options.show = {"where"}
    layer = TrainMap(dash, hub, lambda: False, {})
    monkeypatch.setattr(td, "kafka_settings", lambda keys: {})
    monkeypatch.setattr(layer, "refresh", Mock(side_effect=ImportError()))
    layer.run()
    hub.put.assert_not_called()
    hub.publish_signals.assert_called_once_with({})
