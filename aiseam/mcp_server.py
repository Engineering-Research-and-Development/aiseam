"""AISEAM MCP server (Streamable HTTP, stateless, spec 2026-07-28).

A few task-oriented static tools for agents + one generated tool per aggregation
(agg__<name>), added and removed at runtime. When the list changes, `tools/list_changed`
is published on the subscription bus. Tools never expose which adapters sit behind the data:
an agent sees the same paths whether the plant runs on UNS+Clawdite, OPC UA, AAS+InfluxDB, ...
"""
from __future__ import annotations

import asyncio
import functools
import json
import os
from typing import Literal

import anyio
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.subscriptions import ResourcesListChanged, ToolsListChanged
from mcp_types import ToolAnnotations

from aiseam import windows
from aiseam.aggregations import AggregationDef, public_rows
from aiseam.alarms import AlarmRule
from aiseam.events import events, jobs, now_ms
from aiseam.history import current, history

INSTRUCTIONS = """AISEAM serves plant time series in the context of the plant's namespace: hierarchical paths such as
site/area/line/cell/asset/signal, whatever context provider and data sources are plugged in.
context_schema tells which plant this is (its name) and how its paths are built (its levels).
Recommended flow:
1. context_search / context_browse to find paths; never guess them.
   Selectors accept wildcards: '+' = one level, '#' = every level below.
2. For ready-made numbers use list_aggregations, then get_aggregation(name) or, when listed, the agg__<name> tool
   (materialized results, cheap).
3. For a new question use query_aggregate (computed on the fly) or get_history (raw, always with a low max_points).
4. To make a computation permanent use define_aggregation: first with dry_run=true, read cost and warnings, then confirm.
5. Alarms: get_active_alarms tells what needs attention now (severity, value, threshold, acknowledged or not);
   get_alarm_history what happened; list_alarm_rules what is watched. define_alarm_rule adds a rule (dry_run first);
   acknowledge_alarm only when the user asks you to.
Times accept ISO 8601, Unix ms or relative forms such as 'now-24h'. Default time zone: Europe/Rome."""

RO = ToolAnnotations(readOnlyHint=True, openWorldHint=False)


def friendly(fn):
    """Expected errors become ToolError: the text reaches the model, which can correct itself."""
    @functools.wraps(fn)
    async def wrapper(*a, **kw):
        try:
            return await fn(*a, **kw)
        except ToolError:
            raise
        except (ValueError, KeyError) as e:
            raise ToolError(str(e).strip("'\"")) from e
    return wrapper
AGENT_MAX_COST = "medium"


def _t(v):
    return windows.parse_time(v) if v not in (None, "") else None


KPI_TOOLS = os.getenv("AISEAM_MCP_KPI_TOOLS", "all").lower()


def exposed(agg: dict) -> bool:
    """Whether an aggregation gets its own agg__<name> MCP tool (see AISEAM_MCP_KPI_TOOLS)."""
    if KPI_TOOLS == "none":
        return False
    if KPI_TOOLS == "tagged":
        return "mcp-tool" in (agg.get("definition", {}).get("tags") or [])
    return True


def _health_brief(rt) -> dict:
    """Whether the bound sources answer for each leaf: lets an agent judge if a number can be trusted."""
    rep = rt.health.report()
    bad = [r for r in rep["rows"] if r["state"] != "ok"][:20]
    return {"summary": rep["summary"], "checked_at": (rep["last_run"] or {}).get("at"),
            "not_ok": [{"path": r["path"], "state": r["state"], "code": r.get("code"), "source": r.get("source")} for r in bad]}


def build_mcp(rt) -> MCPServer:
    mcp = MCPServer("aiseam", title="AISEAM · Agent-ready Industrial Semantic Engine for Aggregated Metrics", instructions=INSTRUCTIONS, version="0.2.0",
                    description="Contextualized plant time series: history, user-defined aggregates and alarms")
    state = {"loop": None, "generated": set()}

    async def run(fn, *a, **kw):
        return await anyio.to_thread.run_sync(lambda: fn(*a, **kw))

    # ------------------------------------------------------------------ context
    @mcp.tool(annotations=RO)
    @friendly
    async def context_schema() -> dict:
        """Which plant this is (name) and the path convention of its context: levels, naming rule, wildcards,
        number of series."""
        s = rt.catalog.snap
        return {"plant": rt.plant.get("name") or None, **s.schema, "nodes": len(s.nodes), "series": len(s.series)}

    @mcp.tool(annotations=RO)
    @friendly
    async def context_browse(path: str = "", depth: int = 1) -> dict:
        """Children of a context node (empty path = root). Leaves show fields, unit and semantics."""
        try:
            return rt.catalog.browse(path, max(0, min(depth, 4)))
        except KeyError:
            raise ToolError(f"path '{path}' not found: use context_search to find it")

    @mcp.tool(annotations=RO)
    @friendly
    async def context_search(query: str, kind: Literal["measurement", "state"] | None = None, limit: int = 20) -> dict:
        """Search series by words (name, path, unit, semantics). E.g. 'temperature line-2', 'energy kWh'."""
        return {"results": rt.catalog.search(query, kind, min(limit, 100))}

    # ------------------------------------------------------------------ raw data
    @mcp.tool(annotations=RO)
    @friendly
    async def get_history(path: str, from_time: str | None = None, to_time: str | None = None,
                          range: Literal["1h", "6h", "1d", "1w"] | None = None, last: int | None = None,
                          max_points: int = 200) -> dict:
        """Raw history of ONE series, read from its source. Pick one mode: last=N, range, or from/to.
        Returns statistics + downsampled points (LTTB) within max_points (at most 1000)."""
        if max_points > 1000:
            raise ToolError("max_points is at most 1000: for long periods use query_aggregate")
        try:
            return await run(history, rt.instances, rt.catalog, path, _t(from_time), _t(to_time), range, last,
                             max_points)
        except KeyError as e:
            raise ToolError(f"{e}. Use context_search to find the exact series path.")

    @mcp.tool(annotations=RO)
    @friendly
    async def get_current(path: str) -> dict:
        """Latest known value of a series."""
        return await run(current, rt.instances, rt.catalog, path)

    @mcp.tool(annotations=RO)
    @friendly
    async def data_sources() -> dict:
        """Which context providers and time-series sources currently feed AISEAM, how many leaves each one
        binds, and whether the sources answer for them (binding_health: leaves in error, stale or unbound).
        Useful to explain where a number comes from and whether it can be trusted; never needed to query data."""
        snap = rt.catalog.snap
        names = {i["id"]: (i["name"], i["type"]) for i in rt.instances.items}
        return {"contexts": [{"name": names.get(c["id"], (c["id"],))[0], "type": names.get(c["id"], ("", "?"))[1],
                              "nodes": c["nodes"]} for c in snap.schema.get("contexts", [])],
                "sources": [{"name": names.get(k, (k,))[0], "type": names.get(k, ("", "?"))[1], "bound_leaves": v}
                            for k, v in (snap.binding.get("per_source") or {}).items()],
                "unbound_leaves": len(snap.unbound),
                "binding_health": _health_brief(rt)}

    # ------------------------------------------------------------------ aggregations
    @mcp.tool(annotations=RO)
    @friendly
    async def list_functions() -> dict:
        """Aggregation functions available now (plugins included) with parameters and requirements."""
        return {"functions": [f.public() for f in rt.registry.list()]}

    @mcp.tool(annotations=RO)
    @friendly
    async def query_aggregate(select: str, function: str, window: dict, group_by: str = "none",
                              from_time: str = "now-24h", to_time: str = "now", params: dict | None = None,
                              field: str | None = None, max_rows: int = 200) -> dict:
        """Compute on the fly, not saved. window: {"type":"fixed","size":"1h"} | {"type":"calendar","unit":"day"}
        | {"type":"shift"} | {"type":"rolling","size":"15m","step":"5m"}. group_by: none, series or a context level."""
        d = AggregationDef(name="adhoc_query", select=select, function=function, window=window,
                           group_by=group_by, params=params or {}, field=field)
        p = await run(rt.aggs.plan, d)
        if not p["ok"]:
            raise ToolError("; ".join(p["errors"]))
        rows = public_rows(await run(rt.aggs.compute, d, _t(from_time), _t(to_time) or now_ms()))
        return {"unit": p["unit"], "window": p.get("window_text"), "series": p["series_count"],
                "warnings": p["warnings"], "rows": rows[-max_rows:], "truncated": len(rows) > max_rows}

    @mcp.tool(annotations=RO)
    @friendly
    async def list_aggregations() -> dict:
        """Defined aggregations. Read their results with get_aggregation(name), or with the generated
        agg__<name> tool when 'tool' is set."""
        out = []
        for a in await run(rt.aggs.list):
            d = a["definition"]
            out.append({"name": a["name"], "title": d.get("title"),
                        "tool": f"agg__{a['name']}" if exposed(a) else None,
                        "type": d.get("type"), "function": d.get("function"), "select": d.get("select"),
                        "group_by": d.get("group_by"), "version": a["version"], "status": a["status"],
                        "owner": a["owner"]})
        return {"aggregations": out}

    @mcp.tool(annotations=RO)
    @friendly
    async def get_aggregation(name: str, from_time: str | None = None, to_time: str | None = None,
                              group: str | None = None, last: int | None = 10) -> dict:
        """Materialized results of an aggregation (last `last` windows unless from/to are given)."""
        return await run(rt.aggs.results, name, _t(from_time), _t(to_time), group, last)

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False))
    @friendly
    async def define_aggregation(definition: dict, dry_run: bool = True, confirm_high_cost: bool = False,
                                 ttl_hours: float = 168) -> dict:
        """Create a permanent aggregation (it keeps itself up to date). ALWAYS use dry_run=true first.
        Fields: name, title, select, function, params, window, group_by, backfill (e.g. '24h', '7d').
        Aggregations created by agents expire after ttl_hours. A 'high' cost needs confirm_high_cost."""
        d = AggregationDef(**definition)
        p = await run(rt.aggs.plan, d)
        if dry_run or not p["ok"]:
            return {"dry_run": True, "plan": p,
                    "next": "If the plan is fine, call again with dry_run=false." if p["ok"] else "Fix the errors."}
        if p["cost"]["class"] == "high" and not confirm_high_cost:
            raise ToolError("high cost: reduce backfill or selector, or pass confirm_high_cost=true")
        res = await run(rt.aggs.create, d, "agent", ttl_hours, rt.background)
        return {"created": res["name"], "version": res["version"], "job_id": res["job"],
                "tool": f"agg__{res['name']}", "note": "History is computed in the background: check job_status."}

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True))
    @friendly
    async def delete_aggregation(name: str) -> dict:
        """Delete an aggregation created by an agent (user aggregations are managed in the GUI)."""
        a = await run(rt.aggs.get, name)
        if a["owner"] != "agent":
            raise ToolError(f"'{name}' belongs to '{a['owner']}': an agent can only delete its own")
        await run(rt.aggs.delete, name)
        return {"deleted": name}

    # ------------------------------------------------------------------ alarms
    @mcp.tool(annotations=RO)
    @friendly
    async def get_active_alarms(severity: str | None = None, subject: str | None = None, rule: str | None = None,
                                unacknowledged_only: bool = False) -> dict:
        """Alarms in force now, most severe first: active ones (acknowledged or not) and those back to normal but
        not yet acknowledged. severity: critical, high, medium, low (comma-separated); subject: a path or group
        prefix (e.g. a line). Each alarm has its value, threshold, since when, and who acknowledged it."""
        items = await run(rt.alarms.active, severity, rule, subject, unacknowledged_only)
        keep = ("id", "rule", "title", "subject", "severity", "state", "acked", "acked_by", "value", "unit",
                "condition_text", "raised_at", "cleared_at", "message")
        s = rt.alarms.summary()
        return {"summary": {k: s[k] for k in ("total", "active", "unacked", "by_severity")},
                "alarms": [{k: a.get(k) for k in keep} for a in items[:100]], "truncated": len(items) > 100}

    @mcp.tool(annotations=RO)
    @friendly
    async def get_alarm_history(from_time: str = "now-24h", rule: str | None = None, limit: int = 100) -> dict:
        """Alarm transitions (raised, returned, acknowledged, normal), newest first."""
        return {"events": await run(rt.alarms.history, min(limit, 500), rule, _t(from_time))}

    @mcp.tool(annotations=RO)
    @friendly
    async def list_alarm_rules() -> dict:
        """Alarm rules: what each watches (signals by selector, or an aggregation), its condition and severity,
        and how many alarms it has in force."""
        return {"rules": [{"name": r["name"], "title": r["definition"].get("title"), "target": r["definition"].get("target"),
                           "watches": r["definition"].get("select") or r["definition"].get("aggregation"),
                           "condition": r["condition_text"], "severity": r["definition"].get("severity"),
                           "enabled": r["definition"].get("enabled", True), "in_force": r["active"], "owner": r["owner"]}
                          for r in await run(rt.alarms.rules)]}

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False))
    @friendly
    async def define_alarm_rule(definition: dict, dry_run: bool = True) -> dict:
        """Create an alarm rule. ALWAYS use dry_run=true first: it says how many signals or groups it watches and
        how many would fire now. Fields: name, title, target ('signal' with select = path or selector, or
        'aggregation' with aggregation = name and window 'current'|'last_complete'), condition (gt, ge, lt, le,
        eq, ne, stale), threshold, deadband, delay_s, stale_s, severity (critical, high, medium, low), message."""
        r = AlarmRule(**definition)
        prev = await run(rt.alarms.preview, r)
        if dry_run:
            return {"dry_run": True, "watches": prev["subjects"], "would_fire_now": prev["would_fire"],
                    "condition": prev["condition_text"],
                    "examples": [{k: x.get(k) for k in ("subject", "value", "unit", "would_fire")} for x in prev["rows"][:10]],
                    "next": "If this is what the user wants, call again with dry_run=false."}
        res = await run(rt.alarms.save_rule, r, "agent", True)
        return {"created": res["name"], "in_force": res["active"]}

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True))
    @friendly
    async def acknowledge_alarm(alarm_ids: list[str], comment: str = "") -> dict:
        """Acknowledge alarms by id (from get_active_alarms). Only when the user asks you to."""
        done = await run(rt.alarms.acknowledge, alarm_ids, "agent (MCP)", comment)
        return {"acknowledged": done, "not_found_or_already_acked": [i for i in alarm_ids if i not in done]}

    @mcp.tool(annotations=RO)
    @friendly
    async def job_status(job_id: str) -> dict:
        """Status of a background job (e.g. a history rebuild)."""
        j = jobs.get(job_id)
        if not j:
            raise ToolError("job not found")
        return j

    STATIC = {t.name for t in mcp._tool_manager.list_tools()}

    # ------------------------------------------------------------------ resources
    @mcp.resource("aiseam://context/schema", name="Context schema", mime_type="application/json")
    def res_schema() -> str:
        return json.dumps(rt.catalog.snap.schema, ensure_ascii=False)

    @mcp.resource("aiseam://functions", name="Aggregation functions", mime_type="application/json")
    def res_functions() -> str:
        return json.dumps([f.public() for f in rt.registry.list()], ensure_ascii=False)

    @mcp.resource("aiseam://aggregations", name="Aggregation definitions", mime_type="application/json")
    def res_aggs() -> str:
        return json.dumps([{"name": a["name"], "version": a["version"], "definition": a["definition"]}
                           for a in rt.aggs.list()], ensure_ascii=False)

    @mcp.resource("aiseam://alarms/active", name="Active alarms", mime_type="application/json")
    def res_alarms() -> str:
        return json.dumps(rt.alarms.active(), ensure_ascii=False, default=str)

    @mcp.resource("aiseam://aggregations/{name}", name="Aggregation", mime_type="application/json")
    def res_agg(name: str) -> str:
        a = rt.aggs.get(name)
        return json.dumps({"name": name, "version": a["version"], "definition": a["definition"],
                           "versions": [v["version"] for v in a["versions"]]}, ensure_ascii=False)

    # ------------------------------------------------------------------ generated tools
    # Per-KPI tools are a convenience: get_aggregation serves every KPI. Long tool lists lower an agent's
    # tool-selection accuracy, so AISEAM_MCP_KPI_TOOLS limits them: all (default), tagged (only KPIs tagged
    # 'mcp-tool') or none.
    def make_tool(name: str, d: dict):
        @friendly
        async def tool(from_time: str | None = None, to_time: str | None = None, group: str | None = None,
                       last: int | None = 10) -> dict:
            return await run(rt.aggs.results, name, _t(from_time), _t(to_time), group, last)
        tool.__name__ = f"agg__{name}"
        return tool

    def sync_tools():
        current_aggs = {a["name"]: a for a in rt.aggs.list() if exposed(a)}
        wanted = {f"agg__{n}" for n in current_aggs}
        changed = False
        for tname in list(state["generated"] - wanted):
            mcp.remove_tool(tname)
            state["generated"].discard(tname)
            changed = True
        for n, a in current_aggs.items():
            tname = f"agg__{n}"
            d = a["definition"]
            sig = (a["version"],)
            if tname in state["generated"] and getattr(sync_tools, "_v", {}).get(tname) == sig:
                continue
            if tname in state["generated"]:
                mcp.remove_tool(tname)
            if d.get("type") == "derived":
                how = f"derived: {d.get('expression')} with {d.get('inputs')}"
            else:
                how = (f"function {d.get('function')}{(' ' + json.dumps(d.get('params'))) if d.get('params') else ''} "
                       f"over '{d.get('select')}', {windows.describe(d['window'])}, grouped by {d.get('group_by')}")
            desc = (f"[generated] {d.get('title') or n}. {d.get('description') or ''} "
                    f"Computation: {how}. Returns the last `last` windows or the from/to interval; "
                    f"group filters one context group.").replace("  ", " ")
            mcp.add_tool(make_tool(n, d), name=tname, title=d.get("title") or n, description=desc,
                         annotations=RO, meta={"aiseam/generated": True, "aiseam/version": a["version"]})
            state["generated"].add(tname)
            sync_tools._v = {**getattr(sync_tools, "_v", {}), tname: sig}
            changed = True
        if changed:
            events.add("mcp", f"MCP tools updated: {len(STATIC)} static + {len(state['generated'])} generated")
            loop = state["loop"]
            if loop:
                asyncio.run_coroutine_threadsafe(mcp._subscriptions.publish(ToolsListChanged()), loop)
                asyncio.run_coroutine_threadsafe(mcp._subscriptions.publish(ResourcesListChanged()), loop)

    mcp.aiseam_sync = sync_tools
    mcp.aiseam_state = state
    mcp.aiseam_static = STATIC
    return mcp
