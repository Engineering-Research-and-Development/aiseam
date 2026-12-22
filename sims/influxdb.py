"""Simulated InfluxDB speaking the v1 query API (/query + InfluxQL), as served by InfluxDB 1.x,
2.x (v1 compatibility) and 3.x Core.

Data layout (database "plant"): measurement = signal (temperature, vibration, energy, status,
heart-rate, fatigue); tags asset, line, cell, unit, kind; fields as in the plant model.
Supported statements: SHOW MEASUREMENTS; SHOW FIELD KEYS FROM "m"; SHOW TAG VALUES FROM "m"
WITH KEY = "k" [WHERE "asset" = 'a']; SELECT <fields|*> FROM "m" WHERE "asset" = 'a'
AND time >= <n>ms AND time <= <n>ms [ORDER BY time DESC] [LIMIT n].
"""
from __future__ import annotations

import os
import re

from fastapi import FastAPI, Query, Request, Response
from fastapi.responses import JSONResponse

from sims import plant

app = FastAPI(title="InfluxDB (simulated, v1 query API)", version="1.8-sim")
DB = os.getenv("SIM_INFLUX_DB", "plant")
TOKEN = os.getenv("SIM_INFLUX_TOKEN", "")


def _err(msg: str, code: int = 400):
    return JSONResponse({"results": [{"statement_id": 0, "error": msg}]}, status_code=code)


def _series(name, columns, values, tags=None):
    s = {"name": name, "columns": columns, "values": values}
    if tags:
        s["tags"] = tags
    return {"results": [{"statement_id": 0, "series": [s]}]}


def _assets_for(signal: str, asset: str | None = None):
    return [a for a in plant.ASSETS if signal in [s.key for s in a.signals] and (asset is None or a.name == asset)]


def _ident(s: str) -> str:
    return s.strip().strip('"')


SELECT = re.compile(
    r'^SELECT\s+(?P<fields>.+?)\s+FROM\s+(?P<m>"[^"]+"|\w+)\s+WHERE\s+"?asset"?\s*=\s*\'(?P<asset>[^\']+)\''
    r'(?:\s+AND\s+time\s*>=\s*(?P<from>\d+)ms)?(?:\s+AND\s+time\s*<=\s*(?P<to>\d+)ms)?'
    r'(?:\s+ORDER\s+BY\s+time\s+(?P<order>ASC|DESC))?(?:\s+LIMIT\s+(?P<limit>\d+))?\s*;?$', re.I | re.S)


@app.get("/ping")
@app.head("/ping")
def ping():
    return Response(status_code=204, headers={"X-Influxdb-Version": "1.8-sim", "X-Influxdb-Build": "OSS"})


@app.api_route("/query", methods=["GET", "POST"])
async def query(request: Request, q: str | None = Query(None), db: str | None = Query(None), epoch: str | None = None):
    if TOKEN and request.headers.get("authorization", "") not in (f"Token {TOKEN}", f"Bearer {TOKEN}"):
        return _err("authorization failed", 401)
    if q is None and request.method == "POST":
        form = await request.form()
        q, db = form.get("q"), form.get("db") or db
    if not q:
        return _err("missing required parameter \"q\"")
    if db and db != DB:
        return _err(f"database not found: {db}", 404)
    stmt = q.strip()
    up = stmt.upper()
    if up.startswith("SHOW DATABASES"):
        return _series("databases", ["name"], [[DB]])
    if up.startswith("SHOW MEASUREMENTS"):
        return _series("measurements", ["name"], [[k] for k in sorted(plant.SIGNALS)])
    m = re.match(r'^SHOW\s+FIELD\s+KEYS\s+FROM\s+("[^"]+"|\w+)', stmt, re.I)
    if m:
        sig = plant.SIGNALS.get(_ident(m.group(1)))
        if not sig:
            return {"results": [{"statement_id": 0}]}
        return _series(sig.key, ["fieldKey", "fieldType"],
                       [[f, "float" if t == "NUMBER" else "string"] for f, t in sig.fields])
    m = re.match(r'^SHOW\s+TAG\s+VALUES\s+FROM\s+("[^"]+"|\w+)\s+WITH\s+KEY\s*=\s*"?(\w+)"?'
                 r'(?:\s+WHERE\s+"?asset"?\s*=\s*\'([^\']+)\')?', stmt, re.I)
    if m:
        sig = plant.SIGNALS.get(_ident(m.group(1)))
        key, asset = m.group(2), m.group(3)
        assets = _assets_for(sig.key, asset) if sig else []
        if not assets:
            return {"results": [{"statement_id": 0}]}
        vals = {"unit": sig.unit, "kind": sig.semantics, "line": None, "cell": None}
        if key in ("asset", "line", "cell"):
            rows = sorted({getattr(a, "name" if key == "asset" else key) for a in assets})
        else:
            rows = [vals.get(key)] if vals.get(key) else []
        return _series(sig.key, ["key", "value"], [[key, v] for v in rows])
    m = SELECT.match(stmt)
    if m:
        sig = plant.SIGNALS.get(_ident(m.group("m")))
        asset = m.group("asset")
        if not sig or not _assets_for(sig.key, asset):
            return {"results": [{"statement_id": 0}]}
        a = plant.ASSET_BY_NAME[asset]
        now = plant.now_ms()
        t_from = int(m.group("from")) if m.group("from") else now - 3_600_000
        t_to = min(int(m.group("to")) if m.group("to") else now, now)
        order, limit = (m.group("order") or "ASC").upper(), int(m.group("limit")) if m.group("limit") else None
        if order == "DESC" and limit and not m.group("from"):
            recs = []
            span = max(3_600_000, limit * plant.PERIOD_MS * 2)
            while len(recs) < limit and span <= 8 * 86_400_000:
                recs = plant.series_samples(asset, sig.key, now - span, now)
                span *= 4
        else:
            recs = plant.series_samples(asset, sig.key, t_from, t_to)
        if order == "DESC":
            recs = recs[::-1]
        if limit:
            recs = recs[:limit]
        all_fields = [f for f, _ in sig.fields]
        wanted = all_fields if m.group("fields").strip() == "*" else [_ident(x) for x in m.group("fields").split(",")]
        wanted = [f for f in wanted if f in all_fields]
        tag_cols = ["asset", "cell", "kind", "line", "unit"] if m.group("fields").strip() == "*" else []
        tags = {"asset": a.name, "cell": a.cell, "kind": sig.semantics, "line": a.line, "unit": sig.unit or ""}
        cols = ["time"] + sorted(tag_cols + wanted)
        values = [[r["timestamp"] if c == "time" else r.get(c, tags.get(c)) for c in cols] for r in recs]
        if not values:
            return {"results": [{"statement_id": 0}]}
        return _series(sig.key, cols, values)
    return _err(f"statement not supported by the simulator: {stmt[:80]}")


@app.get("/health")
def health():
    return {"status": "ok", "service": "influxdb"}
