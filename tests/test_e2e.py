"""End-to-end tests against a running AISEAM + simulators (python run_all.py, then pytest -q tests/test_e2e.py).

They work with whatever adapters are plugged in, and check that:
- aggregate numbers match an independent recomputation from the plant generator;
- a context change (robot-9 added/removed) adds/removes series, generated routes and recomputations;
- the MCP server works with a real client (static and generated tools, define/delete by an agent);
- the plant name is stored, served by REST and given to MCP agents;
- the binding map shows, for every leaf, its source, the point on it, the rule and the series
  (with the default setup: energy meters on InfluxDB, wearables on TimescaleDB, vibration on CSV files in S3);
- binding health probes every leaf and reports the source's own answer (and, with UNS KG + Clawdite,
  that drift, a renamed entity and an outage show up as unbound / 404 / 503 on Clawdite only, then clear);
- alarm rules on a signal and on an aggregation fire, are acknowledged and end, and the same alarms are
  served by REST, by MCP and as retained MQTT messages (cleared with an empty message when they end).
"""
from __future__ import annotations

import asyncio
import json
import time

import pytest

from tests.conftest import API, ROOT, SIM
from tests import reference as ref

BASE = "demo/plant/assembly/line-1/cell-1"
MIN = 60_000


def preview(c, defn, a, b, grp=None):
    r = c.post(f"{API}/aggregations/preview", params={"from": a, "to": b}, json=defn)
    r.raise_for_status()
    body = r.json()
    assert body["plan"]["ok"], body["plan"]["errors"]
    rows = [x for x in body["rows"] if x["window_start"] == a and (grp is None or x["grp"] == grp)]
    assert len(rows) == 1, rows
    return rows[0]["value"]


def window(minutes):
    now = int(time.time() * 1000)
    a = (now // (minutes * MIN)) * minutes * MIN - 2 * minutes * MIN   # a closed window in the recent past
    return a, a + minutes * MIN


def test_twa_and_avg_match_reference(c):
    a, b = window(15)
    path = f"{BASE}/robot-1/temperature"
    w = {"type": "fixed", "size": "15m"}
    got = preview(c, {"name": "t_twa", "select": path, "function": "twa", "window": w, "group_by": "series"}, a, b)
    assert got == pytest.approx(ref.twa("robot-1", "temperature", "temp", a, b), rel=1e-9)
    got = preview(c, {"name": "t_avg", "select": path, "function": "avg", "window": w, "group_by": "series"}, a, b)
    assert got == pytest.approx(ref.avg("robot-1", "temperature", "temp", a, b), rel=1e-9)


def test_counter_delta_matches_reference(c):
    a, b = window(60)
    got = preview(c, {"name": "t_delta", "select": f"{BASE}/press-1/energy", "function": "delta",
                      "window": {"type": "fixed", "size": "1h"}, "group_by": "series"}, a, b)
    assert got == pytest.approx(ref.delta("press-1", "energy", "kwh", a, b), abs=1e-6)


def test_state_ratio_matches_reference(c):
    a, b = window(60)
    got = preview(c, {"name": "t_ratio", "select": f"{BASE}/robot-1/status", "function": "ratio_in",
                      "params": {"state": "RUNNING"}, "window": {"type": "fixed", "size": "1h"}, "group_by": "series"}, a, b)
    assert got == pytest.approx(ref.ratio_in("robot-1", "status", "status", "RUNNING", a, b), rel=1e-9)


def test_group_by_line_merges_partials(c):
    a, b = window(60)
    sel = "demo/plant/assembly/line-1/+/+/temperature"
    assert len(c.get(f"{API}/context/resolve", params={"selector": sel}).json()) == 4
    got = preview(c, {"name": "t_max", "select": sel, "function": "max", "window": {"type": "fixed", "size": "1h"},
                      "group_by": "line"}, a, b)
    assert got == pytest.approx(ref.max_of(["robot-1", "press-1", "robot-2", "press-2"], "temperature", "temp", a, b))


def test_multi_field_signal(c):
    a, b = window(60)
    got = preview(c, {"name": "t_vib", "select": "demo/plant/assembly/line-1/+/+/vibration", "field": "acc-x",
                      "function": "max", "window": {"type": "fixed", "size": "1h"}, "group_by": "line"}, a, b)
    assert got == pytest.approx(ref.max_of(["robot-1", "robot-2"], "vibration", "acc_x", a, b))


def test_validation_blocks_wrong_semantics(c):
    p = c.post(f"{API}/aggregations/plan", json={
        "name": "bad_one", "select": "demo/plant/assembly/+/+/+/temperature", "function": "delta",
        "window": {"type": "fixed", "size": "1h"}}).json()
    assert not p["ok"] and any("counter" in e for e in p["errors"])


def test_crud_versioning_and_generated_route(c):
    name = "test_crud_temp"
    c.delete(f"{API}/aggregations/{name}")
    d = {"name": name, "title": "Test", "select": f"{BASE}/+/temperature", "function": "max",
         "window": {"type": "fixed", "size": "1h"}, "group_by": "cell", "backfill": "6h"}
    assert c.post(f"{API}/aggregations", json=d).status_code == 201
    for _ in range(40):
        r = c.get(f"{API}/agg/{name}")
        if r.status_code == 200 and r.json()["count"]:
            break
        time.sleep(1)
    assert r.status_code == 200 and r.json()["count"] > 0
    assert f"/api/v1/agg/{name}" in c.get(f"{ROOT}/openapi.json").json()["paths"]
    d["window"]["size"] = "30m"
    assert c.put(f"{API}/aggregations/{name}", json=d).json()["version"] == 2
    assert c.delete(f"{API}/aggregations/{name}").status_code == 200
    assert c.get(f"{API}/agg/{name}").status_code == 404


def test_dynamic_context_membership(c):
    leaf = "demo/plant/assembly/line-2/cell-2/robot-9"
    route = f"{API}/data/{leaf}/temperature"

    def wait(cond, n=60):
        for _ in range(n):
            if cond():
                return True
            time.sleep(1)
        return False
    c.post(f"{SIM}/state", json={"robot9": False})
    assert wait(lambda: not c.get(f"{API}/context/resolve", params={"selector": leaf}).json())
    before = c.get(f"{API}/status").json()["series"]
    c.post(f"{SIM}/state", json={"robot9": True})
    assert wait(lambda: c.get(f"{API}/status").json()["series"] == before + 6)   # temperature, energy, status, 3 vibration
    assert wait(lambda: c.get(route, params={"last": 3}).status_code == 200, 20)
    c.post(f"{SIM}/state", json={"robot9": False})
    assert wait(lambda: c.get(route, params={"last": 3}).status_code == 404)


def test_mcp_end_to_end():
    from mcp import Client

    async def go():
        async with Client(f"{ROOT}/mcp") as m:
            names = {t.name for t in (await m.list_tools()).tools}
            assert {"context_search", "get_history", "query_aggregate", "define_aggregation", "data_sources"} <= names
            assert "agg__line_temperature_15m" in names
            r = await m.call_tool("get_history", {"path": f"{BASE}/robot-1/temperature", "range": "6h", "max_points": 50})
            assert not r.is_error
            r = await m.call_tool("get_history", {"path": "does/not/exist", "last": 3})
            assert r.is_error and "context_search" in r.content[0].text   # the model reads why and corrects itself
            await m.call_tool("delete_aggregation", {"name": "agent_fault_1h"})
            d = {"name": "agent_fault_1h", "title": "FAULT per line", "select": "demo/plant/assembly/+/+/+/status",
                 "function": "ratio_in", "params": {"state": "FAULT"}, "window": {"type": "fixed", "size": "1h"},
                 "group_by": "line", "backfill": "6h"}
            r = await m.call_tool("define_aggregation", {"definition": d, "dry_run": True})
            assert not r.is_error and json.loads(r.content[0].text)["plan"]["ok"]
            r = await m.call_tool("define_aggregation", {"definition": d, "dry_run": False})
            assert not r.is_error and json.loads(r.content[0].text)["tool"] == "agg__agent_fault_1h"
        await asyncio.sleep(3)
        async with Client(f"{ROOT}/mcp") as m:
            assert "agg__agent_fault_1h" in {t.name for t in (await m.list_tools()).tools}
            assert not (await m.call_tool("agg__agent_fault_1h", {"last": 2})).is_error
            assert not (await m.call_tool("delete_aggregation", {"name": "agent_fault_1h"})).is_error
            assert (await m.call_tool("delete_aggregation", {"name": "line_energy_per_shift"})).is_error  # not the agent's
        async with Client(f"{ROOT}/mcp") as m:
            assert "agg__agent_fault_1h" not in {t.name for t in (await m.list_tools()).tools}

    asyncio.run(go())


def _probe(c, rebind=False):
    r = c.post(f"{API}/binding/health/probe", json={"rebind": rebind})
    r.raise_for_status()
    return r.json()


def test_binding_health_reports_every_leaf(c):
    h = _probe(c)
    s = h["summary"]
    assert s["leaves"] > 0
    assert s["error"] == 0 and s["unbound"] == 0, [r for r in h["rows"] if r["state"] in ("error", "unbound")][:3]
    assert s["aligned"] == s["leaves"]
    for r in h["rows"]:
        assert r["state"] in ("ok", "stale"), r
        assert r["code"], r                                     # the source's own answer: "200 OK", "Good", "OK"
        assert r["ms"] is not None and r["last_ts"], r
    one = h["rows"][0]["path"]
    leaf = c.get(f"{API}/binding/health/leaf", params={"path": one}).json()
    assert leaf["row"]["path"] == one and leaf["history"]
    assert c.get(f"{API}/binding/health/leaf", params={"path": "demo/nowhere"}).status_code == 404


def test_binding_faults_show_misalignment(c):
    a = c.get(f"{API}/adapters").json()
    srcs = [x["type"] for x in a["source"] if x["enabled"]]
    if [x["type"] for x in a["context"] if x["enabled"]] != ["uns-kg"] or "clawdite" not in srcs:
        pytest.skip("faults are simulated on the UNS Knowledge Graph + Clawdite preset")

    def wait_for(cond, n=40):
        for _ in range(n):
            h = _probe(c, rebind=True)
            if cond(h):
                return h
            time.sleep(1.5)
        pytest.fail(f"condition not met: {h['summary']} {h['codes']}")

    by = lambda h: {r["path"]: r for r in h["rows"]}
    base = by(_probe(c))
    on_claw = {p for p, r in base.items() if r["source_type"] == "clawdite"}
    press2 = {p for p in base if p.startswith("demo/plant/assembly/line-1/cell-2/press-2/")}
    if len(srcs) > 1:   # the graph routes energy meters and wearables elsewhere: they must not be affected
        assert {p for p in base if p.endswith("/energy")} <= set(base) - on_claw
    try:
        c.post(f"{API}/sim/faults", json={"drift": True, "rename": True}).raise_for_status()
        renamed = press2 & on_claw
        h = wait_for(lambda h: h["summary"]["unbound"] == 1 and h["summary"]["error"] == len(renamed))
        rows = by(h)
        drift = rows["demo/plant/assembly/line-1/cell-1/robot-1/pressure"]
        assert drift["state"] == "unbound" and drift["code"] == "404 Not Found"
        for p in renamed:
            r = rows[p]
            assert r["state"] == "error" and r["code"] == "404 Not Found" and "/hdm/" in r["request"], r
        for p in press2 - on_claw:      # same asset, other store: still answering
            assert rows[p]["state"] in ("ok", "stale"), rows[p]
        c.post(f"{API}/sim/faults", json={"drift": False, "rename": False, "outage": True}).raise_for_status()
        h = wait_for(lambda h: h["summary"]["error"] == len(on_claw))
        rows = by(h)
        assert {p for p, r in rows.items() if r["state"] == "error"} == on_claw
        assert {r["code"] for r in rows.values() if r["state"] == "error"} == {"503 Service Unavailable"}
        r = c.get(f"{API}/series/current", params={"path": f"{BASE}/robot-1/temperature"})
        assert r.status_code == 502 and r.json()["source_code"] == "503 Service Unavailable"
    finally:
        c.post(f"{API}/sim/faults", json={"reset": True})
    h = wait_for(lambda h: h["summary"]["aligned"] == h["summary"]["leaves"] and h["summary"]["unbound"] == 0)
    assert "demo/plant/assembly/line-1/cell-1/robot-1/pressure" not in by(h)


def test_plant_name(c):
    before = c.get(f"{API}/plant").json()
    try:
        r = c.put(f"{API}/plant", json={"name": "  Demo   assembly plant "})
        assert r.status_code == 200 and r.json() == {"name": "Demo assembly plant"}
        assert c.get(f"{API}/status").json()["plant"]["name"] == "Demo assembly plant"
        assert c.put(f"{API}/plant", json={"name": "x" * 81}).status_code == 422
        from mcp import Client

        async def schema():
            async with Client(f"{ROOT}/mcp") as m:
                r = await m.call_tool("context_schema", {})
                assert not r.is_error
                return json.loads(r.content[0].text)
        out = asyncio.run(schema())
        assert out["plant"] == "Demo assembly plant" and out["levels"]
    finally:
        c.put(f"{API}/plant", json={"name": before.get("name", "")})
    # adapters are context providers and sources only: outputs (REST, MCP, MQTT alarms) are not adapters
    assert set(c.get(f"{API}/adapters").json()) == {"context", "source"}
    assert all(t["kind"] in ("context", "source") for t in c.get(f"{API}/adapters/types").json()["types"])


def test_binding_map(c):
    m = c.get(f"{API}/binding/map").json()
    assert m["sources"] and all(s["rule"] for s in m["sources"])
    rows = {r["path"]: r for r in m["rows"]}
    assert len(rows) == _probe(c)["summary"]["leaves"] - len(m["unbound"])
    for r in rows.values():
        assert r["source"] and r["point"]["label"] and r["point"]["parts"] and r["fields"], r
    leaf = f"{BASE}/robot-1/vibration"
    d = c.get(f"{API}/binding/map/leaf", params={"path": leaf}).json()
    assert d["point"]["label"] == rows[leaf]["point"]["label"] and d["why"]
    assert [f["field"] for f in d["fields"]] == ["acc_x", "acc_y", "acc_z"]
    assert [f["series"] for f in d["fields"]] == [f"{leaf}/acc-x", f"{leaf}/acc-y", f"{leaf}/acc-z"]
    assert all(v for r in d["rule"] for v in r["values"])            # every template resolved for this leaf
    if any(s["type"] == "influxdb" for s in m["sources"]):           # the graph sends energy meters to InfluxDB
        e = rows[f"{BASE}/robot-1/energy"]
        assert e["source_type"] == "influxdb" and e["point"]["label"] == "energy WHERE asset='robot-1'"
        de = c.get(f"{API}/binding/map/leaf", params={"path": f"{BASE}/robot-1/energy"}).json()
        assert "dataSource" in de["why"] and de["variables"] == {"signal": "energy", "asset": "robot-1"}
    if any(s["type"] == "timescaledb" for s in m["sources"]):        # ...and operator wearables to TimescaleDB
        w = rows[f"{BASE}/operator-1/fatigue"]
        assert w["source_type"] == "timescaledb" and w["point"]["label"] == "telemetry WHERE asset='operator-1' AND signal='fatigue'"
    if any(s["type"] == "csv" for s in m["sources"]):                # ...and robot vibration to CSV exports
        v = rows[f"{BASE}/robot-1/vibration"]
        assert v["source_type"] == "csv" and v["point"]["label"].endswith("robot-1/vibration/*.csv")
        assert [f["field"] for f in v["fields"]] == ["acc_x", "acc_y", "acc_z"]
    assert c.get(f"{API}/binding/map/leaf", params={"path": "demo"}).status_code == 404
    # the context page and the adapters page show the same point
    assert c.get(f"{API}/context/binding").json()["series"][0]["point"]["label"]


def test_manual_mapping(c):
    """A leaf can be mapped by hand: to another source with its rule, or to a typed point; then reverted."""
    m = c.get(f"{API}/binding/map").json()
    if len(m["sources"]) < 2:
        pytest.skip("needs two sources")
    leaf = f"{BASE}/robot-1/temperature"
    row = next(r for r in m["rows"] if r["path"] == leaf)
    other = next(s for s in m["sources"] if s["id"] != row["source_id"] and s["address_fields"])
    keys = [f["key"] for f in other["address_fields"]]
    # a test never saves; a proposal comes from the other source's rule (or says there is none)
    t = c.post(f"{API}/binding/map/test", json={"path": leaf, "source_id": other["id"]}).json()
    assert "state" in t and c.get(f"{API}/binding/overrides").json() == []
    # an incomplete typed point is refused
    r = c.put(f"{API}/binding/overrides", json={"path": leaf, "source_id": other["id"], "address": {keys[0]: "x"}} if len(keys) > 1
              else {"path": leaf, "source_id": "nope"})
    assert r.status_code == 422
    # map it by hand to its current source with the current point: same series, marked manual
    r = c.put(f"{API}/binding/overrides", json={"path": leaf, "source_id": row["source_id"], "address": row["address"]}, timeout=30)
    assert r.status_code == 200, r.text
    d = r.json()["leaf"]
    assert d["manual"] and d["why"].startswith("set by hand") and d["point"]["label"] == row["point"]["label"]
    m2 = c.get(f"{API}/binding/map").json()
    assert m2["manual"] == 1 and next(x for x in m2["rows"] if x["path"] == leaf)["manual"]
    # a typed point the source does not have: the leaf stays manual, and its answer says so
    bad = {k: "does-not-exist" for k in keys}
    r = c.put(f"{API}/binding/overrides", json={"path": leaf, "source_id": other["id"], "address": bad}, timeout=30)
    assert r.status_code == 200
    d = r.json()["leaf"]
    assert d["manual"] and (d["answer"].get("state") in ("error", "empty") or d["point"] is None or not d["fields"])
    # revert: bound by the rules again, to the same point as before
    r = c.delete(f"{API}/binding/overrides", params={"path": leaf}, timeout=30)
    assert r.status_code == 200 and not r.json()["leaf"]["manual"]
    assert r.json()["leaf"]["point"]["label"] == row["point"]["label"]
    assert c.get(f"{API}/binding/overrides").json() == []
    assert c.delete(f"{API}/binding/overrides", params={"path": leaf}).status_code == 404


def _wait(fn, timeout=40, step=1.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        v = fn()
        if v:
            return v
        time.sleep(step)
    return None


def test_alarms_rest_mcp_mqtt(c):
    import paho.mqtt.client as mqtt
    from mcp import Client
    leaf = f"{BASE}/press-1/temperature"
    name = "e2e_press1_temperature"
    c.delete(f"{API}/alarms/rules/{name}")
    cfg = c.get(f"{API}/alarms/mqtt").json()
    assert cfg["connected"], cfg
    prefix, host, port = cfg["config"]["prefix"], cfg["config"]["host"], cfg["config"]["port"]
    seen: dict[str, bytes] = {}
    sub = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="e2e-alarms")
    sub.on_message = lambda _c, _u, m: seen.__setitem__(m.topic, m.payload)
    sub.connect(host, port)
    sub.subscribe(f"{prefix}/#", qos=1)
    sub.loop_start()
    try:
        # a limit no temperature can miss, on one signal: one alarm
        rule = {"name": name, "title": "e2e: press-1 temperature", "target": "signal", "select": leaf,
                "condition": "gt", "threshold": -1000, "severity": "critical", "message": "{subject} at {value} {unit}"}
        p = _wait(lambda: (lambda x: x if x["would_fire"] else None)(c.post(f"{API}/alarms/rules/preview", json=rule).json()))
        assert p and p["subjects"] == 1 and p["would_fire"] == 1
        assert c.post(f"{API}/alarms/rules", json=rule).status_code == 201
        assert c.post(f"{API}/alarms/rules", json=rule).status_code == 400          # same name twice
        a = _wait(lambda: next(iter(c.get(f"{API}/alarms", params={"rule": name}).json()["alarms"]), None))
        assert a and a["state"] == "active" and not a["acked"] and a["severity"] == "critical"
        assert a["subject"] == leaf and a["note"].startswith(leaf) and a["value"] is not None
        topic = f"{prefix}/active/{name}/{leaf}"
        assert _wait(lambda: seen.get(topic)), sorted(seen)
        assert json.loads(seen[topic])["id"] == a["id"]
        assert _wait(lambda: seen.get(f"{prefix}/summary"))

        # MCP: the same alarm, then acknowledged by the agent
        async def mcp_side():
            async with Client(f"{ROOT}/mcp") as m:
                r = json.loads((await m.call_tool("get_active_alarms", {"severity": "critical"})).content[0].text)
                assert any(x["id"] == a["id"] for x in r["alarms"])
                r = json.loads((await m.call_tool("acknowledge_alarm", {"alarm_ids": [a["id"]], "comment": "e2e"})).content[0].text)
                assert r["acknowledged"] == [a["id"]]
                r = json.loads((await m.call_tool("define_alarm_rule", {"definition": {**rule, "name": "e2e_agent_rule"}})).content[0].text)
                assert r["dry_run"] and r["watches"] == 1 and r["would_fire_now"] == 1
        asyncio.run(mcp_side())
        a2 = c.get(f"{API}/alarms", params={"rule": name}).json()["alarms"][0]
        assert a2["acked"] and a2["acked_by"] == "agent (MCP)"
        assert not c.get(f"{API}/alarms/rules/e2e_agent_rule").is_success      # the dry run saved nothing

        # a limit nothing reaches: the acknowledged alarm ends; its retained topic is emptied
        assert c.put(f"{API}/alarms/rules/{name}", json={**rule, "threshold": 1e9}).status_code == 200
        assert _wait(lambda: not c.get(f"{API}/alarms", params={"rule": name}).json()["alarms"])
        assert _wait(lambda: seen.get(topic) == b"")
        ev = [e["event"] for e in c.get(f"{API}/alarms/history", params={"rule": name}).json()]
        assert ev[:3] == ["normal", "acknowledged", "raised"], ev

        # an alarm back to normal before anyone acknowledged it stays listed until acknowledged
        c.put(f"{API}/alarms/rules/{name}", json={**rule, "threshold": -1000})
        a3 = _wait(lambda: next(iter(c.get(f"{API}/alarms", params={"rule": name}).json()["alarms"]), None))
        c.put(f"{API}/alarms/rules/{name}", json={**rule, "threshold": 1e9})
        a4 = c.get(f"{API}/alarms", params={"rule": name}).json()["alarms"][0]
        assert a4["id"] == a3["id"] and a4["state"] == "returned" and not a4["acked"]
        assert c.post(f"{API}/alarms/ack", json={"ids": [a4["id"]], "by": "e2e"}).json()["acknowledged"] == [a4["id"]]
        assert not c.get(f"{API}/alarms", params={"rule": name}).json()["alarms"]

        # an aggregation rule: one alarm per group; the aggregation cannot be deleted while it is watched
        agg_rule = {"name": "e2e_agg_rule", "target": "aggregation", "aggregation": "line_temperature_15m",
                    "condition": "gt", "threshold": -1000, "severity": "low"}
        assert c.post(f"{API}/alarms/rules", json=agg_rule).status_code == 201
        groups = _wait(lambda: c.get(f"{API}/alarms", params={"rule": "e2e_agg_rule"}).json()["alarms"])
        assert groups and len(groups) == len({g["subject"] for g in groups}) >= 2
        assert c.delete(f"{API}/aggregations/line_temperature_15m").status_code == 409
    finally:
        for n in (name, "e2e_agg_rule", "e2e_agent_rule"):
            c.delete(f"{API}/alarms/rules/{n}")
        sub.loop_stop()
        sub.disconnect()
    assert not c.get(f"{API}/alarms", params={"rule": "e2e_agg_rule"}).json()["alarms"]
