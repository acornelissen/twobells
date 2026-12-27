"""Network Rail reference files and read-only train describer feeds."""

from __future__ import annotations

import base64
import json
import logging
import re
import ssl
import time
import zlib
from collections import Counter
from collections.abc import Generator, Iterator, Mapping
from dataclasses import dataclass, field
from importlib import import_module
from typing import NamedTuple

from ..core.errors import ConfigError
from ..core.net import DOWNLOAD_DEADLINE, get_bytes

_FILES = "https://publicdatafeeds.networkrail.co.uk/ntrod/SupportingFileAuthenticate?type="
_FILE_LIMIT = 64 << 20
_RECORD_LIMIT = 1 << 20
_TOPIC = "TD_ALL_SIG_AREA"
_AREA = re.compile("[A-Z0-9]{2}")
# A star in berths such as F*33 and *571 is literal.
_BERTH = re.compile("[A-Z0-9]{4}|[A-Z][*][0-9]{2}|[*][0-9]{3}")
HEADCODE = re.compile("[0-9][A-Z][0-9]{2}")


class Step(NamedTuple):
    area: str
    origin: str
    destination: str
    event: str
    platform: str
    kind: str
    offset: str


def _rows(kind: str, auth: str) -> Iterator[dict]:
    body = get_bytes(_FILES + kind, _FILE_LIMIT, headers={"Authorization": "Basic " + auth},
                     timeout=30, deadline=DOWNLOAD_DEADLINE)
    if body.startswith(b"\x1f\x8b"):  # a gzip file even after HTTP content decoding
        decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
        body = decoder.decompress(body, _FILE_LIMIT + 1)
        if len(body) > _FILE_LIMIT or not decoder.eof or decoder.unused_data:
            raise ValueError
    # Decode one flat row at a time. Holding the national table as Python
    # dictionaries would cost several times the size of the download.
    text = body.decode("utf-8-sig").strip()
    del body
    if text.startswith("{"):
        key, _, text = text.partition(":")
        if not re.fullmatch(r'\{\s*"[A-Za-z0-9_]{1,32}"\s*', key) or not text.endswith("}"):
            raise ValueError
        text = text[:-1].strip()
    if not text.startswith("[") or not text.endswith("]"):
        raise ValueError
    reader = json.JSONDecoder()
    required = {"STANOX", "3ALPHA"} if kind == "CORPUS" else {"STANOX", "TD", "FROMBERTH", "TOBERTH"}
    recognised = False
    pos = 1
    for _ in range(250_000):
        while text[pos].isspace():
            pos += 1
        if text[pos] != "{":
            raise ValueError
        row, size = reader.raw_decode(text[pos:pos + 4096])
        if any(isinstance(v, (dict, list)) for v in row.values()):
            raise ValueError
        recognised = recognised or required.issubset(row)
        yield row
        pos += size
        while text[pos].isspace():
            pos += 1
        if pos == len(text) - 1:
            if not recognised:
                raise ValueError
            return
        if text[pos] != ",":
            raise ValueError
        pos += 1
    raise ValueError


def _code(row: dict, name: str) -> str:
    value = row.get(name)
    return value.strip(" ") if isinstance(value, str) else ""


def coverage(stations: set[str], secrets: Mapping[str, str]) -> dict[str, dict[str, set[Step]]]:
    """CRS -> STANOX -> SMART steps. Keep stations with no coverage visible."""
    user, password = secrets.get("NROD_USERNAME"), secrets.get("NROD_PASSWORD")
    if not user or ":" in user or not password:
        raise ConfigError("Set NROD_USERNAME and NROD_PASSWORD in the probe's secrets file")
    auth = base64.b64encode(f"{user}:{password}".encode()).decode("ascii")
    result: dict[str, dict[str, set[Step]]] = {code: {} for code in stations}
    locations: dict[str, set[Step]] = {}
    for row in _rows("CORPUS", auth):
        code, stanox = _code(row, "3ALPHA"), _code(row, "STANOX")
        if code in stations and re.fullmatch("[0-9]{5}", stanox) and stanox != "00000":
            result[code][stanox] = locations.setdefault(stanox, set())
            if len(locations) > 256:
                raise ValueError
    count = 0
    for row in _rows("SMART", auth):
        steps = locations.get(_code(row, "STANOX"))
        if steps is None:
            continue
        area, origin, destination = (_code(row, k) for k in ("TD", "FROMBERTH", "TOBERTH"))
        if not _AREA.fullmatch(area) or not (origin or destination):
            continue
        if any(v and not _BERTH.fullmatch(v) for v in (origin, destination)):
            continue
        details = [_code(row, k) for k in ("EVENT", "PLATFORM", "STEPTYPE", "BERTHOFFSET")]
        fields = [v if re.fullmatch("[A-Za-z0-9+-]{1,8}", v) else "-" for v in details]
        steps.add(Step(area, origin or "-", destination or "-", *fields))
        count += 1
        if count > 5000:
            raise ValueError
    return result


@dataclass
class Traffic:
    steps: int = 0
    headcodes: set[str] = field(default_factory=set)


class _Rejected(ValueError):
    """Only fixed labels from the parser may reach the probe output."""


@dataclass
class Sample:
    areas: dict[str, Traffic]
    records: int = 0
    rejections: Counter[str] = field(default_factory=Counter)

    @property
    def rejected(self) -> int:
        return self.rejections.total()

    def add(self, value: bytes, now_ms: int) -> None:
        self.records += 1
        try:
            messages = movements(value, now_ms)
        except _Rejected as exc:
            self.rejections[str(exc)] += 1
            return
        except (ValueError, RecursionError):
            self.rejections["JSON"] += 1
            return
        for area, _, _, descr, _ in messages:
            if area in self.areas:
                traffic = self.areas[area]
                traffic.steps += 1
                if descr:
                    traffic.headcodes.add(descr)
                    if len(traffic.headcodes) > 5000:
                        raise ValueError


class Movement(NamedTuple):
    area: str
    origin: str
    destination: str
    headcode: str
    stamp_ms: int


def movements(value: bytes, now_ms: int) -> list[Movement]:
    """Reject a malformed batch as a whole, before counting any of it."""
    if not isinstance(value, bytes) or len(value) > _RECORD_LIMIT:
        raise _Rejected("record size or type")
    data = json.loads(value.decode())
    batch = data if isinstance(data, list) else [data]
    if not 1 <= len(batch) <= 2000:
        raise _Rejected("batch size")
    steps = []
    for item in batch:
        if not isinstance(item, dict) or len(item) != 1:
            raise _Rejected("envelope")
        kind, msg = next(iter(item.items()))
        if not isinstance(msg, dict) or any(isinstance(v, (list, dict)) for v in msg.values()):
            raise _Rejected("message shape")
        if kind in {"CB_MSG", "CC_MSG", "CT_MSG", "SF_MSG", "SG_MSG", "SH_MSG"}:
            continue
        if kind != "CA_MSG":
            raise _Rejected("message type")
        area, stamp = msg.get("area_id"), str(msg.get("time"))
        if not isinstance(area, str) or not _AREA.fullmatch(area):
            raise _Rejected("area")
        if not re.fullmatch("[0-9]{13}", stamp) or abs(int(stamp) - now_ms) > 86_400_000:
            raise _Rejected("timestamp")
        if any(not isinstance(msg.get(k), str) or not _BERTH.fullmatch(msg[k]) for k in ("from", "to")):
            raise _Rejected("berth")
        descr = msg.get("descr")
        steps.append(Movement(area, msg["from"], msg["to"],
                              descr if isinstance(descr, str) and HEADCODE.fullmatch(descr) else "", int(stamp)))
    return steps


def kafka_settings(secrets: Mapping[str, str]) -> dict:
    names = ("RDM_TD_BOOTSTRAP", "RDM_TD_USERNAME", "RDM_TD_PASSWORD", "RDM_TD_GROUP")
    if not any(name in secrets for name in names):
        return {}
    host, user, password, group = (secrets.get(name, "") for name in names)
    if not all(0 < len(v) <= 512 and v.isprintable() for v in (host, user, password, group)):
        raise ConfigError("Set all four RDM_TD_ values in the probe's secrets file or leave them out")
    if not re.fullmatch(r"(?:[a-zA-Z0-9-]{1,63}\.){1,8}confluent\.cloud:9092", host):
        raise ConfigError("RDM_TD_BOOTSTRAP must be a Confluent Cloud hostname followed by :9092")
    context = ssl.create_default_context()
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    return {
        "bootstrap_servers": host, "group_id": group,
        "security_protocol": "SASL_SSL", "ssl_context": context, "ssl_check_hostname": True,
        "sasl_mechanism": "PLAIN", "sasl_plain_username": user, "sasl_plain_password": password,
        "enable_auto_commit": False, "auto_offset_reset": "latest", "allow_auto_create_topics": False,
        "fetch_max_bytes": _RECORD_LIMIT, "max_partition_fetch_bytes": _RECORD_LIMIT,
        "receive_message_max_bytes": 2 * _RECORD_LIMIT, "max_poll_records": 100,
    }


def valid_headers(headers) -> bool:
    return len(headers) <= 32 and sum(len(k.encode()) + len(v or b"") for k, v in headers) <= 8192


def listen(areas: set[str], settings: dict) -> Sample:
    """A standalone CLI process. Kafka logs can contain the subscription group."""
    previous = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    try:
        try:
            kafka = import_module("kafka")
        except ImportError:
            raise ConfigError("Install the td extra for Kafka: mise exec -- uv sync --locked --extra td") from None
        consumer = kafka.KafkaConsumer(**settings)
        try:
            partitions = consumer.partitions_for_topic(_TOPIC)
            if not partitions:
                raise ValueError
            consumer.assign([kafka.TopicPartition(_TOPIC, p) for p in partitions])
            consumer.seek_to_end()
            sample = Sample({area: Traffic() for area in areas})
            end = time.monotonic() + 600
            while (left := end - time.monotonic()) > 0:
                for batch in consumer.poll(timeout_ms=min(1000, int(left * 1000))).values():
                    now = int(time.time() * 1000)
                    for record in batch:
                        headers = record.headers or ()
                        if not valid_headers(headers):
                            sample.records += 1
                            sample.rejections["headers"] += 1
                        else:
                            sample.add(record.value, now)
            return sample
        finally:
            consumer.close(autocommit=False)
    finally:
        logging.disable(previous)


def stream(settings: dict, seconds: int) -> Generator[list[Movement], None, None]:
    """Dashboard batches, including empty polls so the caller can stop or refresh."""
    # Never let client diagnostics (including subscription details) reach
    # the server log. Leave logging for the rest of the application alone.
    logger = logging.getLogger("kafka")
    logger.propagate = False
    if not logger.handlers:
        logger.addHandler(logging.NullHandler())
    kafka = import_module("kafka")
    consumer = kafka.KafkaConsumer(**settings)
    try:
        parts = consumer.partitions_for_topic(_TOPIC)
        if not parts or len(parts) > 32:
            raise ValueError
        assigned = [kafka.TopicPartition(_TOPIC, p) for p in parts]
        consumer.assign(assigned)
        # When the worker starts, pick up only the recent window. Never resume
        # from, or commit to, the subscription's consumer group.
        start = int((time.time() - seconds) * 1000)
        offsets = consumer.offsets_for_times(dict.fromkeys(assigned, start), timeout_ms=10000)
        for part in assigned:
            position = offsets.get(part)
            if position is None:
                consumer.seek_to_end(part)
            else:
                consumer.seek(part, position.offset)
        while True:
            messages = []
            for batch in consumer.poll(timeout_ms=1000).values():
                now = int(time.time() * 1000)
                for record in batch:
                    if not valid_headers(record.headers or ()):
                        continue
                    try:
                        messages.extend(movements(record.value, now))
                    except (ValueError, RecursionError):
                        continue
            yield messages
    finally:
        consumer.close(autocommit=False)
