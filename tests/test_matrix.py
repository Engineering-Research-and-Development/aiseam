"""Every context provider × every time-series source (5 × 8 = 40 combinations; CSV twice: folder and S3).

For each combination the test plugs the two adapters in through the REST API (exactly what the
GUI does), waits for AISEAM to re-bind and re-ingest, then checks five aggregates over a fixed hour
against the independent reference computed from the plant generator:
time-weighted average, counter increase, share of time in a state, max of one field of a
multi-field signal grouped by line, and average heart rate of an operator (if on shift).

Run:  pytest -q tests/test_matrix.py            (≈ 7-10 minutes)
      AISEAM_MATRIX="yaml,opcua" pytest ...       (only some context providers)
"""
from __future__ import annotations

import os
import time

import pytest

from tests import reference as ref
from tests.conftest import API, SIM

CONTEXTS = ["uns-kg", "opcua", "aas", "ngsi-ld", "yaml"]
SOURCES = ["clawdite", "influxdb", "timescaledb", "opcua-ha", "kafka", "ngsi-ld-temporal", "csv", "csv-s3"]
# a label in SOURCES -> adapter type and configuration overrides
SOURCE_TYPES = {"csv-s3": ("csv", {"storage": "s3"})}
ONLY = [x for x in os.getenv("AISEAM_MATRIX", "").split(",") if x]
H = 3_600_000
NOW = int(time.time() * 1000)
T0 = NOW // H * H - 2 * H          # a closed hour, well inside the re-ingested history
T1 = T0 + H
L1 = "demo/plant/assembly/line-1"
RESULTS: dict[tuple[str, str], str] = {}


@pytest.fixture(scope="module", autouse=True)
def matrix_setup(c):
    saved = c.get(f"{API}/adapters").json()
    settings = c.get(f"{API}/settings").json()
    c.put(f"{API}/settings", json={"interval_s": 3, "initial_backfill_h": 4})
    c.post(f"{SIM}/state", json={"robot9": False})
    yield
    # restore the adapters and settings found before the test
    for k in ("context", "source"):
        for a in c.get(f"{API}/adapters").json()[k]:
            c.delete(f"{API}/adapters/{a['id']}")
        for a in saved[k]:   # configuration too (e.g. CSV on S3), without the masked secrets: their defaults apply
            cfg = {n: v for n, v in (a.get("config") or {}).items() if not (isinstance(v, str) and set(v) <= {"•", "*"} and v)}
            c.post(f"{API}/adapters", json={"kind": a["kind"], "type": a["type"], "name": a["name"], "enabled": a["enabled"],
                                            "config": cfg})
    c.put(f"{API}/settings", json=settings)
    print("\n\n" + table())


def table() -> str:
    w = max(len(s) for s in SOURCES) + 2
    rows = ["context \\ source".ljust(18) + "".join(s.ljust(w) for s in SOURCES)]
    for cx in CONTEXTS:
        rows.append(cx.ljust(18) + "".join(RESULTS.get((cx, s), "-").ljust(w) for s in SOURCES))
    return "\n".join(rows)


def plug(c, context: str, source: str):
    cur = c.get(f"{API}/adapters").json()
    for a in cur["context"] + cur["source"]:
        c.delete(f"{API}/adapters/{a['id']}")
    ci = c.post(f"{API}/adapters", json={"kind": "context", "type": context}).json()
    stype, cfg = SOURCE_TYPES.get(source, (source, None))
    si = c.post(f"{API}/adapters", json={"kind": "source", "type": stype, **({"config": cfg} if cfg else {})}).json()
    return ci["id"], si["id"]


def wait_bound(c, sid: str, timeout=120):
    t0 = time.time()
    seen_cycle = None
    while time.time() - t0 < timeout:
        st = c.get(f"{API}/status").json()
        b = st["binding"]
        if b.get("per_source") == {sid: 36} and b.get("leaves") == 36 and st["ingest"]["coverage"]["streams"] == 36 \
                and (st["ingest"]["coverage"]["from"] or 1e20) <= T0:
            if seen_cycle is None:
                seen_cycle = st["ingest"]["at"]
            elif st["ingest"]["at"] != seen_cycle:      # one complete cycle after the binding
                return st
        time.sleep(1)
    raise AssertionError(f"not bound within {timeout}s: {c.get(f'{API}/context/binding').json()['summary']}")


def rows(c, defn):
    r = c.post(f"{API}/aggregations/preview", params={"from": T0, "to": T1 - 1}, json=defn).json()
    assert r["plan"]["ok"], r["plan"]["errors"]
    return {(x["window_start"], x["grp"]): x["value"] for x in r["rows"] if x["window_end"] <= T1}


@pytest.mark.parametrize("context,source", [(cx, s) for cx in CONTEXTS for s in SOURCES if not ONLY or cx in ONLY])
def test_combination(c, context, source):
    RESULTS[(context, source)] = "FAIL"
    _, sid = plug(c, context, source)
    st = wait_bound(c, sid)
    assert st["series"] == 44

    h = c.post(f"{API}/binding/health/probe", json={}).json()          # every leaf answers through this source
    assert h["summary"]["leaves"] == 36 and h["summary"]["aligned"] == 36, (h["summary"], h["codes"])
    assert all(r["state"] in ("ok", "stale") and r["code"] for r in h["rows"]), [r for r in h["rows"] if r["state"] not in ("ok", "stale")][:3]
    mp = c.get(f"{API}/binding/map").json()                             # every source names its points
    assert len(mp["rows"]) == 36 and all(r["point"].get("label") and r["point"].get("parts") for r in mp["rows"])

    got = rows(c, {"name": "m_twa", "select": f"{L1}/cell-1/robot-1/temperature", "function": "twa",
                   "window": {"type": "fixed", "size": "15m"}, "group_by": "series"})
    assert len(got) == 4
    for (a, _), v in got.items():
        assert v == pytest.approx(ref.twa("robot-1", "temperature", "temp", a, a + 15 * 60_000), rel=1e-9)

    got = rows(c, {"name": "m_delta", "select": f"{L1}/cell-1/press-1/energy", "function": "delta",
                   "window": {"type": "fixed", "size": "1h"}, "group_by": "series"})
    assert list(got.values()) == [pytest.approx(ref.delta("press-1", "energy", "kwh", T0, T1), abs=1e-6)]

    got = rows(c, {"name": "m_ratio", "select": f"{L1}/cell-1/robot-1/status", "function": "ratio_in",
                   "params": {"state": "RUNNING"}, "window": {"type": "fixed", "size": "1h"}, "group_by": "series"})
    assert list(got.values()) == [pytest.approx(ref.ratio_in("robot-1", "status", "status", "RUNNING", T0, T1), rel=1e-9)]

    got = rows(c, {"name": "m_vib", "select": "demo/plant/assembly/+/+/+/vibration", "field": "acc-x",
                   "function": "max", "window": {"type": "fixed", "size": "1h"}, "group_by": "line"})
    assert got[(T0, L1)] == pytest.approx(ref.max_of(["robot-1", "robot-2"], "vibration", "acc_x", T0, T1))
    assert got[(T0, "demo/plant/assembly/line-2")] == pytest.approx(ref.max_of(["robot-3", "robot-4"], "vibration", "acc_x", T0, T1))

    expect = ref.avg("operator-1", "heart-rate", "hr", T0, T1)
    got = rows(c, {"name": "m_hr", "select": f"{L1}/cell-1/operator-1/heart-rate", "function": "avg",
                   "window": {"type": "fixed", "size": "1h"}, "group_by": "series"})
    if expect is None:
        assert not got
    else:
        assert list(got.values()) == [pytest.approx(expect, rel=1e-9)]
    RESULTS[(context, source)] = "ok"
