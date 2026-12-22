"""NGSI-LD context broker (Orion-LD, Scorpio, Stellio) as context.

Entities of the configured types become nodes; the path follows the parent relationship
(default partOf) up to the root, using a name property (default `name`) as path segment.
Telemetry properties of asset entities (those with observedAt) become signal leaves; unitText /
unitCode, signalKind, signalType and categories sub-properties feed the metadata.
"""
from __future__ import annotations

import hashlib
import json

import httpx

from aiseam.adapters.base import SIM_HOST, ConfigField, ContextNode, ContextProvider, ContextSnapshot, slug, timed

UNIT_CODES = {"CEL": "°C", "KWH": "kWh", "MSK": "m/s²", "4N": "bpm"}


class NgsiLdBroker(ContextProvider):
    type_id = "ngsi-ld"
    label = "NGSI-LD context broker"
    description = "Entities and relationships from an NGSI-LD broker (FIWARE): hierarchy via partOf, telemetry properties as signals."
    standard = "ETSI NGSI-LD · FIWARE"
    config_fields = [
        ConfigField("url", "Broker URL", default=f"http://{SIM_HOST}:8004/ngsi-ld/v1", required=True),
        ConfigField("tenant", "Tenant (NGSILD-Tenant)", default=""),
        ConfigField("context_link", "@context Link (optional)", default=""),
        ConfigField("type_levels", "Entity type → level (JSON)", "json",
                    '{"Enterprise": "enterprise", "Site": "site", "Area": "area", "Line": "line", "Cell": "cell", '
                    '"Machine": "asset", "Worker": "asset"}'),
        ConfigField("parent_relationship", "Parent relationship", default="partOf"),
        ConfigField("name_property", "Name property", default="name"),
        ConfigField("levels", "Levels (JSON)", "json", '["enterprise", "site", "area", "line", "cell", "asset"]'),
    ]

    def _client(self):
        h = {"Accept": "application/json"}
        if self.config.get("tenant"):
            h["NGSILD-Tenant"] = self.config["tenant"]
        if self.config.get("context_link"):
            h["Link"] = f'<{self.config["context_link"]}>; rel="http://www.w3.org/ns/json-ld#context"; type="application/ld+json"'
        return httpx.Client(base_url=self.config["url"].rstrip("/"), headers=h, timeout=20)

    def _entities(self) -> list[dict]:
        types = list(self.cfg_json("type_levels", {}))
        out = []
        with self._client() as c:
            for t in types:
                off = 0
                while True:
                    page = c.get("/entities", params={"type": t, "limit": 500, "offset": off}).raise_for_status().json()
                    out.extend(page)
                    if len(page) < 500:
                        break
                    off += 500
        return out

    def test(self) -> dict:
        return timed(lambda: f"{len(self._entities())} entities of the configured types")

    def snapshot(self, previous_version: str | None = None) -> ContextSnapshot | None:
        ents = self._entities()
        structure = [{**{k: v for k, v in e.items() if not (isinstance(v, dict) and "observedAt" in v)},
                      "_signals": sorted(k for k, v in e.items() if isinstance(v, dict) and "observedAt" in v)} for e in ents]
        version = hashlib.sha1(json.dumps(structure, sort_keys=True, default=str).encode()).hexdigest()[:12]
        if previous_version == version:
            return None
        type_levels = self.cfg_json("type_levels", {})
        rel, name_p = self.config["parent_relationship"], self.config["name_property"]
        by_id = {e["id"]: e for e in ents}

        def name(e):
            v = e.get(name_p)
            return slug(v.get("value") if isinstance(v, dict) else v or e["id"].rsplit(":", 1)[-1])

        def path(e, seen=()):
            parent = (e.get(rel) or {}).get("object")
            if parent and parent in by_id and parent not in seen:
                return path(by_id[parent], seen + (e["id"],)) + [name(e)]
            return [name(e)]

        nodes: list[ContextNode] = []
        for e in ents:
            p = "/".join(path(e))
            level = type_levels.get(e["type"], "folder")
            nodes.append(ContextNode(p, name(e), level, {"ngsild.entityId": e["id"], "ngsild.type": e["type"]}))
            if level != "asset":
                continue
            for attr, v in e.items():
                if not isinstance(v, dict) or v.get("type") != "Property" or "observedAt" not in v:
                    continue
                val = v.get("value")
                fields = {k: ("STRING" if isinstance(x, str) else "NUMBER") for k, x in val.items()} if isinstance(val, dict) \
                    else {attr: "STRING" if isinstance(val, str) else "NUMBER"}
                sub = lambda k: (v.get(k) or {}).get("value") if isinstance(v.get(k), dict) else v.get(k)  # noqa: E731
                unit = sub("unitText") or UNIT_CODES.get(v.get("unitCode"), v.get("unitCode"))
                meta = {"fields": fields, "unit": unit, "semantics": sub("signalKind"), "categories": sub("categories")}
                kind = sub("signalType") or ("state" if all(t == "STRING" for t in fields.values()) else "measurement")
                nodes.append(ContextNode(f"{p}/{slug(attr)}", slug(attr), kind,
                                         {"asset": name(e), "signal": attr, "ngsild.entityId": e["id"], "ngsild.attr": attr,
                                          "source_hint": "ngsi-ld-temporal"},
                                         {k: x for k, x in meta.items() if x}))
        return ContextSnapshot(nodes=nodes, levels=self.cfg_json("levels", []), version=version,
                               info={"entities": len(ents)})
