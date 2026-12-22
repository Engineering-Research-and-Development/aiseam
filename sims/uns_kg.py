"""Simulated UNS Knowledge Graph: a semantic catalog of the plant.

Exposes the minimal contract AISEAM expects from a KG:
- GET /uns/v1/schema    path convention (ISA-95 levels, naming rule, wildcards)
- GET /uns/v1/nodes     the full tree; leaves carry the Clawdite UUIDs (ETag / If-None-Match)
- GET /uns/v1/changes   change events since version N
"""
from __future__ import annotations

import time

from fastapi import FastAPI, Header, Response

from sims import plant

app = FastAPI(title="UNS Knowledge Graph (simulated)", version="0.2-sim",
              description="Semantic catalog: maps Clawdite entities into a Unified Namespace.")
_events: list[dict] = []
_last = {"key": None, "version": 1}


DRIFT_ASSET = "robot-1"


def _version() -> int:
    st = plant.sim_state()
    key = (st.get("robot9", False), st.get("fault_drift", False))
    if _last["key"] is None:
        _last["key"] = key
    elif key != _last["key"]:
        _last["key"] = key
        _last["version"] += 1
        _events.append({"version": _last["version"], "type": "nodes_changed",
                        "paths": [plant.ASSET_BY_NAME["robot-9"].path, plant.ASSET_BY_NAME[DRIFT_ASSET].path + "/pressure"],
                        "at": int(time.time() * 1000)})
    return _last["version"]


def _node(path: str, kind: str, **extra) -> dict:
    parent = path.rsplit("/", 1)[0] if "/" in path else None
    return {"id": f"urn:uns:{plant.uid('uns', path)}", "path": path, "name": path.rsplit("/", 1)[-1],
            "kind": kind, "parent": f"urn:uns:{plant.uid('uns', parent)}" if parent else None, **extra}


DATA_SOURCE = {"energy": "influxdb", "fatigue": "timescaledb", "heart-rate": "timescaledb", "vibration": "csv"}


def build_nodes() -> list[dict]:
    nodes: dict[str, dict] = {}
    for a in plant.visible_assets():
        parts = a.path.split("/")
        for i in range(1, len(parts)):
            p = "/".join(parts[:i])
            if p not in nodes:
                ent = None
                if i == 4:
                    ent = plant.uid("entity", parts[3])
                if i == 5:
                    ent = plant.uid("entity", parts[3], parts[4])
                nodes[p] = _node(p, plant.LEVELS[i - 1], **({"clawdite": {"entityId": ent}} if ent else {}))
        nodes[a.path] = _node(a.path, "asset", assetType=a.model, clawdite={"entityId": a.id},
                              labels={"model": plant.MODELS[a.model]["name"]})
        for s in a.signals:
            leaf = f"{a.path}/{s.key}"
            nodes[leaf] = _node(leaf, s.kind,
                                clawdite={"entityId": a.id, "descriptorId": plant.clawdite_descriptor_id(a.model, s.key)},
                                semantics={f: "counter" for f, _ in s.fields} if s.semantics == "counter" else {},
                                labels={"descriptor": s.clawdite_name},
                                # where the graph says each signal's history is kept (Clawdite unless stated)
                                **({"dataSource": DATA_SOURCE[s.key]} if s.key in DATA_SOURCE else {}))
    if plant.sim_state().get("fault_drift"):
        # fault: the knowledge graph declares a signal that Clawdite does not have (model drift)
        a = plant.ASSET_BY_NAME[DRIFT_ASSET]
        leaf = f"{a.path}/pressure"
        nodes[leaf] = _node(leaf, "measurement", clawdite={"entityId": a.id, "descriptorId": plant.uid("descriptor", a.model, "pressure")},
                            semantics={}, labels={"descriptor": "HydraulicPressure"})
    return sorted(nodes.values(), key=lambda n: n["path"])


@app.get("/uns/v1/schema", tags=["UNS"])
def schema():
    return {"version": _version(), "levels": plant.LEVELS, "leafKinds": ["measurement", "state"], "separator": "/",
            "namingRule": plant.NAMING_RULE, "wildcards": {"single": "+", "multi": "#"},
            "notes": "Lowercase paths, words separated by hyphens. Leaves carry the Clawdite UUIDs."}


@app.get("/uns/v1/nodes", tags=["UNS"])
def nodes(response: Response, if_none_match: str | None = Header(default=None)):
    etag = f'"{_version()}"'
    if if_none_match == etag:
        return Response(status_code=304, headers={"ETag": etag})
    response.headers["ETag"] = etag
    return {"version": _last["version"], "nodes": build_nodes()}


@app.get("/uns/v1/changes", tags=["UNS"])
def changes(since: int = 0):
    return {"version": _version(), "events": [e for e in _events if e["version"] > since]}


@app.get("/health")
def health():
    return {"status": "ok", "service": "uns-kg", "version": _version()}
