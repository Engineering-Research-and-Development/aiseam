"""Simulated Clawdite: Orchestrator REST + HDM REST.

Mirrors the v0.4 docs: FactoryEntity / MeasurementDescriptor / StateDescriptor, the four HDM
read modes, paginated responses wrapped in `payload` like the generated clients. The exact
paths of the real APIs live in each instance's Swagger: here they are a reasonable guess,
isolated in AISEAM's Clawdite adapter.
Functional modules (other HDT services) can register outputs + StateDescriptors
and publish states on MQTT topics HDT/{entity}/state/{descriptor}; they are then readable via HDM.
"""
from __future__ import annotations

import os
import threading
import uuid

from fastapi import Body, Depends, FastAPI, Header, HTTPException, Query

from sims import plant

API_KEY = os.getenv("SIM_CLAWDITE_API_KEY", "")
CREATION = "2026-01-01T00:00:00"
MAX_INTERVAL_MS = 31 * 86_400_000
FACTORY = {"id": plant.uid("factory", "demo-plant"), "name": "Demo plant"}


descriptor_id = plant.clawdite_descriptor_id
model_id = plant.clawdite_model_id


app = FastAPI(title="Clawdite (simulated) - Orchestrator + HDM", version="0.4-sim",
              description="Simulator for the AISEAM PoC. Deterministic data generated on the fly.")


def check_key(x_api_key: str | None = Header(default=None)):
    if API_KEY and x_api_key != API_KEY:
        raise HTTPException(401, "missing or wrong API key")


def wrap(payload):
    return {"payload": payload, "status": "OK"}


# --------------------------------------------------------------------------- model
DESCRIPTORS: dict[str, dict] = {}
for mkey, m in plant.MODELS.items():
    for skey in m["signals"]:
        s = plant.SIGNALS[skey]
        did = descriptor_id(mkey, skey)
        base = {"id": did, "name": s.clawdite_name, "description": f"{s.clawdite_name} ({m['name']})",
                "factoryEntityModelId": model_id(mkey), "category": None, "scale": None, "taxonomy": None,
                "_signal": skey}
        if s.kind == "measurement":
            DESCRIPTORS[did] = {**base, "type": "MeasurementDescriptor", "fields": dict(s.fields),
                                "unitOfMeasure": {"name": s.unit, "symbol": s.unit} if s.unit else None}
        else:
            param, ptype = s.fields[0]
            DESCRIPTORS[did] = {**base, "type": "StateDescriptor",
                                "functionalModuleOutput": {"id": plant.uid("fmo", mkey, skey), "outputParamName": param,
                                                           "functionalModuleId": plant.uid("fm", skey)},
                                "block": {"type": "CategoryBased", "categories": list(s.categories)} if s.categories
                                else {"type": "NumberBased"}, "valueType": ptype}

ENTITIES: dict[str, dict] = {}
for line in plant.LINES:
    ENTITIES[plant.uid("entity", line)] = {"model": "line", "referenceCode": line, "parent": None}
for line, cell in plant.cells():
    ENTITIES[plant.uid("entity", line, cell)] = {"model": "cell", "referenceCode": cell,
                                                 "parent": plant.uid("entity", line)}
for a in plant.ASSETS:
    ENTITIES[a.id] = {"model": a.model, "referenceCode": a.name, "parent": plant.uid("entity", a.line, a.cell),
                      "asset": a.name}
MODEL_NAMES = {"line": "Assembly line", "cell": "Work cell", **{k: v["name"] for k, v in plant.MODELS.items()}}

# functional modules registered at runtime and their published states
MODULES: dict[str, dict] = {}
OUTPUTS: dict[str, dict] = {}
PUBLISHED: dict[tuple[str, str], list[dict]] = {}
_lock = threading.Lock()


def entity_dto(eid: str) -> dict:
    e = ENTITIES[eid]
    if e.get("asset") == RENAMED and plant.sim_state().get("fault_rename"):
        eid = plant.uid("entity-v2", e["asset"])
    return {"id": eid, "type": "Worker" if e["model"] == "operator" else "FactoryEntity",
            "referenceCode": e["referenceCode"], "creationDate": CREATION, "factoryEntityModelId": model_id(e["model"]),
            "parentId": e["parent"], "factoryId": FACTORY["id"]}


def _public(d: dict) -> dict:
    return {k: v for k, v in d.items() if not k.startswith("_")}


ORCH = "/orchestrator/api/v1"


@app.get(f"{ORCH}/factories", tags=["Orchestrator"], dependencies=[Depends(check_key)])
def factories():
    return wrap([FACTORY])


@app.get(f"{ORCH}/factory-entities", tags=["Orchestrator"], dependencies=[Depends(check_key)])
def factory_entities(referenceCode: str | None = None):
    return wrap([entity_dto(e) for e, v in ENTITIES.items() if not referenceCode or v["referenceCode"] == referenceCode])


@app.get(f"{ORCH}/factory-entities/{{eid}}", tags=["Orchestrator"], dependencies=[Depends(check_key)])
def factory_entity(eid: str):
    if eid not in ENTITIES:
        raise HTTPException(404, "FactoryEntity not found")
    return wrap(entity_dto(eid))


@app.get(f"{ORCH}/factory-entity-models/{{mid}}", tags=["Orchestrator"], dependencies=[Depends(check_key)])
def factory_entity_model(mid: str):
    for k, name in MODEL_NAMES.items():
        if model_id(k) == mid:
            return wrap({"id": mid, "name": name,
                         "abstractDescriptorIds": [d["id"] for d in DESCRIPTORS.values() if d["factoryEntityModelId"] == mid]})
    raise HTTPException(404, "FactoryEntityModel not found")


@app.get(f"{ORCH}/abstract-descriptors", tags=["Orchestrator"], dependencies=[Depends(check_key)])
def abstract_descriptors(factoryEntityModelId: str | None = None):
    return wrap([_public(d) for d in DESCRIPTORS.values()
                 if not factoryEntityModelId or d["factoryEntityModelId"] == factoryEntityModelId])


@app.get(f"{ORCH}/abstract-descriptors/{{did}}", tags=["Orchestrator"], dependencies=[Depends(check_key)])
def abstract_descriptor(did: str):
    if did not in DESCRIPTORS:
        raise HTTPException(404, "descriptor not found")
    return wrap(_public(DESCRIPTORS[did]))


@app.get(f"{ORCH}/functional-modules", tags=["Orchestrator"], dependencies=[Depends(check_key)])
def functional_modules():
    return wrap(list(MODULES.values()))


@app.post(f"{ORCH}/functional-modules", tags=["Orchestrator"], dependencies=[Depends(check_key)])
def create_functional_module(body: dict = Body(...)):
    with _lock:
        for m in MODULES.values():
            if m["name"] == body.get("name"):
                return wrap(m)
        m = {"id": str(uuid.uuid4()), "name": body.get("name"), "description": body.get("description", "")}
        MODULES[m["id"]] = m
        return wrap(m)


@app.post(f"{ORCH}/functional-module-outputs", tags=["Orchestrator"], dependencies=[Depends(check_key)])
def create_output(body: dict = Body(...)):
    with _lock:
        for o in OUTPUTS.values():
            if o["functionalModuleId"] == body.get("functionalModuleId") and o["outputParamName"] == body.get("outputParamName"):
                return wrap(o)
        o = {"id": str(uuid.uuid4()), "functionalModuleId": body.get("functionalModuleId"),
             "outputParamName": body.get("outputParamName")}
        OUTPUTS[o["id"]] = o
        return wrap(o)


@app.post(f"{ORCH}/state-descriptors", tags=["Orchestrator"], dependencies=[Depends(check_key)])
def create_state_descriptor(body: dict = Body(...)):
    with _lock:
        for d in DESCRIPTORS.values():
            if d.get("type") == "StateDescriptor" and d.get("functionalModuleOutput", {}).get("id") == body.get(
                    "functionalModuleOutputId") and d["factoryEntityModelId"] == body.get("factoryEntityModelId"):
                return wrap(_public(d))
        out = OUTPUTS.get(body.get("functionalModuleOutputId"))
        did = str(uuid.uuid4())
        DESCRIPTORS[did] = {"id": did, "type": "StateDescriptor", "name": body.get("name"),
                            "description": body.get("description", ""), "factoryEntityModelId": body.get("factoryEntityModelId"),
                            "functionalModuleOutput": out, "block": {"type": "NumberBased"}, "valueType": "NUMBER",
                            "_signal": None}
        return wrap(_public(DESCRIPTORS[did]))


# --------------------------------------------------------------------------- HDM
RENAMED = "press-2"


def _faults():
    st = plant.sim_state()
    if st.get("fault_outage"):
        raise HTTPException(503, "historical data manager unavailable (simulated outage)")
    return st


def _resolve(descriptor: str, entity: str):
    st = _faults()
    if st.get("fault_rename") and ENTITIES.get(entity, {}).get("asset") == RENAMED:
        raise HTTPException(404, "unknown factoryEntityId (the entity was re-created with a new id)")
    d, e = DESCRIPTORS.get(descriptor), ENTITIES.get(entity)
    if not d or not e:
        raise HTTPException(404, "unknown abstractDescriptorId or factoryEntityId")
    if model_id(e["model"]) != d["factoryEntityModelId"]:
        raise HTTPException(400, "the descriptor does not belong to the entity model")
    return d, e


def _records(d: dict, e: dict, eid: str, t_from: int, t_to: int) -> list[dict]:
    if d.get("_signal") and e.get("asset"):
        return plant.series_samples(e["asset"], d["_signal"], t_from, t_to)
    with _lock:
        return [r for r in PUBLISHED.get((eid, d["id"]), []) if t_from <= r["timestamp"] <= t_to]


def _page(items: list, page: int, size: int, total: int) -> dict:
    return wrap({"content": items, "page": page, "size": size, "totalElements": total,
                 "totalPages": (total + size - 1) // size if size else 0})


HDM = "/hdm/api/v1/values"


@app.get(f"{HDM}/last", tags=["HDM"], dependencies=[Depends(check_key)], summary="Last N values (read_last_values)")
def read_last_values(abstractDescriptorId: str, factoryEntityId: str, numberOfLastValues: int = Query(10, ge=1, le=10_000)):
    d, e = _resolve(abstractDescriptorId, factoryEntityId)
    now = plant.now_ms()
    span = max(3_600_000, numberOfLastValues * plant.PERIOD_MS * 2)
    out: list[dict] = []
    while len(out) < numberOfLastValues and span <= 8 * 86_400_000:
        out = _records(d, e, factoryEntityId, now - span, now)
        span *= 4
    out = out[-numberOfLastValues:]
    return _page(out, 0, numberOfLastValues, len(out))


@app.get(f"{HDM}/first", tags=["HDM"], dependencies=[Depends(check_key)], summary="First N values from an instant")
def read_first_values(abstractDescriptorId: str, factoryEntityId: str, fromTimestamp: int,
                      numberOfValues: int = Query(10, ge=1, le=10_000)):
    d, e = _resolve(abstractDescriptorId, factoryEntityId)
    span = max(3_600_000, numberOfValues * plant.PERIOD_MS * 2)
    out = _records(d, e, factoryEntityId, fromTimestamp, fromTimestamp + span)[:numberOfValues]
    return _page(out, 0, numberOfValues, len(out))


RANGES = {"1h": 3_600_000, "6h": 21_600_000, "1d": 86_400_000, "1w": 604_800_000}


@app.get(f"{HDM}/range", tags=["HDM"], dependencies=[Depends(check_key)], summary="Values in a relative range")
def read_range(abstractDescriptorId: str, factoryEntityId: str, range: str = "1h", page: int = 0, size: int = 1000):
    if range not in RANGES:
        raise HTTPException(400, f"allowed ranges: {list(RANGES)}")
    t_to = plant.now_ms()
    return read_interval(abstractDescriptorId, factoryEntityId, t_to - RANGES[range], t_to, page, size)


@app.get(f"{HDM}/interval", tags=["HDM"], dependencies=[Depends(check_key)], summary="Values in [from, to] (Unix ms)")
def read_interval(abstractDescriptorId: str, factoryEntityId: str, fromTimestamp: int, toTimestamp: int,
                  page: int = 0, size: int = 1000):
    if toTimestamp - fromTimestamp > MAX_INTERVAL_MS:
        raise HTTPException(400, "maximum interval per request: 31 days")
    d, e = _resolve(abstractDescriptorId, factoryEntityId)
    size = max(1, min(size, 10_000))
    rows = _records(d, e, factoryEntityId, fromTimestamp, toTimestamp)
    return _page(rows[page * size:(page + 1) * size], page, size, len(rows))


@app.get("/admin/published", tags=["Admin"], summary="States published by functional modules (e.g. AISEAM)")
def admin_published():
    with _lock:
        out = []
        for (eid, did), recs in PUBLISHED.items():
            d = DESCRIPTORS.get(did, {})
            out.append({"entity": ENTITIES.get(eid, {}).get("referenceCode", eid), "entityId": eid,
                        "stateDescriptor": d.get("name"), "stateDescriptorId": did,
                        "module": MODULES.get((d.get("functionalModuleOutput") or {}).get("functionalModuleId"), {}).get("name"),
                        "values": len(recs), "last": recs[-1] if recs else None})
        return {"modules": list(MODULES.values()), "states": out}


@app.get("/health")
def health():
    return {"status": "ok", "service": "clawdite", "periodMs": plant.PERIOD_MS, "modules": len(MODULES)}


