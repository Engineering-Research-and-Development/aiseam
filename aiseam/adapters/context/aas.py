"""Asset Administration Shell repository (AAS API v3) as context.

One shell = one asset. The position in the plant comes from a location submodel (default
"PlantLocation" with one property per level); the signals come from the time-series submodel
(IDTA "Time Series Data" style): Metadata/Record lists the variables, qualifiers give Signal
(grouping of multi-field signals), Unit, SignalKind, Kind and Categories. LinkedSegment
Endpoint/Query are exposed as leaf attributes (aas.endpoint, aas.query).
"""
from __future__ import annotations

import hashlib
import json

import httpx

from aiseam.adapters.base import SIM_HOST, ConfigField, ContextNode, ContextProvider, ContextSnapshot, slug, timed

TS_SEMANTIC = "https://admin-shell.io/idta/TimeSeries/1/1"


def _elements(coll: dict | None) -> list[dict]:
    if not coll:
        return []
    return coll.get("value") or coll.get("submodelElements") or []


def _by_short(elems: list[dict], id_short: str) -> dict | None:
    return next((e for e in elems if e.get("idShort") == id_short), None)


def _qual(e: dict, name: str):
    return next((q.get("value") for q in e.get("qualifiers") or [] if q.get("type") == name), None)


class AasRepository(ContextProvider):
    type_id = "aas"
    label = "Asset Administration Shell repository"
    description = "Assets and their signals from AAS v3 shells: plant location submodel + time-series submodel."
    standard = "AAS (IEC 63278) · IDTA Time Series"
    config_fields = [
        ConfigField("url", "Repository URL", default=f"http://{SIM_HOST}:8003", required=True,
                    description="Serves /shells and /submodels"),
        ConfigField("api_key", "Bearer token", "password", ""),
        ConfigField("location_submodel", "Location submodel idShort", default="PlantLocation"),
        ConfigField("level_properties", "Location properties, top to bottom (JSON)", "json",
                    '["Enterprise", "Site", "Area", "Line", "Cell"]'),
        ConfigField("levels", "Levels (JSON)", "json", '["enterprise", "site", "area", "line", "cell", "asset"]'),
        ConfigField("timeseries_semantic_id", "Time-series submodel semanticId", default=TS_SEMANTIC),
        ConfigField("asset_name_key", "specificAssetId holding the asset name", default="assetName",
                    description="Falls back to the shell idShort"),
    ]

    def _client(self):
        h = {"Authorization": f"Bearer {self.config['api_key']}"} if self.config.get("api_key") else {}
        return httpx.Client(base_url=self.config["url"].rstrip("/"), headers=h, timeout=20)

    @staticmethod
    def _all(c, path: str) -> list[dict]:
        out, cursor = [], None
        while True:
            r = c.get(path, params={"limit": 200, **({"cursor": cursor} if cursor else {})}).raise_for_status().json()
            out.extend(r.get("result", r if isinstance(r, list) else []))
            cursor = (r.get("paging_metadata") or {}).get("cursor") if isinstance(r, dict) else None
            if not cursor:
                return out

    def test(self) -> dict:
        def go():
            with self._client() as c:
                return f"{len(self._all(c, '/shells'))} shells · {len(self._all(c, '/submodels'))} submodels"
        return timed(go)

    def snapshot(self, previous_version: str | None = None) -> ContextSnapshot | None:
        with self._client() as c:
            shells, subs = self._all(c, "/shells"), self._all(c, "/submodels")
        version = hashlib.sha1(json.dumps([shells, subs], sort_keys=True).encode()).hexdigest()[:12]
        if previous_version == version:
            return None
        by_id = {s["id"]: s for s in subs}
        props = self.cfg_json("level_properties", [])
        levels = self.cfg_json("levels", [])
        ts_sem = self.config["timeseries_semantic_id"]
        nodes: list[ContextNode] = []
        for sh in shells:
            refs = [k["value"] for r in sh.get("submodels") or [] for k in r.get("keys", [])]
            sms = [by_id[r] for r in refs if r in by_id]
            loc = next((s for s in sms if s.get("idShort") == self.config["location_submodel"]), None)
            ts = next((s for s in sms if any(k.get("value") == ts_sem for k in (s.get("semanticId") or {}).get("keys", []))), None)
            if not loc:
                continue
            seg = []
            for p in props:
                e = _by_short(loc.get("submodelElements", []), p)
                if e and e.get("value"):
                    seg.append(slug(e["value"]))
            ids = (sh.get("assetInformation") or {}).get("specificAssetIds") or []
            asset = next((i["value"] for i in ids if i.get("name") == self.config["asset_name_key"]), None) or sh.get("idShort")
            asset = slug(asset)
            path = "/".join(seg + [asset])
            nodes.append(ContextNode(path, asset, levels[len(seg)] if len(seg) < len(levels) else "asset",
                                     {"aas.shellId": sh["id"], "aas.globalAssetId": (sh.get("assetInformation") or {}).get("globalAssetId")}))
            if not ts:
                continue
            meta_c = _by_short(ts.get("submodelElements", []), "Metadata")
            record = _by_short(_elements(meta_c), "Record")
            seg_c = _by_short(ts.get("submodelElements", []), "Segments")
            linked = _by_short(_elements(seg_c), "LinkedSegment")
            link = {f"aas.{e['idShort'].lower()}": e.get("value") for e in _elements(linked)}
            signals: dict[str, dict] = {}
            for var in _elements(record):
                if var.get("idShort") == "Time":
                    continue
                sig = _qual(var, "Signal") or var["idShort"]
                s = signals.setdefault(sig, {"fields": {}, "unit": _qual(var, "Unit"), "semantics": _qual(var, "SignalKind"),
                                             "kind": _qual(var, "Kind") or "measurement",
                                             "categories": (_qual(var, "Categories") or "").split(",") if _qual(var, "Categories") else None})
                s["fields"][var["idShort"]] = "STRING" if var.get("valueType") == "xs:string" else "NUMBER"
            for sig, s in signals.items():
                meta = {k: v for k, v in s.items() if k != "kind" and v}
                nodes.append(ContextNode(f"{path}/{slug(sig)}", slug(sig), s["kind"],
                                         {"asset": asset, "signal": sig, "aas.shellId": sh["id"], **link}, meta))
        return ContextSnapshot(nodes=nodes, levels=levels, version=version, info={"shells": len(shells)})
