"""Unit tests of the CSV source (no simulator needed): S3 request signing, wide files that grow,
long files with a tag column, naive timestamps in a time zone.

    pytest -q tests/test_csv_source.py
"""
from __future__ import annotations

import os
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from aiseam.adapters.base import ContextNode
from aiseam.adapters.source.csv_files import CsvFiles, sigv4_headers


@pytest.fixture(scope="session", autouse=True)
def ready():
    """Unit tests: no running AISEAM needed (overrides the wait in conftest.py)."""


def test_sigv4_matches_botocore():
    # reference value computed with botocore's S3SigV4Auth for the same request
    h = sigv4_headers("GET", "127.0.0.1:9000", "/plant-data/robot-1/vibration/2026-12-21.csv", {}, {"range": "bytes=100-"},
                      "AKIDEXAMPLE", "wJalrXUtnFEMI/K7MDENG+bPxRfiCYEXAMPLEKEY", "eu-south-1", amz_date="20261221T101500Z")
    assert h["authorization"].endswith("Signature=9b26a5ce24b338302c9267e5e1ae3c04abce38982dfa24930328906bb604fccf")
    assert "SignedHeaders=host;range;x-amz-content-sha256;x-amz-date" in h["authorization"]


def _leaf(asset, signal):
    return ContextNode(f"a/b/{asset}/{signal}", signal, "measurement"), {"asset": asset, "signal": signal}


def test_wide_files_that_grow(tmp_path):
    d = tmp_path / "press-1" / "temperature"
    d.mkdir(parents=True)
    f = d / "2026-12-21.csv"
    f.write_text("timestamp,temp [°C]\n2026-12-21T10:00:00Z,60.5\n2026-12-21T10:00:15Z,61\n", encoding="utf-8")
    src = CsvFiles("t", {"storage": "folder", "folder": str(tmp_path)})
    addr = src.bind(*_leaf("press-1", "temperature"))
    assert addr == {"file": "press-1/temperature/*.csv"}
    assert src.bind(*_leaf("press-9", "temperature")) is None
    assert src.describe(addr) == {"fields": {"temp": "NUMBER"}, "unit": {"temp": "°C"}}      # unit from the header
    t0 = int(datetime(2026, 12, 21, 10, tzinfo=ZoneInfo("UTC")).timestamp() * 1000)
    rows = [r for p in src.read(addr, ["temp"], t0, t0 + 3_600_000) for r in p]
    assert [(r["timestamp"] - t0, r["temp"]) for r in rows] == [(0, "60.5"), (15_000, "61")]
    # a logger appends half a line: it is read once complete, without reading the file again from the start
    with open(f, "a") as fh:
        fh.write("2026-12-21T10:00:30Z,6")
    src._list_cache = (0.0, [])
    assert src.last(addr, ["temp"])[0]["temp"] == "61"
    with open(f, "a") as fh:
        fh.write("2.25\n")
    src._list_cache = (0.0, [])
    assert src.last(addr, ["temp"], 2) == [{"timestamp": t0 + 15_000, "temp": "61"}, {"timestamp": t0 + 30_000, "temp": "62.25"}]
    # a file of another day is skipped when outside the range, and read when inside
    (d / "2026-12-19.csv").write_text("timestamp,temp [°C]\n2026-12-19T08:00:00Z,50\n", encoding="utf-8")
    src._list_cache = (0.0, [])
    assert len([r for p in src.read(addr, ["temp"], t0, t0 + 3_600_000) for r in p]) == 3
    assert len([r for p in src.read(addr, ["temp"], t0 - 3 * 86_400_000, t0 + 3_600_000) for r in p]) == 4
    assert src.probe(addr, ["temp"])["state"] == "ok"
    assert src.probe({"file": "nothing/*.csv"}, ["temp"])["code"] == "NoMatchingFile"


def test_long_layout_with_fields(tmp_path):
    (tmp_path / "exports").mkdir()
    (tmp_path / "exports" / "line-1.csv").write_text(
        "time;tag;field;value\n"
        "1797840000;robot-1.vibration;acc_x;0.1\n"
        "1797840000;robot-2.vibration;acc_x;0.7\n"
        "1797840000;robot-1.vibration;acc_y;0.2\n"
        "1797840015;robot-1.vibration;acc_x;0.3\n"
        "1797840015;robot-1.vibration;acc_y;0.4\n")
    src = CsvFiles("t", {"storage": "folder", "folder": str(tmp_path), "layout": "long", "file_template": "exports/*.csv",
                         "timestamp_column": "time", "delimiter": ";"})
    assert [k for k, _ in src.ADDRESS] == ["file", "key"]
    addr = src.bind(*_leaf("robot-1", "vibration"))
    assert addr == {"file": "exports/*.csv", "key": "robot-1.vibration"}
    assert src.bind(*_leaf("robot-3", "vibration")) is None
    assert src.describe(addr) == {"fields": {"acc_x": "NUMBER", "acc_y": "NUMBER"}}
    rows = [r for p in src.read(addr, ["acc_x", "acc_y"], 1797840000000, 1797840015000) for r in p]
    assert rows == [{"timestamp": 1797840000000, "acc_x": "0.1", "acc_y": "0.2"},
                    {"timestamp": 1797840015000, "acc_x": "0.3", "acc_y": "0.4"}]
    assert src.point(addr)["label"].endswith("exports/*.csv · tag robot-1.vibration")


def test_naive_timestamps_in_a_time_zone(tmp_path):
    os.makedirs(tmp_path / "p")
    (tmp_path / "p" / "s.csv").write_text("timestamp,v\n2026-07-01 08:00:00,1\n")
    src = CsvFiles("t", {"storage": "folder", "folder": str(tmp_path), "file_template": "{asset}/{signal}.csv",
                         "timezone": "Europe/Rome"})
    addr = src.bind(*_leaf("p", "s"))
    r = src.last(addr, ["v"])[0]
    assert r["timestamp"] == int(datetime(2026, 7, 1, 6, tzinfo=ZoneInfo("UTC")).timestamp() * 1000)   # CEST = UTC+2
