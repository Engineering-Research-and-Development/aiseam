"""Simulated Asset Administration Shell repository (AAS API v3 subset).

One shell per asset with three submodels:
- Nameplate      manufacturer and product designation
- PlantLocation  Enterprise / Site / Area / Line / Cell (where the asset sits in the plant)
- TimeSeries     inspired by the IDTA "Time Series Data" template: Metadata/Record lists the
                 variables (qualifiers: Signal, Unit, SignalKind, Categories) and Segments/LinkedSegment
                 points to the external time-series database (Endpoint + Query).
Endpoints: GET /shells, GET /shells/{id}, GET /submodels, GET /submodels/{id}; ids base64url-encoded.
"""
from __future__ import annotations

import base64

from fastapi import FastAPI, HTTPException

from sims import plant

app = FastAPI(title="AAS repository (simulated)", version="3.0-sim",
              description="Asset Administration Shells for the simulated plant (AAS API v3 subset).")
TS_SEMANTIC = "https://admin-shell.io/idta/TimeSeries/1/1"
LOC_SEMANTIC = "urn:aiseam:submodel:PlantLocation:1"
NP_SEMANTIC = "https://admin-shell.io/zvei/nameplate/2/0/Nameplate"


def b64(s: str) -> str:
    return base64.urlsafe_b64encode(s.encode()).decode().rstrip("=")


def unb64(s: str) -> str:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4)).decode()


def ref(sm_id: str) -> dict:
    return {"type": "ModelReference", "keys": [{"type": "Submodel", "value": sm_id}]}


def prop(id_short: str, value, value_type: str = "xs:string", qualifiers: list | None = None) -> dict:
    d = {"modelType": "Property", "idShort": id_short, "valueType": value_type,
         "value": None if value is None else str(value)}
    if qualifiers:
        d["qualifiers"] = [{"type": k, "valueType": "xs:string", "value": str(v)} for k, v in qualifiers if v is not None]
    return d


def smc(id_short: str, elements: list) -> dict:
    return {"modelType": "SubmodelElementCollection", "idShort": id_short, "value": elements}


def build():
    shells, submodels = [], []
    for a in plant.visible_assets():
        sid = f"urn:aas:demo:{a.name}"
        np_id, loc_id, ts_id = f"{sid}:sm:nameplate", f"{sid}:sm:location", f"{sid}:sm:timeseries"
        shells.append({"modelType": "AssetAdministrationShell", "id": sid, "idShort": a.name.replace("-", "_"),
                       "assetInformation": {"assetKind": "Instance", "globalAssetId": f"urn:asset:demo:{a.name}",
                                            "specificAssetIds": [{"name": "assetName", "value": a.name}]},
                       "submodels": [ref(np_id), ref(loc_id), ref(ts_id)]})
        submodels.append({"modelType": "Submodel", "id": np_id, "idShort": "Nameplate",
                          "semanticId": {"type": "ExternalReference", "keys": [{"type": "GlobalReference", "value": NP_SEMANTIC}]},
                          "submodelElements": [prop("ManufacturerName", "Demo Automation"),
                                               prop("ManufacturerProductDesignation", plant.MODELS[a.model]["name"])]})
        submodels.append({"modelType": "Submodel", "id": loc_id, "idShort": "PlantLocation",
                          "semanticId": {"type": "ExternalReference", "keys": [{"type": "GlobalReference", "value": LOC_SEMANTIC}]},
                          "submodelElements": [prop("Enterprise", plant.ENTERPRISE), prop("Site", plant.SITE),
                                               prop("Area", plant.AREA), prop("Line", a.line), prop("Cell", a.cell)]})
        record = [prop("Time", None, "xs:long")]
        for s in a.signals:
            for f, ftype in s.fields:
                record.append(prop(s.key if len(s.fields) == 1 else f, None,
                                   "xs:double" if ftype == "NUMBER" else "xs:string",
                                   [("Signal", s.key), ("Unit", s.unit), ("SignalKind", s.semantics),
                                    ("Kind", s.kind), ("Categories", ",".join(s.categories) or None)]))
        submodels.append({"modelType": "Submodel", "id": ts_id, "idShort": "TimeSeries",
                          "semanticId": {"type": "ExternalReference", "keys": [{"type": "GlobalReference", "value": TS_SEMANTIC}]},
                          "submodelElements": [
                              smc("Metadata", [prop("Name", f"Telemetry of {a.name}"), smc("Record", record)]),
                              smc("Segments", [smc("LinkedSegment", [
                                  prop("Endpoint", "influxdb://plant"),
                                  prop("Query", f'SELECT * FROM "<signal>" WHERE "asset" = \'{a.name}\''),
                              ])])]})
    return shells, submodels


def _page(items: list, limit: int, cursor: str | None) -> dict:
    start = int(cursor) if cursor else 0
    chunk = items[start:start + limit]
    meta = {"cursor": str(start + limit)} if start + limit < len(items) else {}
    return {"paging_metadata": meta, "result": chunk}


@app.get("/shells", tags=["AAS"])
def shells(limit: int = 100, cursor: str | None = None):
    return _page(build()[0], limit, cursor)


@app.get("/shells/{aas_id}", tags=["AAS"])
def shell(aas_id: str):
    sid = unb64(aas_id)
    for s in build()[0]:
        if s["id"] == sid:
            return s
    raise HTTPException(404, "shell not found")


@app.get("/submodels", tags=["AAS"])
def submodels(limit: int = 100, cursor: str | None = None, semanticId: str | None = None):
    items = build()[1]
    if semanticId:
        sem = unb64(semanticId)
        items = [s for s in items if s["semanticId"]["keys"][0]["value"] == sem]
    return _page(items, limit, cursor)


@app.get("/submodels/{sm_id}", tags=["AAS"])
def submodel(sm_id: str):
    sid = unb64(sm_id)
    for s in build()[1]:
        if s["id"] == sid:
            return s
    raise HTTPException(404, "submodel not found")


@app.get("/description")
def description():
    return {"profiles": ["https://admin-shell.io/aas/API/3/0/AssetAdministrationShellRepositoryServiceSpecification/SSP-002",
                         "https://admin-shell.io/aas/API/3/0/SubmodelRepositoryServiceSpecification/SSP-002"]}


@app.get("/health")
def health():
    return {"status": "ok", "service": "aas", "shells": len(build()[0])}
