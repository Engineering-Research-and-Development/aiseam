"""User-defined aggregations: data, not code.

A definition says WHAT to compute (context selector, function, window, grouping, history).
The engine validates it (dry run with a cost estimate), versions it, rebuilds its history in a
job and then keeps it up to date on every scheduler tick. Results go to agg_results, are served
by REST and MCP.
"""
from __future__ import annotations

import json
import re
from typing import Literal

import pandas as pd
from pydantic import BaseModel, Field, field_validator

from aiseam import expressions, windows
from aiseam.catalog import Catalog, Series
from aiseam.db import DB
from aiseam.events import events, jobs, now_ms
from aiseam.functions import FunctionRegistry, render_expr
from aiseam.ingest import Ingestor

NAME_RE = r"^[a-z][a-z0-9_]{2,48}$"
UNIT_LABEL = {"percent": "%", "s": "s", "count": "", "none": ""}


class WindowSpec(BaseModel):
    type: Literal["fixed", "calendar", "shift", "rolling"]
    size: str | None = None
    unit: Literal["day", "week", "month"] | None = None
    step: str | None = None
    tz: str = "Europe/Rome"
    shifts: list[dict] | None = None


class AggregationDef(BaseModel):
    name: str = Field(pattern=NAME_RE, description="Identifier (lowercase letters, digits, underscore)")
    title: str = ""
    description: str = ""
    type: Literal["metric", "derived"] = "metric"
    select: str | None = Field(None, description="Context path selector with wildcards: + one level, # every level below")
    field: str | None = Field(None, description="Pick one field (e.g. acc-x) when the node has several")
    function: str | None = None
    params: dict = Field(default_factory=dict)
    expression: str | None = Field(None, description="Derived only: formula over the inputs")
    inputs: dict[str, str] = Field(default_factory=dict, description="Derived only: alias -> aggregation")
    window: WindowSpec | None = None
    group_by: str = "none"
    backfill: str = "24h"
    refresh_s: int = Field(60, ge=10, le=86_400)
    unit: str | None = Field(None, description="Unit of the result (useful for derived aggregations)")
    tags: list[str] = Field(default_factory=list)

    @field_validator("backfill")
    @classmethod
    def _bf(cls, v):
        windows.parse_duration(v) if re.fullmatch(r"\d+[mhdw]", v) else windows.parse_time(v)
        return v


def public_rows(rows: list[dict]) -> list[dict]:
    """On-the-fly rows renamed like stored results."""
    out = []
    for r in rows:
        r = dict(r)
        r["window_start"], r["window_end"] = r.pop("w_start"), r.pop("w_end")
        out.append(r)
    return out


class Aggregations:
    def __init__(self, db: DB, catalog: Catalog, ingestor: Ingestor, registry: FunctionRegistry,
                 on_change=None):
        self.db = db
        self.catalog = catalog
        self.ingestor = ingestor
        self.registry = registry
        self.on_change = on_change or (lambda: None)

    # ------------------------------------------------------------------ read
    def list(self) -> list[dict]:
        rows = self.db.query("SELECT * FROM aggregations ORDER BY name")
        out = []
        for r in rows:
            r["definition"] = json.loads(r["definition"])
            r["results"] = self.db.scalar(
                "SELECT count(*) FROM agg_results WHERE name = ? AND version = ?", [r["name"], r["version"]])
            out.append(r)
        return out

    def get(self, name: str) -> dict:
        rows = self.db.query("SELECT * FROM aggregations WHERE name = ?", [name])
        if not rows:
            raise KeyError(f"aggregation '{name}' does not exist")
        r = rows[0]
        r["definition"] = json.loads(r["definition"])
        r["versions"] = [
            {"version": v["version"], "created_at": v["created_at"], "definition": json.loads(v["definition"])}
            for v in self.db.query("SELECT * FROM aggregation_versions WHERE name = ? ORDER BY version DESC", [name])
        ]
        return r

    def definition(self, name: str) -> AggregationDef:
        return AggregationDef(**self.get(name)["definition"])

    # ------------------------------------------------------------------ validation / dry run
    def _series_for(self, d: AggregationDef) -> list[Series]:
        series = self.catalog.resolve(d.select or "")
        if d.field:
            f = d.field.lower()
            series = [s for s in series if s.field.lower() == f or s.path.endswith("/" + f)]
        return series

    def _backfill_from(self, d: AggregationDef, now: int) -> int:
        if re.fullmatch(r"\d+[mhdw]", d.backfill):
            return now - windows.parse_duration(d.backfill)
        return windows.parse_time(d.backfill, now)

    def plan(self, d: AggregationDef) -> dict:
        """Dry run: what would be computed, what it costs, what does not add up."""
        now = now_ms()
        errors, warnings = [], []
        info: dict = {"name": d.name, "type": d.type}
        if d.type == "derived":
            if not d.expression or not d.inputs:
                errors.append("a derived aggregation needs expression and inputs")
            else:
                try:
                    used = expressions.parse(d.expression)
                    missing = used - set(d.inputs)
                    if missing:
                        errors.append(f"the expression uses names not declared in inputs: {sorted(missing)}")
                except (SyntaxError, ValueError) as e:
                    errors.append(f"invalid expression: {e}")
                specs = []
                for alias, src in d.inputs.items():
                    try:
                        sd = self.definition(src)
                        specs.append((sd.window.model_dump() if sd.window else None, sd.group_by))
                    except KeyError:
                        errors.append(f"input '{alias}': aggregation '{src}' does not exist")
                if specs and any(s != specs[0] for s in specs):
                    errors.append("all inputs must share the same window and grouping")
                if specs and not errors:
                    info["window"] = specs[0][0]
                    info["group_by"] = specs[0][1]
                    info["window_text"] = windows.describe(specs[0][0])
            info.update({"errors": errors, "warnings": warnings, "ok": not errors, "unit": d.unit,
                         "cost": {"class": "low", "partial_rows": 0}})
            return info
        if not d.select:
            errors.append("missing context selector (select)")
        if not d.window:
            errors.append("missing window")
        else:
            try:
                windows.validate(d.window.model_dump())
                info["window_text"] = windows.describe(d.window.model_dump())
            except Exception as e:  # noqa: BLE001
                errors.append(f"window: {e}")
        fn = None
        try:
            fn = self.registry.get(d.function or "")
        except KeyError as e:
            errors.append(str(e).strip("'\""))
        series = self._series_for(d) if d.select else []
        info["series"] = [s.path for s in series]
        info["series_count"] = len(series)
        if d.select and not series:
            errors.append(f"selector '{d.select}' matches no series in the context")
        if d.group_by not in ("none", "series", *self.catalog.levels):
            errors.append(f"group_by must be none, series or a context level: {self.catalog.levels}")
        unit = None
        if fn and series:
            need = "number" if fn.source == "num" else "category"
            bad = [s.path for s in series if s.dtype != need]
            if bad:
                errors.append(f"function '{fn.name}' works on {'numeric' if need == 'number' else 'state'} series; "
                              f"not compatible: {bad[:3]}{'…' if len(bad) > 3 else ''}")
            if fn.requires_semantics:
                nos = [s.path for s in series if s.semantics != fn.requires_semantics]
                if nos:
                    errors.append(f"'{fn.name}' needs '{fn.requires_semantics}' semantics in the context; "
                                  f"missing on: {nos[:3]}{'…' if len(nos) > 3 else ''}")
            try:
                render_expr(fn, d.params)
            except ValueError as e:
                errors.append(str(e))
            if fn.source == "state" and "state" in d.params and d.params["state"]:
                cats = {c for s in series for c in (s.categories or [])}
                if cats and d.params["state"] not in cats:
                    warnings.append(f"state '{d.params['state']}' is not among the known categories: {sorted(cats)}")
            units = {s.unit for s in series}
            if fn.unit == "same":
                if len(units) > 1:
                    warnings.append(f"mixed units in the selector: {sorted(u or '—' for u in units)}")
                unit = next(iter(units)) if len(units) == 1 else None
            else:
                unit = UNIT_LABEL.get(fn.unit, fn.unit)
            if fn.name in ("sum", "avg", "twa") and any(s.semantics == "counter" for s in series):
                warnings.append("the series are cumulative counters: you probably want 'delta'")
        info["unit"] = d.unit or unit
        groups = sorted({self.catalog.group_key(s, d.group_by) for s in series}) if not errors else []
        info["groups"] = groups
        if d.window and not errors:
            t_from = self._backfill_from(d, now)
            w = windows.generate(d.window.model_dump(), t_from, now, now)
            info["backfill_from"] = t_from
            info["windows"] = len(w)
            rows = len(series) * max(1, (now - t_from) // 60_000)
            cls = "low" if rows < 2_000_000 else "medium" if rows < 20_000_000 else "high"
            info["cost"] = {"class": cls, "partial_rows": rows, "result_rows": len(w) * max(1, len(groups))}
            cov = self.ingestor.coverage()
            if cov["from"] and t_from < cov["from"]:
                info["needs_history_from_source"] = True
                warnings.append("the requested history starts before the data already in AISEAM: it will be read from the source")
        info.update({"errors": errors, "warnings": warnings, "ok": not errors})
        return info

    # ------------------------------------------------------------------ compute
    def compute(self, d: AggregationDef, t_from: int, t_to: int, now: int | None = None) -> list[dict]:
        now = now or now_ms()
        if d.type == "derived":
            return self._compute_derived(d, t_from, t_to, now)
        fn = self.registry.get(d.function)
        expr = render_expr(fn, d.params)
        series = self._series_for(d)
        wins = windows.generate(d.window.model_dump(), t_from, t_to, now)
        if not series or not wins:
            return []
        win_df = pd.DataFrame(wins, columns=["w_start", "w_end", "label"])
        grp_df = pd.DataFrame([(s.key, self.catalog.group_key(s, d.group_by)) for s in series],
                              columns=["series_key", "grp"])
        table = "p_num" if fn.source == "num" else "p_state"
        samples = "sum(p.n)" if fn.source == "num" else "count(*)"
        lo, hi = int(win_df.w_start.min()), int(win_df.w_end.max())
        sql = f"""
            SELECT w.w_start, w.w_end, w.label, g.grp, {expr} AS value, {samples} AS samples
            FROM _win w
            JOIN {table} p ON p.bucket >= w.w_start AND p.bucket < w.w_end
            JOIN _grp g ON g.series_key = p.series_key
            WHERE p.bucket >= {lo} AND p.bucket < {hi}
            GROUP BY w.w_start, w.w_end, w.label, g.grp
            ORDER BY w.w_start, g.grp
        """
        with self.db.lock:
            con = self.db.con
            con.register("stg_win", win_df)
            con.register("stg_grp", grp_df)
            con.execute("CREATE OR REPLACE TEMP TABLE _win AS SELECT * FROM stg_win").fetchall()
            con.execute("CREATE OR REPLACE TEMP TABLE _grp AS SELECT * FROM stg_grp").fetchall()
            con.unregister("stg_win")
            con.unregister("stg_grp")
            cur = con.execute(sql)
            cols = [c[0] for c in cur.description]
            rows = [dict(zip(cols, r)) for r in cur.fetchall()]
        for r in rows:
            r["complete"] = r["w_end"] <= now
            if r["value"] is not None:
                r["value"] = float(r["value"])
        return rows

    def _compute_derived(self, d: AggregationDef, t_from: int, t_to: int, now: int) -> list[dict]:
        per_input: dict[str, dict] = {}
        for alias, src in d.inputs.items():
            sd = self.definition(src)
            rows = self.compute(sd, t_from, t_to, now)
            per_input[alias] = {(r["w_start"], r["grp"]): r for r in rows}
        keys = set().union(*[set(v) for v in per_input.values()]) if per_input else set()
        out = []
        for k in sorted(keys):
            vals = {a: (per_input[a].get(k) or {}).get("value") for a in per_input}
            base = next(per_input[a][k] for a in per_input if k in per_input[a])
            out.append({"w_start": base["w_start"], "w_end": base["w_end"], "label": base["label"],
                        "grp": base["grp"], "value": expressions.evaluate(d.expression, vals),
                        "samples": None, "complete": base["w_end"] <= now, "inputs": vals})
        return out

    # ------------------------------------------------------------------ materialization
    def _store(self, name: str, version: int, rows: list[dict]):
        if not rows:
            return
        now = now_ms()
        df = pd.DataFrame([(name, version, r["w_start"], r["w_end"], r["label"], r["grp"],
                            r["value"], r.get("samples"), now) for r in rows],
                          columns=["name", "version", "window_start", "window_end", "label", "grp",
                                   "value", "samples", "computed_at"])
        df["value"] = pd.array(df["value"], dtype="Float64")
        df["samples"] = pd.array(df["samples"], dtype="Int64")
        with self.db.lock:
            self.db.con.register("stg_res", df)
            self.db.con.execute("INSERT OR REPLACE INTO agg_results SELECT * FROM stg_res").fetchall()
            self.db.con.unregister("stg_res")

    def materialize(self, name: str, full: bool = False, job_id: str | None = None) -> int:
        row = self.get(name)
        d = AggregationDef(**row["definition"])
        now = now_ms()
        if full:
            t_from = self._backfill_from(d, now)
            if d.type == "metric":
                series = self._series_for(d)
            else:  # derived: needs the history of the series of every input
                series = [s for src in d.inputs.values() for s in self._series_for(self.definition(src))]
            if series:
                self.ingestor.extend_back(series, t_from, job_id)
        else:
            spec = d.window.model_dump() if d.window else self.plan(d).get("window") or {"type": "fixed", "size": "1h"}
            t_from = now - windows.nominal_length(spec) - 2 * d.refresh_s * 1000
        rows = self.compute(d, t_from, now, now)
        self._store(name, row["version"], rows)
        self.db.execute("UPDATE aggregations SET last_run = ?, last_error = NULL, status = 'active' WHERE name = ?",
                        [now, name])
        if job_id:
            jobs.update(job_id, progress=1.0, status="completed", message=f"{len(rows)} windows×groups computed")
        return len(rows)

    def run_backfill(self, name: str, jid: str | None = None):
        jid = jid or jobs.create("backfill", f"History of {name}", aggregation=name)
        self.db.execute("UPDATE aggregations SET status = 'backfilling' WHERE name = ?", [name])
        try:
            n = self.materialize(name, full=True, job_id=jid)
            events.add("aggregation", f"History of '{name}' ready ({n} results)", name=name)
        except Exception as e:  # noqa: BLE001
            jobs.update(jid, status="failed", message=str(e))
            self.db.execute("UPDATE aggregations SET status = 'error', last_error = ? WHERE name = ?", [str(e), name])
            events.add("error", f"History of '{name}' failed: {e}", name=name)
        return jid

    def tick(self):
        """One scheduler tick: refresh aggregations that are due, remove expired ones."""
        now = now_ms()
        rows = self.db.query("SELECT name, definition, last_run, status, expires_at FROM aggregations")
        rows.sort(key=lambda r: json.loads(r["definition"]).get("type") == "derived")  # metrics first
        for r in rows:
            if r["expires_at"] and r["expires_at"] < now:
                self.delete(r["name"], reason="expired")
                continue
            if r["status"] in ("backfilling", "paused"):
                continue
            d = json.loads(r["definition"])
            if r["last_run"] and now - r["last_run"] < d.get("refresh_s", 60) * 1000:
                continue
            try:
                self.materialize(r["name"])
            except Exception as e:  # noqa: BLE001
                self.db.execute("UPDATE aggregations SET status = 'error', last_error = ? WHERE name = ?",
                                [str(e), r["name"]])

    # ------------------------------------------------------------------ write
    def create(self, d: AggregationDef, owner: str = "user", ttl_h: float | None = None,
               background=None) -> dict:
        if self.db.scalar("SELECT count(*) FROM aggregations WHERE name = ?", [d.name]):
            raise ValueError(f"an aggregation named '{d.name}' already exists")
        p = self.plan(d)
        if not p["ok"]:
            raise ValueError("; ".join(p["errors"]))
        now = now_ms()
        expires = now + int(ttl_h * 3_600_000) if ttl_h else None
        body = json.dumps(d.model_dump(exclude_none=True))
        self.db.execute("INSERT INTO aggregations VALUES (?, 1, ?, ?, 'pending', ?, ?, ?, NULL, NULL)",
                        [d.name, body, owner, now, now, expires])
        self.db.execute("INSERT OR REPLACE INTO aggregation_versions VALUES (?, 1, ?, ?)", [d.name, body, now])
        events.add("aggregation", f"Created '{d.name}' (v1) by {owner}", name=d.name)
        self.on_change()
        jid = None
        if background:
            jid = jobs.create("backfill", f"History of {d.name}", aggregation=d.name)
            background(lambda: self.run_backfill(d.name, jid))
        return {"name": d.name, "version": 1, "plan": p, "job": jid}

    def update(self, name: str, d: AggregationDef, background=None) -> dict:
        cur = self.get(name)
        if d.name != name:
            raise ValueError("the name cannot change: create a new aggregation")
        p = self.plan(d)
        if not p["ok"]:
            raise ValueError("; ".join(p["errors"]))
        body = json.dumps(d.model_dump(exclude_none=True))
        if json.loads(body) == cur["definition"]:
            return {"name": name, "version": cur["version"], "changed": False}
        v = cur["version"] + 1
        now = now_ms()
        self.db.execute("UPDATE aggregations SET version = ?, definition = ?, updated_at = ?, status = 'pending', "
                        "last_run = NULL WHERE name = ?", [v, body, now, name])
        self.db.execute("INSERT INTO aggregation_versions VALUES (?, ?, ?, ?)", [name, v, body, now])
        self.db.execute("DELETE FROM agg_results WHERE name = ? AND version < ?", [name, v])
        events.add("aggregation", f"Updated '{name}' to v{v}: history being recomputed", name=name)
        self.on_change()
        jid = None
        if background:
            jid = jobs.create("backfill", f"Recompute {name} v{v}", aggregation=name)
            background(lambda: self.run_backfill(name, jid))
        return {"name": name, "version": v, "changed": True, "plan": p, "job": jid}

    def delete(self, name: str, reason: str = "deleted"):
        dependants = [r["name"] for r in self.list()
                      if name in (r["definition"].get("inputs") or {}).values()]
        if dependants and reason == "deleted":
            raise ValueError(f"'{name}' is used by: {dependants}. Delete those first.")
        self.db.execute("DELETE FROM aggregations WHERE name = ?", [name])
        self.db.execute("DELETE FROM aggregation_versions WHERE name = ?", [name])
        self.db.execute("DELETE FROM agg_results WHERE name = ?", [name])
        events.add("aggregation", f"Aggregation '{name}' {reason}", name=name)
        self.on_change()

    def results(self, name: str, t_from: int | None = None, t_to: int | None = None,
                group: str | None = None, last: int | None = None) -> dict:
        row = self.get(name)
        d = AggregationDef(**row["definition"])
        sql = "SELECT window_start, window_end, label, grp, value, samples FROM agg_results WHERE name = ? AND version = ?"
        params: list = [name, row["version"]]
        if t_from is not None:
            sql += " AND window_end > ?"
            params.append(t_from)
        if t_to is not None:
            sql += " AND window_start < ?"
            params.append(t_to)
        if group:
            sql += " AND (grp = ? OR grp LIKE ?)"
            params += [group, group.rstrip("/") + "/%"]
        sql += " ORDER BY window_start, grp"
        rows = self.db.query(sql, params)
        if last:
            starts = sorted({r["window_start"] for r in rows})[-last:]
            rows = [r for r in rows if r["window_start"] in set(starts)]
        now = now_ms()
        for r in rows:
            r["complete"] = r["window_end"] <= now
        plan = self.plan(d)
        return {
            "name": name, "version": row["version"], "title": d.title, "unit": plan.get("unit"),
            "function": d.function, "window": plan.get("window_text"), "group_by": plan.get("group_by", d.group_by),
            "status": row["status"], "last_run": row["last_run"], "count": len(rows), "results": rows,
        }
