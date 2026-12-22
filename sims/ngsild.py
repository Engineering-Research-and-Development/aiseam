"""Simulated NGSI-LD context broker with the temporal API (Orion-LD + Mintaka style).

- GET /ngsi-ld/v1/entities?type=...           Enterprise, Site, Area, Line, Cell, Machine, Worker
  hierarchy through the `partOf` relationship; telemetry properties carry observedAt,
  unitCode and a `signalKind` sub-property.
- GET /ngsi-ld/v1/temporal/entities/{id}?attrs=...&timerel=between&timeAt=...&endTimeAt=...
  &options=temporalValues&pageSize=N|lastN=N   ->  {"attr": {"type": "Property", "values": [[v, t], ...]}}
"""
from __future__ import annotations

from datetime import datetime, timezone

import threading

from fastapi import Body, FastAPI, HTTPException, Query, Response

from sims import plant

app = FastAPI(title="NGSI-LD broker (simulated)", version="1.8-sim",
              description="Context entities + temporal API for the simulated plant.")
CTX = "https://uri.etsi.org/ngsi-ld/v1/ngsi-ld-core-context-v1.8.jsonld"
WRITTEN: dict[str, dict] = {}     # entities written by clients
_lock = threading.Lock()


def iso(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def parse_iso(s: str) -> int:
    return int(datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp() * 1000)


def urn(kind: str, key: str) -> str:
    return f"urn:ngsi-ld:{kind}:{key}"


def _value(s: plant.Signal, rec: dict):
    if len(s.fields) == 1:
        return rec[s.fields[0][0]]
    return {f: rec[f] for f, _ in s.fields}


def build() -> list[dict]:
    out = [{"id": urn("Enterprise", plant.ENTERPRISE), "type": "Enterprise", "name": {"type": "Property", "value": plant.ENTERPRISE}},
           {"id": urn("Site", plant.SITE), "type": "Site", "name": {"type": "Property", "value": plant.SITE},
            "partOf": {"type": "Relationship", "object": urn("Enterprise", plant.ENTERPRISE)}},
           {"id": urn("Area", plant.AREA), "type": "Area", "name": {"type": "Property", "value": plant.AREA},
            "partOf": {"type": "Relationship", "object": urn("Site", plant.SITE)}}]
    for line in plant.LINES:
        out.append({"id": urn("Line", line), "type": "Line", "name": {"type": "Property", "value": line},
                    "partOf": {"type": "Relationship", "object": urn("Area", plant.AREA)}})
    for line, cell in plant.cells():
        out.append({"id": urn("Cell", f"{line}.{cell}"), "type": "Cell", "name": {"type": "Property", "value": cell},
                    "partOf": {"type": "Relationship", "object": urn("Line", line)}})
    now = plant.now_ms()
    for a in plant.visible_assets():
        etype = "Worker" if a.model == "operator" else "Machine"
        e = {"id": urn(etype, a.name), "type": etype, "name": {"type": "Property", "value": a.name},
             "model": {"type": "Property", "value": plant.MODELS[a.model]["name"]},
             "partOf": {"type": "Relationship", "object": urn("Cell", f"{a.line}.{a.cell}")}}
        for s in a.signals:
            rec = plant.last_sample(a.name, s.key, now)
            p = {"type": "Property", "value": _value(s, rec) if rec else None,
                 "observedAt": iso(rec["timestamp"]) if rec else iso(now),
                 "signalKind": {"type": "Property", "value": s.semantics},
                 "signalType": {"type": "Property", "value": s.kind}}
            if s.unit_code:
                p["unitCode"] = s.unit_code
                p["unitText"] = {"type": "Property", "value": s.unit}
            if s.categories:
                p["categories"] = {"type": "Property", "value": list(s.categories)}
            e[s.key] = p
        out.append(e)
    return out


@app.get("/ngsi-ld/v1/entities", tags=["NGSI-LD"])
def entities(type: str | None = None, limit: int = Query(100, le=1000), offset: int = 0):
    with _lock:
        items = build() + list(WRITTEN.values())
    if type:
        allowed = set(type.split(","))
        items = [e for e in items if e["type"] in allowed]
    return items[offset:offset + limit]


@app.post("/ngsi-ld/v1/entityOperations/upsert", tags=["NGSI-LD"], status_code=204)
def upsert(body: list = Body(...), options: str = "update"):
    with _lock:
        for e in body:
            if not isinstance(e, dict) or "id" not in e or "type" not in e:
                raise HTTPException(400, "each entity needs id and type")
            cur = WRITTEN.get(e["id"], {}) if options == "update" else {}
            WRITTEN[e["id"]] = {**cur, **{k: v for k, v in e.items() if k != "@context"}}
    return Response(status_code=204)


@app.get("/ngsi-ld/v1/entities/{eid}", tags=["NGSI-LD"])
def entity(eid: str):
    with _lock:
        if eid in WRITTEN:
            return WRITTEN[eid]
    for e in build():
        if e["id"] == eid:
            return e
    raise HTTPException(404, "entity not found")


@app.get("/ngsi-ld/v1/types", tags=["NGSI-LD"])
def types():
    return {"id": "urn:ngsi-ld:EntityTypeList:1", "type": "EntityTypeList",
            "typeList": ["Enterprise", "Site", "Area", "Line", "Cell", "Machine", "Worker"]}


@app.get("/ngsi-ld/v1/temporal/entities/{eid}", tags=["NGSI-LD temporal"])
def temporal(eid: str, attrs: str, timerel: str = "between", timeAt: str | None = None, endTimeAt: str | None = None,
             options: str | None = None, pageSize: int = Query(1000, le=10_000), lastN: int | None = None):
    try:
        etype, name = eid.split(":")[2], eid.split(":")[3]
    except IndexError:
        raise HTTPException(400, "invalid entity id")
    a = plant.ASSET_BY_NAME.get(name)
    if not a or etype not in ("Machine", "Worker"):
        raise HTTPException(404, "entity not found")
    now = plant.now_ms()
    t_from = parse_iso(timeAt) if timeAt else now - 3_600_000
    t_to = parse_iso(endTimeAt) if endTimeAt and timerel == "between" else now
    if timerel == "after":
        t_to = now
    if timerel == "before":
        t_from, t_to = now - 7 * 86_400_000, parse_iso(timeAt)
    out = {"id": eid, "type": etype}
    for attr in attrs.split(","):
        s = plant.SIGNALS.get(attr)
        if not s or s.key not in [x.key for x in a.signals]:
            continue
        recs = plant.series_samples(a.name, s.key, t_from, t_to)
        recs = recs[-lastN:] if lastN else recs[:pageSize]
        vals = [[_value(s, r), iso(r["timestamp"])] for r in recs]
        if options and "temporalValues" in options:
            out[attr] = {"type": "Property", "values": vals}
        else:
            out[attr] = [{"type": "Property", "value": v, "observedAt": t} for v, t in vals]
    return out


@app.get("/health")
def health():
    return {"status": "ok", "service": "ngsi-ld"}
