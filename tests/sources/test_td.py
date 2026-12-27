"""Made-up Network Rail and Kafka data only."""

import gzip
import json
import ssl

import pytest

from twobells.core.errors import ConfigError
from twobells.sources import td

NOW = 1800000000000
CA = {"area_id": "A1", "from": "0001", "to": "0002", "descr": "2G01", "time": str(NOW)}


@pytest.mark.parametrize("bad", [
    {"area_id": "A1\n"}, {"area_id": []}, {"from": "ABC"}, {"to": "0002\n"},
    {"time": NOW - 86400001}, {"time": NOW + 86400001}, {"time": "0"}, {"other": [{"nested": 0}]},
])
def test_rejects_whole_bad_batch(bad):
    sample = td.Sample({"A1": td.Traffic()})
    sample.add(json.dumps([{"CA_MSG": CA}, {"CA_MSG": CA | bad}]).encode(), NOW)
    assert sample.records == sample.rejected == 1
    assert sample.areas["A1"].steps == 0


def test_record_limits_and_recovery():
    sample = td.Sample({"A1": td.Traffic()})
    for value in (None, b"\xff", b"[" * 2000, b" " * (1 << 20) + b"{}", b"[]",
                  json.dumps([{"CT_MSG": {}}] * 2001).encode()):
        sample.add(value, NOW)
    sample.add(json.dumps([{"CA_MSG": CA | {"descr": descr}} for descr in
                           ("****", "TBA-", "1A00\n", "2G01", "2G01", "0A00")]).encode(), NOW)
    sample.add(json.dumps({"CA_MSG": CA | {"area_id": "ZZ"}}).encode(), NOW)
    sample.add(b'{"CC_MSG":{}}', NOW)
    assert sample.areas == {"A1": td.Traffic(6, {"2G01", "0A00"})}
    assert (sample.records, sample.rejected) == (9, 6)


def test_bounded_reference_files(monkeypatch):
    monkeypatch.setattr(td, "_FILE_LIMIT", 128)
    for bad in (gzip.compress(b" " * 200 + b"[{}]"), gzip.compress(b"[{}]")[:-1],
                b"{}", b'[{"nested":{}}]', b"[{},]", b"[{}] extra", b"[" * 2000):
        monkeypatch.setattr(td, "get_bytes", lambda *a, value=bad, **kw: value)
        with pytest.raises(ValueError):
            td.coverage({"GLO"}, {"NROD_USERNAME": "test", "NROD_PASSWORD": "fake"})


def test_verified_tls_and_read_only_settings():
    settings = {"RDM_TD_USERNAME": "fake", "RDM_TD_PASSWORD": "fake", "RDM_TD_GROUP": "test"}
    for host in ("", "foo.confluent.cloud:9092\n", "foo.confluent.cloud.evil:9092", "user@foo.confluent.cloud:9092"):
        with pytest.raises(ConfigError):
            td.kafka_settings(settings | {"RDM_TD_BOOTSTRAP": host})
    options = td.kafka_settings(settings | {"RDM_TD_BOOTSTRAP": "fake.eu.confluent.cloud:9092"})
    assert options["security_protocol"] == "SASL_SSL" and options["sasl_mechanism"] == "PLAIN"
    context = options["ssl_context"]
    assert context.check_hostname and context.verify_mode == ssl.CERT_REQUIRED
    assert context.minimum_version >= ssl.TLSVersion.TLSv1_2
    assert not options["enable_auto_commit"] and not options["allow_auto_create_topics"]
    assert options["auto_offset_reset"] == "latest"


def test_one_sided_berths_and_unrecognised_tables(monkeypatch):
    files = [b'[{"3ALPHA":"GLO","STANOX":"00001"}]',
             b'[{"TD":"A1","STANOX":"00001","FROMBERTH":" ","TOBERTH":"0012","STEPTYPE":"T"}]']
    monkeypatch.setattr(td, "get_bytes", lambda *a, **kw: files.pop(0))
    keys = {"NROD_USERNAME": "test", "NROD_PASSWORD": "fake"}
    assert td.coverage({"GLO"}, keys)["GLO"]["00001"] == {td.Step("A1", "-", "0012", "-", "-", "T", "-")}
    files.append(b'{"error":[{"message":"not subscribed"}]}')
    with pytest.raises(ValueError):
        td.coverage({"GLO"}, keys)


def test_starred_berths_are_literal_identifiers():
    sample = td.Sample({"A1": td.Traffic()})
    sample.add(json.dumps({"CA_MSG": CA | {"from": "F*23", "to": "*123"}}).encode(), NOW)
    assert sample.areas["A1"].steps == 1
    for berth in ("****", "F**3", "F*23\n", "F*2", "F?23"):
        sample.add(json.dumps({"CA_MSG": CA | {"from": berth}}).encode(), NOW)
    assert sample.rejections == {"berth": 5}


def test_rejection_counts_never_include_payloads():
    sample = td.Sample({})
    for value in (b"private", b'{"private":{}}', b'[]', b'{"CA_MSG":{}}'):
        sample.add(value, NOW)
    assert sample.rejections == {"JSON": 1, "message type": 1, "batch size": 1, "area": 1}
    assert sample.rejected == 4
