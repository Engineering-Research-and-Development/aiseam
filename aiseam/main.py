"""AISEAM — REST API, runtime-generated API, MCP server and GUI in one service.

Run:  uvicorn aiseam.main:app --port 8000
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import time

import httpx
from fastapi import Body, FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse
from fastapi.routing import APIRoute
from fastapi.staticfiles import StaticFiles

from aiseam import windows
from aiseam.adapters.instances import Instances
from aiseam.adapters.base import ContextNode, MissingVariable, error_code, render
from aiseam.aggregations import AggregationDef, public_rows
from aiseam.alarms import AlarmRule
from aiseam.catalog import leaf_variables
from aiseam.events import events, jobs
from aiseam.history import current, history
from aiseam.mcp_server import build_mcp
from aiseam.runtime import Runtime

WEB = os.path.join(os.path.dirname(__file__), "web")
SELF_URL = os.getenv("AISEAM_SELF_URL", "http://127.0.0.1:8000")
PUBLIC_URL = os.getenv("AISEAM_PUBLIC_URL", SELF_URL)
SIM_CONTROL_URL = os.getenv("AISEAM_SIM_CONTROL_URL", "http://127.0.0.1:8010")
MASK = "••••••"
VERSION = "0.2.0"

rt = Runtime()
mcp = build_mcp(rt)
for noisy in ("httpx", "mcp", "mcp.server", "mcp.client", "asyncua", "kafka"):
    logging.getLogger(noisy).setLevel(logging.WARNING)
mcp_app = mcp.streamable_http_app(streamable_http_path="/mcp", stateless_http=True, json_response=True,
                                  host="0.0.0.0")


@contextlib.asynccontextmanager
async def lifespan(_app: FastAPI):
    mcp.aiseam_state["loop"] = asyncio.get_running_loop()
    rt.start()
    async with mcp.session_manager.run():
        yield
    rt.stop()


app = FastAPI(
    title="AISEAM",
    version=VERSION,
    description="Agent-ready Industrial Semantic Engine for Aggregated Metrics, a semantic aggregator for industrial data: plant context from pluggable context providers, time series from "
                "pluggable sources, user-defined aggregations exposed as REST and MCP, alarms on signals and "
                "aggregations exposed as REST, MCP and MQTT.\n\n"
                "The **Generated · Data** and **Generated · Aggregations** sections change at runtime: routes appear "
                "and disappear when the context tree, the adapters or the aggregations change.",
    lifespan=lifespan,
    openapi_tags=[
        {"name": "Status", "description": "Service health, events, jobs, settings"},
        {"name": "Adapters", "description": "Plug-and-play context providers and time-series sources"},
        {"name": "Context", "description": "Merged context: schema, tree, search, selector resolution, binding"},
        {"name": "Series", "description": "Raw history and latest value, read live from the bound source"},
        {"name": "Functions", "description": "Aggregation function catalogue (extensible with plugins)"},
        {"name": "Aggregations", "description": "Definitions, dry run, results, recomputation"},
        {"name": "Alarms", "description": "Alarm rules on signals and aggregations; active alarms, acknowledgement, "
                                          "history; the MQTT output"},
        {"name": "MCP", "description": "Inspect and try the MCP server"},
        {"name": "Simulators", "description": "PoC only: the simulated plant systems"},
        {"name": "Generated · Data", "description": "One route per bound series (rebuilt on every change)"},
        {"name": "Generated · Aggregations", "description": "One route per defined aggregation"},
    ],
)
app.router.routes.extend(mcp_app.routes)
API = "/api/v1"


def bad(e: Exception, code: int = 400):
    raise HTTPException(code, str(e).strip("'\""))


def t(v):
    try:
        return windows.parse_time(v) if v not in (None, "") else None
    except ValueError as e:
        bad(e)


# ====================================================================== status
@app.get(f"{API}/status", tags=["Status"])
def status():
    s = rt.status()
    s["generated_routes"] = {"data": sum(1 for r in app.router.routes if getattr(r, "aiseam_kind", None) == "data"),
                             "agg": sum(1 for r in app.router.routes if getattr(r, "aiseam_kind", None) == "agg")}
    s["mcp_tools"] = {"static": len(mcp.aiseam_static), "generated": len(mcp.aiseam_state["generated"])}
    s["public_url"] = PUBLIC_URL
    s["version"] = VERSION
    return s


@app.get(f"{API}/events", tags=["Status"])
def get_events(limit: int = 100):
    return events.list(limit)


@app.get(f"{API}/jobs", tags=["Status"])
def get_jobs(limit: int = 100):
    return jobs.list(limit)


@app.get(f"{API}/jobs/{{job_id}}", tags=["Status"])
def get_job(job_id: str):
    j = jobs.get(job_id)
    if not j:
        raise HTTPException(404, "job not found")
    return j


@app.get(f"{API}/settings", tags=["Status"])
def get_settings():
    return rt.settings


@app.put(f"{API}/settings", tags=["Status"], summary="Ingestion settings (interval, initial history, max gap)")
def put_settings(body: dict = Body(...)):
    rt.update_settings(body)
    return rt.settings


@app.get(f"{API}/plant", tags=["Status"], summary="The plant being monitored (display name)")
def get_plant():
    return rt.plant


@app.put(f"{API}/plant", tags=["Status"], summary="Set the plant name shown in the GUI and given to agents")
def put_plant(body: dict = Body(..., examples=[{"name": "Demo assembly plant"}])):
    try:
        return rt.set_plant(body.get("name", ""))
    except ValueError as e:
        raise HTTPException(422, str(e)) from e


# ====================================================================== adapters (plug and play)
def _secret_fields(kind: str, type_id: str) -> set[str]:
    try:
        cls = rt.adapter_registry.get(kind, type_id)
    except KeyError:
        return set()
    return {f.name for f in cls.config_fields if f.type == "password"}


def _masked(item: dict) -> dict:
    secret = _secret_fields(item["kind"], item["type"])
    cfg = {k: (MASK if k in secret and v else v) for k, v in (item.get("config") or {}).items()}
    out = dict(item, config=cfg)
    if item["kind"] == "source":
        out["bound"] = (rt.catalog.snap.binding.get("per_source") or {}).get(item["id"], 0)
    if item["kind"] == "context":
        ctx = next((c for c in rt.catalog.snap.schema.get("contexts", []) if c["id"] == item["id"]), None)
        out["nodes"] = ctx["nodes"] if ctx else 0
        out["error"] = rt.catalog.errors.get(item["id"])
    return out


def _unmask(kind: str, type_id: str, config: dict, old: dict | None) -> dict:
    secret = _secret_fields(kind, type_id)
    return {k: ((old or {}).get(k) if k in secret and v == MASK else v) for k, v in (config or {}).items()}


@app.get(f"{API}/adapters/types", tags=["Adapters"], summary="Adapter types available (built-in and plugins)")
def adapter_types():
    return {"types": rt.adapter_registry.list(), "errors": rt.adapter_registry.errors}


@app.post(f"{API}/adapters/types/reload", tags=["Adapters"], summary="Reload adapter plugins without restarting")
def adapter_types_reload():
    r = rt.adapter_registry.load()
    events.add("adapters", f"Adapter types reloaded: {r['types']} types"
               + (f" — errors: {r['errors']}" if r["errors"] else ""))
    return r


@app.get(f"{API}/adapters", tags=["Adapters"], summary="Configured adapter instances, by kind and priority")
def adapters_list():
    items = [_masked(i) for i in rt.instances.list()]
    return {k: [i for i in items if i["kind"] == k] for k in ("context", "source")}


@app.post(f"{API}/adapters", tags=["Adapters"], status_code=201)
def adapters_add(body: dict = Body(..., examples=[{"kind": "source", "type": "influxdb", "name": "InfluxDB",
                                                    "config": {"url": "http://influx:8086"}}])):
    try:
        item = rt.instances.add(body["kind"], body["type"], body.get("name"), body.get("config"),
                                body.get("enabled", True))
    except KeyError as e:
        bad(e)
    rt.adapters_changed(f"Added {item['kind']} adapter '{item['name']}' ({item['type']})")
    return _masked(item)


@app.put(f"{API}/adapters/{{iid}}", tags=["Adapters"])
def adapters_update(iid: str, body: dict = Body(...)):
    try:
        old = rt.instances.get(iid)
        cfg = _unmask(old["kind"], old["type"], body["config"], old["config"]) if "config" in body else None
        item = rt.instances.update(iid, body.get("name"), cfg, body.get("enabled"))
    except KeyError as e:
        bad(e, 404)
    verb = "Disabled" if body.get("enabled") is False else "Enabled" if body.get("enabled") else "Updated"
    rt.adapters_changed(f"{verb} {item['kind']} adapter '{item['name']}'")
    return _masked(item)


@app.delete(f"{API}/adapters/{{iid}}", tags=["Adapters"])
def adapters_remove(iid: str):
    try:
        item = rt.instances.get(iid)
        rt.instances.remove(iid)
    except KeyError as e:
        bad(e, 404)
    rt.adapters_changed(f"Removed {item['kind']} adapter '{item['name']}'")
    return {"removed": iid}


@app.post(f"{API}/adapters/{{iid}}/move", tags=["Adapters"], summary="Change binding priority (delta -1 = up)")
def adapters_move(iid: str, body: dict = Body(..., examples=[{"delta": -1}])):
    try:
        rt.instances.move(iid, int(body.get("delta", -1)))
    except KeyError as e:
        bad(e, 404)
    rt.adapters_changed(f"Priority of '{rt.instances.get(iid)['name']}' changed")
    return adapters_list()


@app.post(f"{API}/adapters/{{iid}}/test", tags=["Adapters"], summary="Test a configured instance")
def adapters_test(iid: str):
    try:
        return rt.instances.test(iid)
    except KeyError as e:
        bad(e, 404)


@app.post(f"{API}/adapters/test-config", tags=["Adapters"], summary="Test a configuration before saving it")
def adapters_test_config(body: dict = Body(...)):
    old = rt.instances.get(body["id"])["config"] if body.get("id") else None
    try:
        cfg = _unmask(body["kind"], body["type"], body.get("config") or {}, old)
        return Instances.test_config(body["kind"], body["type"], cfg)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "detail": f"{type(e).__name__}: {e}", "ms": 0}


@app.get(f"{API}/presets", tags=["Adapters"], summary="Ready-made context + source combinations")
def presets():
    return [{k: v for k, v in p.items()} for p in rt.presets]


@app.post(f"{API}/presets/{{pid}}/apply", tags=["Adapters"],
          summary="Replace context providers and sources with a preset")
def presets_apply(pid: str):
    try:
        p = rt.instances.apply_preset(pid)
    except KeyError as e:
        bad(e, 404)
    rt.adapters_changed(f"Preset applied: {p['label']}")
    return adapters_list()


# ====================================================================== context
@app.get(f"{API}/context/schema", tags=["Context"])
def context_schema():
    return {**rt.catalog.snap.schema, "nodes": len(rt.catalog.snap.nodes), "series": len(rt.catalog.snap.series)}


@app.get(f"{API}/context/tree", tags=["Context"])
def context_tree(path: str = "", depth: int = Query(1, ge=0, le=10)):
    try:
        return rt.catalog.browse(path, depth)
    except KeyError:
        raise HTTPException(404, f"path '{path}' not found")


@app.get(f"{API}/context/search", tags=["Context"])
def context_search(q: str, kind: str | None = None, limit: int = 20):
    return rt.catalog.search(q, kind, limit)


@app.get(f"{API}/context/resolve", tags=["Context"], summary="Resolve a path selector (+ and # wildcards) to series")
def context_resolve(selector: str):
    return [s.public() for s in rt.catalog.resolve(selector)]


@app.get(f"{API}/context/binding", tags=["Context"], summary="How context leaves are bound to sources")
def context_binding():
    snap = rt.catalog.snap
    names = {i["id"]: i["name"] for i in rt.instances.items}
    per_source = {names.get(k, k): v for k, v in (snap.binding.get("per_source") or {}).items()}
    return {"summary": {**snap.binding, "per_source": per_source}, "unbound": snap.unbound,
            "warnings": snap.warnings[:100], "errors": rt.catalog.errors,
            "series": [{"path": s.path, "node_path": s.node_path, "source": names.get(s.source_id, s.source_id), "source_type": s.source_type,
                        "context": names.get(s.context_id, s.context_id), "field": s.field, "address": s.address,
                        "point": s.point, "unit": s.unit, "kind": s.kind, "dtype": s.dtype} for s in sorted(snap.series, key=lambda x: x.path)]}


# ====================================================================== binding map
TEMPLATE_VAR = __import__("re").compile(r"\{([^{}]+)\}")


def _mapping_rows() -> tuple[list[dict], dict]:
    snap = rt.catalog.snap
    names = {i["id"]: (i["name"], i["type"]) for i in rt.instances.items}
    try:
        health = {r["path"]: r for r in rt.health.report()["rows"]}
    except Exception:  # noqa: BLE001
        health = {}
    rows: dict[str, dict] = {}
    for s in sorted(snap.series, key=lambda x: x.path):
        r = rows.get(s.node_path)
        if r is None:
            h = health.get(s.node_path) or {}
            r = rows[s.node_path] = {
                "path": s.node_path, "kind": s.kind, "context": names.get(s.context_id, (s.context_id,))[0],
                "source_id": s.source_id, "source": names.get(s.source_id, (s.source_id,))[0], "source_type": s.source_type,
                "address": s.address, "point": s.point, "manual": s.manual, "fields": [], "state": h.get("state"), "code": h.get("code")}
        r["fields"].append({"field": s.field, "series": s.path, "unit": s.unit, "dtype": s.dtype})
    return list(rows.values()), names


@app.get(f"{API}/binding/map", tags=["Binding health"],
         summary="How the context is mapped: for every leaf, its source, the point on that source and the series made from it")
def binding_map():
    snap = rt.catalog.snap
    rows, names = _mapping_rows()
    count: dict[str, int] = {}
    for r in rows:
        count[r["source_id"]] = count.get(r["source_id"], 0) + 1
    sources = []
    for a in rt.instances.enabled("source"):
        try:
            rule = a.rule()
        except Exception:  # noqa: BLE001
            rule = []
        sources.append({"id": a.id, "name": names.get(a.id, (a.id,))[0], "type": a.type_id, "type_label": a.label,
                        "standard": getattr(a, "standard", ""), "rule": rule, "leaves": count.get(a.id, 0),
                        "address_fields": [{"key": k, "label": lbl} for k, lbl in a.ADDRESS]})
    unbound = [{"path": u["path"], "context": names.get(u.get("context"), (u.get("context"),))[0],
                "source": names.get(u.get("source"), (u.get("source") or None,))[0], "point": u.get("point"),
                "code": u.get("code"), "reason": u.get("reason"), "manual": bool(u.get("manual"))} for u in snap.unbound]
    return {"sources": sources, "rows": rows, "unbound": unbound, "manual": len(rt.catalog.overrides),
            "contexts": [{"name": names.get(c["id"], (c["id"],))[0], "nodes": c["nodes"]} for c in snap.schema.get("contexts", [])]}


@app.get(f"{API}/binding/map/leaf", tags=["Binding health"],
         summary="Mapping of one leaf: the variables the context gives, the source rule rendered with them, the point")
def binding_map_leaf(path: str):
    snap = rt.catalog.snap
    d = snap.by_path.get(path)
    if not d or d.get("kind") not in ("measurement", "state"):
        raise HTTPException(404, f"'{path}' is not a leaf of the context")
    rows, names = _mapping_rows()
    row = next((r for r in rows if r["path"] == path), None)
    unb = next((u for u in snap.unbound if u["path"] == path), None)
    node = ContextNode(d["path"], d["name"], d["kind"], d.get("attributes") or {}, d.get("meta") or {}, d.get("id"))
    variables = leaf_variables(node, d.get("levels") or [])
    hint = node.attributes.get("source_hint")
    src_id = row["source_id"] if row else (unb or {}).get("source")
    src = next((a for a in rt.instances.enabled("source") if a.id == src_id), None)
    rule = []
    used: dict[str, object] = {}
    for item in (src.rule() if src else []):
        values = []
        for tpl in [t.strip() for t in str(item.get("template") or "").split(" | ") if t.strip()]:
            for v in TEMPLATE_VAR.findall(tpl):
                used[v] = variables.get(v)
            try:
                values.append(render(tpl, variables))
            except (MissingVariable, KeyError, ValueError):
                values.append(None)
        rule.append({**item, "values": values})
    ov = rt.catalog.overrides.get(path)
    if row and row.get("manual"):
        why = "set by hand" + ("" if ov and ov.get("address") else f": {names.get(src_id, (src_id,))[0]} with its own rule")
    elif row:
        src_name = names.get(src_id, (src_id,))[0]
        if hint and src and src.type_id == hint and node.attributes.get("dataSource"):
            why = f"the context says this signal's history is kept there (dataSource = {hint})"
        elif hint and src and src.type_id == hint:
            why = f"the context points this leaf to {src_name} (source_hint = {hint})"
        elif hint and any(a.type_id == hint for a in rt.instances.enabled("source")):
            why = f"the context names {hint}, which does not serve this leaf right now: first other source, in priority order"
        else:
            why = "first enabled source, in priority order, that serves this leaf"
    else:
        why = (unb or {}).get("reason") or "not bound"
    try:
        h = rt.health.leaf(path)["row"]
    except KeyError:
        h = {}
    return {"path": path, "context": names.get(d["context"], (d["context"],))[0], "kind": node.kind,
            "variables": {k: v for k, v in used.items()}, "source_hint": hint, "why": why,
            "source": names.get(src_id, (src_id,))[0] if src_id else None, "source_type": src.type_id if src else None,
            "rule": rule, "point": (row or unb or {}).get("point"), "fields": (row or {}).get("fields", []),
            "source_id": src_id, "address": (row or unb or {}).get("address"), "manual": ov,
            "answer": {k: h.get(k) for k in ("state", "code", "ms", "request", "detail", "at")}}


# ====================================================================== manual mappings
def _wait_rebind(before: int, timeout: float = 8.0):
    t_end = time.time() + timeout
    while time.time() < t_end and rt.catalog.snap.version == before:
        time.sleep(0.1)


@app.get(f"{API}/binding/overrides", tags=["Binding health"], summary="Manual mappings, by leaf path")
def binding_overrides():
    names = {i["id"]: i["name"] for i in rt.instances.items}
    return [{"path": p, **o, "source": names.get(o.get("source_id"), o.get("source_type"))}
            for p, o in sorted(rt.catalog.overrides.items())]


@app.put(f"{API}/binding/overrides", tags=["Binding health"],
         summary="Map one leaf by hand: to a source, and optionally to a native address on it")
def binding_override_set(body: dict = Body(..., examples=[{"path": "a/b/c/robot-1/energy", "source_id": "<source instance id>",
                                                           "address": {"measurement": "energy", "tag": "robot-1"}}])):
    path = body.get("path") or ""
    d = rt.catalog.snap.by_path.get(path)
    if not d or d.get("kind") not in ("measurement", "state"):
        raise HTTPException(404, f"'{path}' is not a leaf of the context")
    before = rt.catalog.snap.version
    try:
        ov = rt.set_override(path, body.get("source_id") or "", body.get("address"))
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    _wait_rebind(before)
    rt.health.run([path])
    return {"override": ov, "leaf": binding_map_leaf(path)}


@app.delete(f"{API}/binding/overrides", tags=["Binding health"], summary="Remove a manual mapping: the leaf is bound automatically again")
def binding_override_clear(path: str):
    before = rt.catalog.snap.version
    if not rt.clear_override(path):
        raise HTTPException(404, f"'{path}' has no manual mapping")
    _wait_rebind(before)
    if path in rt.catalog.snap.by_path:
        rt.health.run([path])
        return {"leaf": binding_map_leaf(path)}
    return {"leaf": None}


@app.post(f"{API}/binding/map/test", tags=["Binding health"],
          summary="Try a mapping without saving it: the address (proposed by the source's rule if not given), the point, the answer")
def binding_map_test(body: dict = Body(..., examples=[{"path": "a/b/c/robot-1/energy", "source_id": "<source instance id>"}])):
    path = body.get("path") or ""
    d = rt.catalog.snap.by_path.get(path)
    if not d or d.get("kind") not in ("measurement", "state"):
        raise HTTPException(404, f"'{path}' is not a leaf of the context")
    src = next((a for a in rt.instances.enabled("source") if a.id == body.get("source_id")), None)
    if src is None:
        raise HTTPException(422, f"'{body.get('source_id')}' is not an enabled source")
    node = ContextNode(d["path"], d["name"], d["kind"], d.get("attributes") or {}, d.get("meta") or {}, d.get("id"))
    address, proposed = body.get("address"), False
    if address:
        keys = [k for k, _ in src.ADDRESS]
        address = {k: str(v).strip() for k, v in address.items() if k in keys and str(v).strip()}
        missing = [k for k in keys if k not in address]
        if missing:
            return {"ok": False, "address": address, "state": "error", "code": "incomplete",
                    "detail": f"the address needs {', '.join(missing)}"}
    else:
        try:
            address = src.bind(node, leaf_variables(node, d.get("levels") or []))
        except Exception as e:  # noqa: BLE001
            code, detail = error_code(e)
            return {"ok": False, "address": None, "state": "error", "code": code, "detail": detail}
        if not address:
            return {"ok": False, "address": None, "state": "unbound", "code": "no match",
                    "detail": "the source's rule finds no signal for this leaf: type the address by hand"}
        proposed = True
    try:
        desc = src.describe(address) or {}
    except Exception as e:  # noqa: BLE001
        code, detail = error_code(e)
        return {"ok": False, "address": address, "proposed": proposed, "state": "error", "code": code,
                "detail": f"the source does not know this signal: {detail}", "point": src.point(address, None)}
    fields = list((desc.get("fields") or (node.meta or {}).get("fields") or {}).keys())
    point = src.point(address, desc)
    if not fields:
        return {"ok": False, "address": address, "proposed": proposed, "point": point, "state": "error",
                "code": "no fields", "detail": "signal found but its fields are unknown"}
    res = src.probe(address, fields)
    return {"ok": res.get("state") in ("ok", "empty"), "address": address, "proposed": proposed, "point": point,
            "fields": fields, "unit": desc.get("unit"), **res}


# ====================================================================== binding health
@app.get(f"{API}/binding/health", tags=["Binding health"],
         summary="For every context leaf: does its bound source answer? (status in the source's own protocol, errors)")
def binding_health(state: str | None = Query(None, description="Filter: ok, stale, empty, error, unbound (comma separated)"),
                   source: str | None = None, q: str | None = None):
    return rt.health.report(state, source, q)


@app.post(f"{API}/binding/health/probe", tags=["Binding health"], summary="Probe now (all leaves, or the given paths)")
def binding_health_probe(body: dict = Body(default={}, examples=[{"paths": ["demo/plant/assembly/line-1/cell-1/robot-1/temperature"]}])):
    if body.get("rebind"):
        rt.catalog._retry_at = 0
        rt.wake()
    return rt.health.run(body.get("paths") or None)


@app.get(f"{API}/binding/health/leaf", tags=["Binding health"], summary="Latest result and probe history of one leaf")
def binding_health_leaf(path: str):
    try:
        return rt.health.leaf(path)
    except KeyError as e:
        bad(e, 404)


@app.put(f"{API}/binding/health/settings", tags=["Binding health"], summary="Probe interval, staleness threshold, timeout")
def binding_health_settings(body: dict = Body(..., examples=[{"interval_s": 60, "stale_after_s": 43200, "timeout_s": 8}])):
    return rt.health.update_settings(body)


# ====================================================================== series
@app.get(f"{API}/series/history", tags=["Series"])
def series_history(path: str, from_: str | None = Query(None, alias="from"), to: str | None = None,
                   range: str | None = None, last: int | None = None, max_points: int = Query(500, le=5000)):
    try:
        return history(rt.instances, rt.catalog, path, t(from_), t(to), range, last, max_points)
    except KeyError as e:
        bad(e, 404)
    except ValueError as e:
        bad(e)


@app.get(f"{API}/series/current", tags=["Series"])
def series_current(path: str):
    try:
        return current(rt.instances, rt.catalog, path)
    except KeyError as e:
        bad(e, 404)


# ====================================================================== functions
@app.get(f"{API}/functions", tags=["Functions"])
def functions():
    return {"functions": [f.public() for f in rt.registry.list()], "plugin_errors": rt.registry.errors}


@app.post(f"{API}/functions/reload", tags=["Functions"], summary="Reload function plugins without restarting")
def functions_reload():
    r = rt.registry.load_plugins()
    events.add("functions", f"Plugins reloaded: {', '.join(r['loaded']) or 'none'}"
               + (f" — errors: {r['errors']}" if r["errors"] else ""))
    return r


# ====================================================================== aggregations
@app.get(f"{API}/aggregations", tags=["Aggregations"])
def aggs_list():
    return rt.aggs.list()


@app.post(f"{API}/aggregations/plan", tags=["Aggregations"], summary="Dry run: validation and cost estimate")
def aggs_plan(d: AggregationDef):
    return rt.aggs.plan(d)


@app.post(f"{API}/aggregations/preview", tags=["Aggregations"], summary="Compute on the fly without saving")
def aggs_preview(d: AggregationDef, from_: str = Query("now-24h", alias="from"), to: str = "now",
                 max_rows: int = 2000):
    p = rt.aggs.plan(d)
    if not p["ok"]:
        return {"plan": p, "rows": []}
    rows = public_rows(rt.aggs.compute(d, t(from_), t(to)))
    return {"plan": p, "rows": rows[-max_rows:]}


@app.post(f"{API}/aggregations", tags=["Aggregations"], status_code=201)
def aggs_create(d: AggregationDef):
    try:
        return rt.aggs.create(d, owner="user", background=rt.background)
    except ValueError as e:
        bad(e)


@app.get(f"{API}/aggregations/{{name}}", tags=["Aggregations"])
def aggs_get(name: str):
    try:
        a = rt.aggs.get(name)
    except KeyError as e:
        bad(e, 404)
    a["plan"] = rt.aggs.plan(AggregationDef(**a["definition"]))
    a["endpoints"] = {"rest": f"{API}/agg/{name}", "mcp_tool": f"agg__{name}"}
    return a


@app.put(f"{API}/aggregations/{{name}}", tags=["Aggregations"])
def aggs_update(name: str, d: AggregationDef):
    try:
        return rt.aggs.update(name, d, background=rt.background)
    except KeyError as e:
        bad(e, 404)
    except ValueError as e:
        bad(e)


@app.delete(f"{API}/aggregations/{{name}}", tags=["Aggregations"])
def aggs_delete(name: str):
    users = [r["name"] for r in rt.alarms.rules() if r["definition"].get("aggregation") == name]
    if users:
        bad(ValueError(f"alarm rules watch this aggregation: {', '.join(users)}. Delete or change them first."), 409)
    try:
        rt.aggs.delete(name)
    except KeyError as e:
        bad(e, 404)
    except ValueError as e:
        bad(e, 409)
    return {"deleted": name}


@app.post(f"{API}/aggregations/{{name}}/recompute", tags=["Aggregations"])
def aggs_recompute(name: str):
    rt.aggs.get(name)
    jid = jobs.create("backfill", f"Recompute {name}", aggregation=name)
    rt.background(lambda: rt.aggs.run_backfill(name, jid))
    return {"job": jid}


@app.get(f"{API}/aggregations/{{name}}/results", tags=["Aggregations"])
def aggs_results(name: str, from_: str | None = Query(None, alias="from"), to: str | None = None,
                 group: str | None = None, last: int | None = None):
    try:
        return rt.aggs.results(name, t(from_), t(to), group, last)
    except KeyError as e:
        bad(e, 404)


# ====================================================================== alarms
@app.get(f"{API}/alarms", tags=["Alarms"],
         summary="Alarms in force: active (acknowledged or not) and returned to normal but not yet acknowledged")
def alarms_active(severity: str | None = Query(None, description="critical, high, medium, low (comma-separated)"),
                  rule: str | None = None, subject: str | None = Query(None, description="Path or group prefix"),
                  unacked: bool = False):
    return {"summary": {k: v for k, v in rt.alarms.summary().items() if k != "last_eval"},
            "alarms": rt.alarms.active(severity, rule, subject, unacked)}


@app.get(f"{API}/alarms/history", tags=["Alarms"], summary="Alarm transitions, newest first")
def alarms_history(limit: int = Query(200, le=2000), rule: str | None = None,
                   from_: str | None = Query(None, alias="from")):
    return rt.alarms.history(limit, rule, t(from_))


@app.post(f"{API}/alarms/ack", tags=["Alarms"], summary="Acknowledge alarms by id")
def alarms_ack(body: dict = Body(..., examples=[{"ids": ["3f2a9c1e5b7d"], "by": "operator", "comment": "checking"}])):
    ids = body.get("ids") or []
    if body.get("all"):
        ids = [a["id"] for a in rt.alarms.active(unacked=True)]
    done = rt.alarms.acknowledge(ids, by=str(body.get("by") or "operator")[:60], comment=str(body.get("comment") or "")[:300])
    return {"acknowledged": done, "summary": {k: v for k, v in rt.alarms.summary().items() if k != "last_eval"}}


@app.get(f"{API}/alarms/rules", tags=["Alarms"], summary="Alarm rules, with how many alarms each has in force")
def alarm_rules():
    return rt.alarms.rules()


@app.post(f"{API}/alarms/rules/preview", tags=["Alarms"], summary="Dry run: what a rule would say right now")
def alarm_rule_preview(r: AlarmRule):
    try:
        return rt.alarms.preview(r)
    except ValueError as e:
        bad(e)


@app.post(f"{API}/alarms/rules", tags=["Alarms"], status_code=201)
def alarm_rule_create(r: AlarmRule):
    try:
        return rt.alarms.save_rule(r, owner="user", create=True)
    except ValueError as e:
        bad(e)


@app.get(f"{API}/alarms/rules/{{name}}", tags=["Alarms"])
def alarm_rule_get(name: str):
    r = next((x for x in rt.alarms.rules() if x["name"] == name), None)
    if not r:
        bad(KeyError(f"alarm rule '{name}' does not exist"), 404)
    return {**r, "alarms": rt.alarms.active(rule=name), "history": rt.alarms.history(50, name)}


@app.put(f"{API}/alarms/rules/{{name}}", tags=["Alarms"])
def alarm_rule_update(name: str, r: AlarmRule):
    if r.name != name:
        bad(ValueError("the name of a rule cannot change"))
    try:
        rt.alarms.rule(name)
    except KeyError:
        bad(KeyError(f"alarm rule '{name}' does not exist"), 404)
    try:
        return rt.alarms.save_rule(r)
    except ValueError as e:
        bad(e)


@app.delete(f"{API}/alarms/rules/{{name}}", tags=["Alarms"])
def alarm_rule_delete(name: str):
    if not rt.alarms.delete_rule(name):
        bad(KeyError(f"alarm rule '{name}' does not exist"), 404)
    return {"deleted": name}


@app.get(f"{API}/alarms/mqtt", tags=["Alarms"], summary="MQTT output: broker, topics, connection")
def alarms_mqtt():
    return rt.mqtt.status()


@app.put(f"{API}/alarms/mqtt", tags=["Alarms"], summary="Set the broker that receives the alarms")
def alarms_mqtt_set(body: dict = Body(..., examples=[{"enabled": True, "host": "127.0.0.1", "port": 1883,
                                                      "prefix": "aiseam/alarms", "qos": 1}])):
    try:
        st = rt.mqtt.configure(body)
    except (ValueError, TypeError) as e:
        bad(e)
    time.sleep(1.0)  # give the client a moment to connect, so the answer says whether it did
    return rt.mqtt.status() if st else st


# ====================================================================== MCP (inspection and playground)
async def _mcp_client_call(fn):
    from mcp import Client
    async with Client(f"{SELF_URL}/mcp") as c:
        return await fn(c)


@app.get(f"{API}/mcp/info", tags=["MCP"], summary="Tools and resources, listed by a real MCP client")
async def mcp_info():
    async def go(c):
        return await c.list_tools(), await c.list_resources(), await c.list_resource_templates()
    tools, res, tmpl = await _mcp_client_call(go)
    return {
        "url": f"{PUBLIC_URL}/mcp", "transport": "streamable-http (stateless)",
        "protocol": "2026-07-28", "server": {"name": "aiseam", "version": VERSION},
        "instructions": mcp.instructions,
        "tools": [{"name": x.name, "title": x.title, "description": x.description,
                   "input_schema": x.input_schema,
                   "annotations": x.annotations.model_dump(by_alias=True, exclude_none=True) if x.annotations else None,
                   "generated": x.name.startswith("agg__")} for x in tools.tools],
        "resources": [{"uri": str(r.uri), "name": r.name, "mime_type": r.mime_type} for r in res.resources],
        "resource_templates": [{"uri_template": r.uri_template, "name": r.name} for r in tmpl.resource_templates],
        "client_config": {"mcpServers": {"aiseam": {"type": "http", "url": f"{PUBLIC_URL}/mcp"}}},
    }


@app.post(f"{API}/mcp/call", tags=["MCP"], summary="Call a tool through the MCP server (real round trip)")
async def mcp_call(body: dict = Body(...)):
    name, args = body.get("tool"), body.get("arguments") or {}
    t0 = time.perf_counter()

    async def go(c):
        return await c.call_tool(name, args)
    r = await _mcp_client_call(go)
    texts = [getattr(x, "text", None) for x in r.content]
    parsed = None
    if len(texts) == 1 and texts[0]:
        with contextlib.suppress(ValueError):
            parsed = json.loads(texts[0])
    return {"is_error": bool(r.is_error), "ms": round((time.perf_counter() - t0) * 1000),
            "result": parsed if parsed is not None else texts,
            "request": {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}}}


# ====================================================================== simulators (PoC)
def _sim(method: str, path: str, **kw):
    try:
        r = httpx.request(method, f"{SIM_CONTROL_URL}{path}", timeout=5, **kw)
        r.raise_for_status()
        return r.json()
    except httpx.HTTPError as e:
        bad(Exception(f"simulator control not reachable at {SIM_CONTROL_URL}: {e}"), 502)


@app.get(f"{API}/sim/systems", tags=["Simulators"], summary="Simulated systems and whether they are up")
def sim_systems():
    return {"systems": _sim("GET", "/systems"), "state": _sim("GET", "/state")}


@app.post(f"{API}/sim/robot-9", tags=["Simulators"],
          summary="Add or remove robot-9 in every simulated system at once (context change demo)")
def sim_robot9(body: dict = Body(..., examples=[{"visible": True}])):
    r = _sim("POST", "/state", json={"robot9": bool(body.get("visible"))})
    events.add("simulators", f"robot-9 {'added to' if body.get('visible') else 'removed from'} the simulated plant")
    rt.wake()
    return r


# Each fault is simulated by one simulator: it shows only when an adapter of that type is enabled.
FAULTS = {
    "drift": {"label": "Context drift", "kind": "context", "type": "uns-kg", "needs": "a UNS Knowledge Graph context",
              "description": "The context declares a signal (robot-1/pressure) that no source has"},
    "rename": {"label": "Renamed entity", "kind": "source", "type": "clawdite", "needs": "a Clawdite source",
               "description": "The source re-creates press-2 under a new id, while the context still points to the old one"},
    "outage": {"label": "Source outage", "kind": "source", "type": "clawdite", "needs": "a Clawdite source",
               "description": "The source answers 503 to every request"},
}


@app.get(f"{API}/sim/faults", tags=["Simulators"], summary="Misalignment faults that can be injected in the simulated plant")
def sim_faults():
    st = _sim("GET", "/state")
    enabled = {(a.kind, a.type_id) for k in ("context", "source") for a in rt.instances.enabled(k)}
    return [{"id": k, "label": f["label"], "description": f["description"], "needs": f["needs"],
             "available": (f["kind"], f["type"]) in enabled, "active": bool(st.get(f"fault_{k}"))} for k, f in FAULTS.items()]


@app.post(f"{API}/sim/faults", tags=["Simulators"], summary="Turn misalignment faults on or off")
def sim_faults_set(body: dict = Body(..., examples=[{"drift": True}, {"reset": True}])):
    if body.get("reset"):
        new = {f"fault_{k}": False for k in FAULTS}
    else:
        new = {f"fault_{k}": bool(v) for k, v in body.items() if k in FAULTS}
    _sim("POST", "/state", json=new)
    on = [k for k, v in new.items() if v]
    events.add("simulators", ("Fault injected: " + ", ".join(k[6:] for k in on)) if on else
               "Faults cleared: " + ", ".join(k[6:] for k in new))
    rt.catalog._retry_at = 0
    rt.wake()
    return sim_faults()


# ====================================================================== runtime-generated routes
def _data_route(s):
    def endpoint(from_: str | None = Query(None, alias="from", description="ISO, ms or relative (now-6h)"),
                 to: str | None = Query(None, description="ISO, ms or 'now'"),
                 range: str | None = Query(None, description="1h, 6h, 1d, 1w"),
                 last: int | None = Query(None, description="last N values"),
                 max_points: int = Query(500, le=5000, description="maximum points (LTTB downsampling)")):
        try:
            return history(rt.instances, rt.catalog, s.path, t(from_), t(to), range, last, max_points)
        except (KeyError, ValueError) as e:
            bad(e)
    endpoint.__name__ = "data_" + s.path.replace("/", "_").replace("-", "_")
    return endpoint


def _current_route(s):
    def endpoint():
        return current(rt.instances, rt.catalog, s.path)
    endpoint.__name__ = "current_" + s.path.replace("/", "_").replace("-", "_")
    return endpoint


def _agg_route(name):
    def endpoint(from_: str | None = Query(None, alias="from"), to: str | None = None,
                 group: str | None = Query(None, description="filter one context group"),
                 last: int | None = Query(None, description="last N windows")):
        try:
            return rt.aggs.results(name, t(from_), t(to), group, last)
        except KeyError as e:
            bad(e, 404)
    endpoint.__name__ = f"agg_{name}"
    return endpoint


def rebuild_routes():
    keep = [r for r in app.router.routes if not getattr(r, "aiseam_kind", None)]
    names = {i["id"]: i["name"] for i in rt.instances.items}
    new: list[APIRoute] = []
    for s in sorted(rt.catalog.snap.series, key=lambda x: x.path):
        desc = (f"Series `{s.path}` ({'state' if s.kind == 'state' else 'measurement'}, {s.dtype}"
                f"{', ' + s.unit if s.unit else ''}{', semantics ' + s.semantics if s.semantics else ''}).\n\n"
                f"Context: {names.get(s.context_id, s.context_id)} · Source: {names.get(s.source_id, s.source_id)} "
                f"({s.source_type}), field `{s.field}`, address `{json.dumps(s.address)}`.")
        short = s.path.split("/", 3)[-1]
        r = APIRoute(f"{API}/data/{s.path}", _data_route(s), methods=["GET"], tags=["Generated · Data"],
                     summary=f"History · {short}", description=desc)
        r.aiseam_kind = "data"
        new.append(r)
        r = APIRoute(f"{API}/data/{s.path}/current", _current_route(s), methods=["GET"],
                     tags=["Generated · Data"], summary=f"Latest value · {short}", description=desc)
        r.aiseam_kind = "data"
        new.append(r)
    for a in rt.aggs.list():
        d = a["definition"]
        desc = (f"{d.get('description') or ''}\n\nDefinition v{a['version']} (owner: {a['owner']}):\n\n"
                f"```json\n{json.dumps(d, indent=2, ensure_ascii=False)}\n```")
        r = APIRoute(f"{API}/agg/{a['name']}", _agg_route(a["name"]), methods=["GET"],
                     tags=["Generated · Aggregations"], summary=d.get("title") or a["name"], description=desc)
        r.aiseam_kind = "agg"
        new.append(r)
    app.router.routes = keep + new
    app.openapi_schema = None


rt.listeners.append(rebuild_routes)
rt.listeners.append(mcp.aiseam_sync)


@app.get(f"{API}/routes", tags=["Status"], summary="All routes, static and generated")
def routes():
    out = []
    for r in app.router.routes:
        if isinstance(r, APIRoute) and r.path.startswith(API):
            out.append({"path": r.path, "methods": sorted(r.methods), "summary": r.summary,
                        "kind": getattr(r, "aiseam_kind", None) or "static", "tags": r.tags})
    return out


# ====================================================================== GUI
@app.get("/", include_in_schema=False)
def index():
    return FileResponse(os.path.join(WEB, "index.html"))


app.mount("/static", StaticFiles(directory=WEB), name="static")


@app.exception_handler(KeyError)
async def key_error(_req, exc):
    return JSONResponse({"detail": str(exc).strip("'\"")}, status_code=404)


@app.exception_handler(ValueError)
async def value_error(_req, exc):
    return JSONResponse({"detail": str(exc)}, status_code=400)


@app.exception_handler(httpx.HTTPError)
async def source_http_error(_req, exc):
    # A data source answered with an error (or not at all): pass its code through as a gateway error,
    # so clients see "the source said 404/503", not an AISEAM crash.
    from aiseam.adapters.base import error_code
    code, detail = error_code(exc)
    return JSONResponse({"detail": f"data source error: {code}", "source_code": code, "source_detail": detail},
                        status_code=504 if code == "timeout" else 502)
