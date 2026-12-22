"""UNS Knowledge Graph (REST): a semantic catalog that maps the plant into a Unified Namespace.

Contract: GET {url}/schema (levels, naming rule) and GET {url}/nodes (tree, ETag/If-None-Match).
Leaves may carry Clawdite UUIDs ({"clawdite": {"entityId", "descriptorId"}}) and field
semantics ({"semantics": {"kwh": "counter"}}); with UUIDs the Clawdite source is preferred.
"""
from __future__ import annotations

import httpx

from aiseam.adapters.base import SIM_HOST, ConfigField, ContextNode, ContextProvider, ContextSnapshot, timed


class UnsKnowledgeGraph(ContextProvider):
    type_id = "uns-kg"
    label = "UNS Knowledge Graph (REST)"
    description = "Tree, levels and naming rule from a UNS knowledge-graph REST API; leaves may carry Clawdite IDs."
    standard = "UNS · ISA-95 · REST/JSON"
    config_fields = [
        ConfigField("url", "Base URL", default=f"http://{SIM_HOST}:8001/uns/v1", required=True),
        ConfigField("api_key", "API key", "password", "", "Sent as X-API-Key"),
        ConfigField("timeout_s", "Timeout (s)", "number", 10),
    ]

    def _client(self) -> httpx.Client:
        h = {"X-API-Key": self.config["api_key"]} if self.config.get("api_key") else {}
        return httpx.Client(base_url=self.config["url"].rstrip("/"), headers=h, timeout=float(self.config["timeout_s"]))

    def test(self) -> dict:
        def go():
            with self._client() as c:
                s = c.get("/schema").raise_for_status().json()
                n = c.get("/nodes").raise_for_status().json()
            return f"schema v{s.get('version')} · {len(n['nodes'])} nodes · levels: {', '.join(s.get('levels', []))}"
        return timed(go)

    def snapshot(self, previous_version: str | None = None) -> ContextSnapshot | None:
        with self._client() as c:
            r = c.get("/nodes", headers={"If-None-Match": previous_version} if previous_version else {})
            if r.status_code == 304:
                return None
            r.raise_for_status()
            data = r.json()
            schema = c.get("/schema").raise_for_status().json()
        nodes = []
        for n in data["nodes"]:
            cw = n.get("clawdite") or {}
            attrs = {f"clawdite.{k}": v for k, v in cw.items() if v}
            if cw.get("descriptorId"):
                attrs["source_hint"] = "clawdite"
            if n.get("dataSource"):          # the graph says which store keeps this signal's history
                attrs["source_hint"] = n["dataSource"]
                attrs["dataSource"] = n["dataSource"]
            if n.get("assetType"):
                attrs["assetType"] = n["assetType"]
            for k, v in (n.get("labels") or {}).items():
                attrs[f"label.{k}"] = v
            meta = {}
            if n.get("semantics"):
                meta["semantics"] = n["semantics"]
            nodes.append(ContextNode(n["path"], n.get("name") or n["path"].rsplit("/", 1)[-1], n["kind"], attrs, meta, n.get("id")))
        return ContextSnapshot(nodes=nodes, levels=schema.get("levels", []), naming_rule=schema.get("namingRule"),
                               separator=schema.get("separator", "/"),
                               version=r.headers.get("ETag") or str(data.get("version")),
                               info={"kg_version": data.get("version")})
