import base64
import gzip
import json
import logging
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from twobells.cli.main import main
from twobells.sources import td

NROD = "NROD_USERNAME=account\nNROD_PASSWORD=private\n"
KAFKA = """RDM_TD_BOOTSTRAP=fake.eu.confluent.cloud:9092
RDM_TD_USERNAME=subscription
RDM_TD_PASSWORD=hidden
RDM_TD_GROUP=private-group
"""


@pytest.fixture
def probe(tmp_path, monkeypatch):
    config = tmp_path / "config.toml"
    config.write_text(f'state_file = "{tmp_path}/state.json"\n[train]\ncrs="GLO"\nfilter_crs="MAN"')
    secrets = tmp_path / "secrets.env"
    secrets.write_text(NROD)
    secrets.chmod(0o600)
    corpus = [{"3ALPHA": "GLO ", "STANOX": "01234"}, {"3ALPHA": "MAN", "STANOX": "22222"}]
    step = {"TD": "A1", "STANOX": "01234", "FROMBERTH": "0001", "TOBERTH": "0002",
            "EVENT": "A", "PLATFORM": "2", "STEPTYPE": "B", "BERTHOFFSET": "-5"}
    smart = [step, step, step | {"TD": "XX", "STANOX": "33333"}, step | {"TD": "Z\n"}]
    files = {"CORPUS": gzip.compress(json.dumps({"TIPLOCDATA": corpus}).encode()),
             "SMART": json.dumps({"BERTHDATA": smart}).encode()}

    def download(url, limit, *, headers, timeout, deadline):
        assert url.startswith("https://publicdatafeeds.networkrail.co.uk/ntrod/SupportingFileAuthenticate?type=")
        assert headers == {"Authorization": "Basic " + base64.b64encode(b"account:private").decode()}
        assert limit <= 64 << 20 and deadline and timeout
        return files[url.split("=")[1]]

    monkeypatch.setattr(td, "get_bytes", download)
    monkeypatch.setattr(td, "import_module", lambda name: pytest.fail("unexpected Kafka import"))
    return ["probe", "td", "--config", str(config), "--secrets", str(secrets)], secrets


def test_reference_only(probe, capsys, monkeypatch):
    args, _ = probe
    monkeypatch.setenv("RDM_TD_PASSWORD", "ignored")
    assert main([*args, "--station", "dtg", "--station", "HDF"]) == 0
    out = capsys.readouterr().out
    assert "GLO Glossop\n  STANOX 01234" in out
    assert "MAN Manchester Piccadilly\n  STANOX 22222\n    No matching SMART steps" in out
    assert "DTG Dinting\n  No STANOX" in out and "HDF Hadfield" in out
    assert out.count("A1 0001 > 0002 A 2 B -5") == 1
    assert "XX" not in out and "private" not in out


def test_no_credential_fallback_or_partial_login(probe, monkeypatch, capsys):
    args, secrets = probe
    monkeypatch.setattr(td, "get_bytes", lambda *a, **kw: pytest.fail("unexpected HTTP"))
    monkeypatch.setenv("NROD_PASSWORD", "private")
    for text in ("NROD_USERNAME=account", NROD + "RDM_TD_GROUP=private-group"):
        secrets.write_text(text)
        assert main(args) == 2
    secrets.write_text(NROD)
    secrets.chmod(0o644)
    assert main(args) == 2
    assert "private-group" not in capsys.readouterr().err


def test_download_error_never_repeated(probe, monkeypatch, capsys):
    args, _ = probe
    monkeypatch.setattr(td, "get_bytes", Mock(side_effect=OSError("account:private")))
    assert main(args) == 1
    captured = capsys.readouterr()
    assert "account" not in captured.err + captured.out and "SMART" in captured.err


@pytest.mark.parametrize("fails", [False, True])
def test_kafka_window_cleanup_and_redaction(probe, monkeypatch, capsys, caplog, fails):
    args, secrets = probe
    secrets.write_text(NROD + KAFKA)
    kafka = Mock()
    consumer = kafka.KafkaConsumer.return_value
    consumer.partitions_for_topic.return_value = {0}
    monkeypatch.setattr(td, "import_module", lambda name: kafka)
    clock = Mock(side_effect=[0, 0, 599.5, 600])
    monkeypatch.setattr(td, "time", SimpleNamespace(monotonic=clock, time=lambda: 1800000000))

    def poll(timeout_ms):
        logging.getLogger("kafka").error("private-group")
        if fails:
            raise RuntimeError("subscription hidden private-group")
        value = b'{"CA_MSG":{"area_id":"A1","from":"0001","to":"0002","time":"1800000000000","descr":"1G11"}}'
        return {0: [SimpleNamespace(value=value, headers=h) for h in ([], [("k", b"x" * 8192)], [("k", None)] * 33)]}

    consumer.poll.side_effect = poll
    previous = logging.root.manager.disable
    assert main(args) == int(fails)
    assert logging.root.manager.disable == previous
    kafka.TopicPartition.assert_called_once_with("TD_ALL_SIG_AREA", 0)
    consumer.assign.assert_called_once_with([kafka.TopicPartition.return_value])
    consumer.seek_to_end.assert_called_once_with()
    consumer.close.assert_called_once_with(autocommit=False)
    consumer.commit.assert_not_called()
    captured = capsys.readouterr()
    for key in ("private-group", "hidden", "subscription hidden"):
        assert key not in captured.out + captured.err + caplog.text
    if not fails:
        assert [call.kwargs["timeout_ms"] for call in consumer.poll.call_args_list] == [1000, 500]
        assert "6 records, 4 rejected" in captured.out and "A1: 2 steps, headcodes: 1G11" in captured.out
        assert "Rejected (headers): 4" in captured.out


def test_missing_optional_client_keeps_coverage(probe, monkeypatch, capsys):
    args, secrets = probe
    secrets.write_text(NROD + KAFKA)
    monkeypatch.setattr(td, "import_module", Mock(side_effect=ImportError("hidden")))
    assert main(args) == 2
    captured = capsys.readouterr()
    assert "A1 0001 > 0002" in captured.out
    assert "--extra td" in captured.err and "hidden" not in captured.err
