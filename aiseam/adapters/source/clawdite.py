"""Clawdite (Orchestrator REST + HDM REST).

Binding: with Clawdite UUIDs on the leaf (e.g. from the UNS KG) they are used directly; otherwise
the FactoryEntity is looked up by referenceCode = {asset} and the descriptor by name through a
configurable signal -> descriptor-name map. Reads use the HDM interval mode, paginated and split
in 31-day chunks; last values use read_last_values.
"""
from __future__ import annotations

import threading
from typing import Iterator

import httpx

from aiseam.adapters.base import track_http, SIM_HOST, ConfigField, ContextNode, MissingVariable, TimeSeriesSource, render, timed

DEFAULT_NAMES = '{"temperature": "Temperature", "vibration": "Vibration", "energy": "Energy", ' \
                '"status": "MachineStatus", "heart-rate": "HR", "fatigue": "FatigueLevel"}'


class Clawdite(TimeSeriesSource):
    type_id = "clawdite"
    label = "Clawdite (Orchestrator + HDM)"
    description = "Human Digital Twin platform: descriptors from the Orchestrator, history from the HDM REST API."
    standard = "Clawdite v0.4 REST"
    config_fields = [
        ConfigField("orchestrator_url", "Orchestrator URL", default=f"http://{SIM_HOST}:8002/orchestrator/api/v1", required=True),
        ConfigField("hdm_url", "HDM URL", default=f"http://{SIM_HOST}:8002/hdm/api/v1", required=True),
        ConfigField("api_key", "API key", "password", "", "Sent as X-API-Key"),
        ConfigField("lookup_by_reference_code", "Look up entities by referenceCode", "boolean", True,
                    "When the leaf has no Clawdite IDs, match FactoryEntity.referenceCode with the asset name"),
        ConfigField("asset_template", "Asset template", default="{asset}", description="Rendered and compared with referenceCode"),
        ConfigField("descriptor_names", "Signal → descriptor name (JSON)", "json", DEFAULT_NAMES),
        ConfigField("page_size", "HDM page size", "integer", 10000),
    ]

    def __init__(self, instance_id, config):
        super().__init__(instance_id, config)
        h = {"X-API-Key": self.config["api_key"]} if self.config.get("api_key") else {}
        self.orch = httpx.Client(base_url=self.config["orchestrator_url"].rstrip("/"), headers=h, timeout=20)
        self.hdm = httpx.Client(base_url=self.config["hdm_url"].rstrip("/"), headers=h, timeout=30)
        self._entities: dict[str, dict] | None = None
        self._descs: dict[str, list[dict]] = {}
        self._lock = threading.Lock()
        track_http(self.orch, self.hdm)

    def close(self):
        self.orch.close()
        self.hdm.close()

    def test(self) -> dict:
        def go():
            ents = self.orch.get("/factory-entities").raise_for_status().json()["payload"]
            return f"{len(ents)} FactoryEntity · HDM {self.config['hdm_url']}"
        return timed(go)

    def _by_ref(self) -> dict[str, dict]:
        with self._lock:
            if self._entities is None:
                ents = self.orch.get("/factory-entities").raise_for_status().json()["payload"]
                self._entities = {e["referenceCode"]: e for e in ents if e.get("referenceCode")}
            return self._entities

    def _model_descriptors(self, model_id: str) -> list[dict]:
        if model_id not in self._descs:
            self._descs[model_id] = self.orch.get("/abstract-descriptors", params={"factoryEntityModelId": model_id}
                                                  ).raise_for_status().json()["payload"]
        return self._descs[model_id]

    def bind(self, leaf: ContextNode, variables: dict) -> dict | None:
        if variables.get("clawdite.entityId") and variables.get("clawdite.descriptorId"):
            return {"entityId": variables["clawdite.entityId"], "descriptorId": variables["clawdite.descriptorId"]}
        if not self.config.get("lookup_by_reference_code"):
            return None
        try:
            ref = render(self.config["asset_template"], variables)
        except MissingVariable:
            return None
        ent = self._by_ref().get(ref)
        if not ent:
            return None
        names = self.cfg_json("descriptor_names", {}) or {}
        wanted = str(names.get(variables["signal"], variables["signal"])).lower()
        for d in self._model_descriptors(ent["factoryEntityModelId"]):
            if d["name"].lower() == wanted:
                return {"entityId": ent["id"], "descriptorId": d["id"]}
        return None

    def describe(self, address: dict) -> dict | None:
        d = self.orch.get(f"/abstract-descriptors/{address['descriptorId']}").raise_for_status().json()["payload"]
        if d.get("type") == "StateDescriptor":
            param = d["functionalModuleOutput"]["outputParamName"]
            block = d.get("block") or {}
            numeric = block.get("type") == "NumberBased" or d.get("valueType") == "NUMBER"
            return {"fields": {param: "NUMBER" if numeric else "STRING"}, "categories": block.get("categories"),
                    "kind": "state", "name": d.get("name")}
        return {"fields": d.get("fields") or {}, "unit": (d.get("unitOfMeasure") or {}).get("symbol"), "name": d.get("name")}

    def point(self, address: dict, desc: dict | None = None) -> dict:
        name = (desc or {}).get("name")
        return {"label": f"entity {address['entityId'][:8]}… · descriptor {name or address['descriptorId'][:8] + '…'}",
                "parts": [["FactoryEntity", address["entityId"]], ["AbstractDescriptor", address["descriptorId"]]]
                + ([["descriptor name", name]] if name else [])}

    ADDRESS = [("entityId", "Entity id"), ("descriptorId", "Descriptor id")]

    def rule(self) -> list[dict]:
        by_ref = bool(self.config.get("lookup_by_reference_code"))
        return [{"label": "FactoryEntity", "template": "{clawdite.entityId}",
                 "note": "id given by the context" + (f"; otherwise the entity whose referenceCode is {self.config['asset_template']}" if by_ref else "")},
                {"label": "AbstractDescriptor", "template": "{clawdite.descriptorId}",
                 "note": "id given by the context" + ("; otherwise the descriptor named after {signal}" if by_ref else "")}]

    def read(self, address: dict, fields: list[str], t_from: int, t_to: int) -> Iterator[list[dict]]:
        chunk = 31 * 86_400_000 - 1
        start = t_from
        while start <= t_to:
            end = min(t_to, start + chunk)
            page = 0
            while True:
                p = self.hdm.get("/values/interval", params={
                    "abstractDescriptorId": address["descriptorId"], "factoryEntityId": address["entityId"],
                    "fromTimestamp": start, "toTimestamp": end, "page": page, "size": int(self.config["page_size"])
                }).raise_for_status().json()["payload"]
                if p["content"]:
                    yield [{"timestamp": r["timestamp"], **{f: r.get(f) for f in fields}} for r in p["content"]]
                page += 1
                if page >= p["totalPages"]:
                    break
            start = end + 1

    def last(self, address: dict, fields: list[str], n: int = 1) -> list[dict]:
        p = self.hdm.get("/values/last", params={"abstractDescriptorId": address["descriptorId"],
                                                  "factoryEntityId": address["entityId"], "numberOfLastValues": n}
                         ).raise_for_status().json()["payload"]
        return [{"timestamp": r["timestamp"], **{f: r.get(f) for f in fields}} for r in p["content"]]
