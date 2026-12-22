"""NGSI-LD temporal API (Orion-LD + Mintaka, Scorpio, Stellio).

Binding: the leaf's own entity/attribute when the context is NGSI-LD, otherwise entity id
templates tried in order (default urn:ngsi-ld:Machine:{asset}, urn:ngsi-ld:Worker:{asset}) and an
attribute template (default {signal}); the entity must exist and expose the attribute.
Reads use timerel=between with options=temporalValues, paging by moving timeAt forward.
"""
from __future__ import annotations

import threading
import time
from datetime import datetime, timezone
from typing import Iterator

import httpx

from aiseam.adapters.base import track_http, SIM_HOST, ConfigField, ContextNode, MissingVariable, TimeSeriesSource, render, timed
from aiseam.adapters.context.ngsild import UNIT_CODES


def iso(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def parse_iso(s: str) -> int:
    return int(datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp() * 1000)


class NgsiLdTemporal(TimeSeriesSource):
    type_id = "ngsi-ld-temporal"
    label = "NGSI-LD temporal API"
    description = "History of entity attributes through the NGSI-LD temporal interface (temporalValues)."
    standard = "ETSI NGSI-LD temporal API"
    config_fields = [
        ConfigField("url", "Broker URL", default=f"http://{SIM_HOST}:8004/ngsi-ld/v1", required=True),
        ConfigField("tenant", "Tenant (NGSILD-Tenant)", default=""),
        ConfigField("entity_templates", "Entity id templates (JSON list)", "json",
                    '["{ngsild.entityId}", "urn:ngsi-ld:Machine:{asset}", "urn:ngsi-ld:Worker:{asset}"]'),
        ConfigField("attribute_template", "Attribute template", default="{signal}",
                    description="{ngsild.attr} is used first when the leaf comes from NGSI-LD"),
        ConfigField("entity_types", "Types to index (comma separated)", default="Machine,Worker"),
        ConfigField("page_size", "Values per request", "integer", 5000),
    ]

    def __init__(self, instance_id, config):
        super().__init__(instance_id, config)
        h = {"Accept": "application/json"}
        if self.config.get("tenant"):
            h["NGSILD-Tenant"] = self.config["tenant"]
        self.http = httpx.Client(base_url=self.config["url"].rstrip("/"), headers=h, timeout=30)
        track_http(self.http)
        self._index: dict[str, dict] | None = None
        self._index_at = 0.0
        self._lock = threading.Lock()

    def close(self):
        self.http.close()

    def test(self) -> dict:
        return timed(lambda: f"{len(self._entities())} entities indexed ({self.config['entity_types']})")

    def _entities(self) -> dict[str, dict]:
        with self._lock:
            if self._index is None or time.time() - self._index_at > 30:
                out = {}
                for t in [x.strip() for x in self.config["entity_types"].split(",") if x.strip()]:
                    off = 0
                    while True:
                        page = self.http.get("/entities", params={"type": t, "limit": 500, "offset": off}).raise_for_status().json()
                        out.update({e["id"]: e for e in page})
                        if len(page) < 500:
                            break
                        off += 500
                self._index, self._index_at = out, time.time()
            return self._index

    def point(self, address: dict, desc: dict | None = None) -> dict:
        return {"label": f"{address['entityId']} · attribute {address['attr']}",
                "parts": [["entity", address["entityId"]], ["attribute", address["attr"]]]}

    ADDRESS = [("entityId", "Entity id"), ("attr", "Attribute")]

    def rule(self) -> list[dict]:
        return [{"label": "Entity id", "template": " | ".join(self.cfg_json("entity_templates", []) or []),
                 "note": "first template that names an existing entity"},
                {"label": "Attribute", "template": self.config["attribute_template"],
                 "note": "or {ngsild.attr} when the context gives it"}]

    def bind(self, leaf: ContextNode, variables: dict) -> dict | None:
        ents = self._entities()
        attrs = [variables["ngsild.attr"]] if variables.get("ngsild.attr") else []
        try:
            attrs.append(render(self.config["attribute_template"], variables))
        except MissingVariable:
            pass
        for tpl in self.cfg_json("entity_templates", []):
            try:
                eid = render(tpl, variables)
            except MissingVariable:
                continue
            e = ents.get(eid)
            if not e:
                continue
            for a in attrs:
                if isinstance(e.get(a), dict):
                    return {"entityId": eid, "attr": a}
        return None

    def describe(self, address: dict) -> dict | None:
        v = self._entities().get(address["entityId"], {}).get(address["attr"])
        if not isinstance(v, dict):
            return None
        val = v.get("value")
        fields = {k: ("STRING" if isinstance(x, str) else "NUMBER") for k, x in val.items()} if isinstance(val, dict) \
            else {address["attr"]: "STRING" if isinstance(val, str) else "NUMBER"}
        sub = lambda k: (v.get(k) or {}).get("value") if isinstance(v.get(k), dict) else v.get(k)  # noqa: E731
        return {"fields": fields, "unit": sub("unitText") or UNIT_CODES.get(v.get("unitCode"), v.get("unitCode")),
                "semantics": sub("signalKind"), "categories": sub("categories")}

    def _rows(self, address, fields, values) -> list[dict]:
        out = []
        for val, t in values:
            r = {"timestamp": parse_iso(t)}
            if isinstance(val, dict):
                r.update({f: val.get(f) for f in fields})
            else:
                r[fields[0] if fields else address["attr"]] = val
            out.append(r)
        return out

    def read(self, address: dict, fields: list[str], t_from: int, t_to: int) -> Iterator[list[dict]]:
        size = int(self.config["page_size"])
        cursor = t_from
        while cursor <= t_to:
            body = self.http.get(f"/temporal/entities/{address['entityId']}", params={
                "attrs": address["attr"], "timerel": "between", "timeAt": iso(cursor), "endTimeAt": iso(t_to),
                "options": "temporalValues", "pageSize": size}).raise_for_status().json()
            values = (body.get(address["attr"]) or {}).get("values") or []
            if not values:
                return
            rows = self._rows(address, fields, values)
            yield rows
            if len(values) < size:
                return
            cursor = rows[-1]["timestamp"] + 1

    def last(self, address: dict, fields: list[str], n: int = 1) -> list[dict]:
        now = int(time.time() * 1000)
        body = self.http.get(f"/temporal/entities/{address['entityId']}", params={
            "attrs": address["attr"], "timerel": "between", "timeAt": iso(now - 7 * 86_400_000), "endTimeAt": iso(now),
            "options": "temporalValues", "lastN": n}).raise_for_status().json()
        return self._rows(address, fields, (body.get(address["attr"]) or {}).get("values") or [])
