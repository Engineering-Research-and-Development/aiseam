"""InfluxDB through the v1 query API (/query + InfluxQL).

The same endpoint is served by InfluxDB 1.x, 2.x (v1 compatibility with a DBRP mapping) and 3.x
Core, so one adapter covers all three. Binding: measurement template (default {signal}) and a tag
filter (default asset = {asset}); the measurement and the tag value must exist. describe() uses
SHOW FIELD KEYS plus the optional unit/kind tags. Reads are split in time chunks.
"""
from __future__ import annotations

import threading
import time
from typing import Iterator

import httpx

from aiseam.adapters.base import track_http, SIM_HOST, ConfigField, ContextNode, MissingVariable, TimeSeriesSource, render, timed


def q_ident(s: str) -> str:
    return '"' + s.replace('"', '\\"') + '"'


def q_str(s: str) -> str:
    return "'" + s.replace("'", "\\'") + "'"


CATALOG_TTL_S = 120


class InfluxDB(TimeSeriesSource):
    type_id = "influxdb"
    label = "InfluxDB (1.x / 2.x / 3.x)"
    description = "Time series from InfluxDB via the v1 query API and InfluxQL (measurement per signal, asset tag)."
    standard = "InfluxDB v1 HTTP API · InfluxQL"
    config_fields = [
        ConfigField("url", "URL", default=f"http://{SIM_HOST}:8086", required=True),
        ConfigField("database", "Database / bucket (DBRP)", default="plant", required=True),
        ConfigField("token", "Token (2.x / 3.x)", "password", ""),
        ConfigField("username", "Username (1.x)", default=""),
        ConfigField("password", "Password (1.x)", "password", ""),
        ConfigField("measurement_template", "Measurement template", default="{signal}"),
        ConfigField("tag_key", "Asset tag key", default="asset"),
        ConfigField("tag_template", "Asset tag value template", default="{asset}"),
        ConfigField("unit_tag", "Unit tag (optional)", default="unit"),
        ConfigField("kind_tag", "Signal-kind tag (optional)", default="kind"),
        ConfigField("chunk_hours", "Hours per query", "number", 12),
    ]

    def __init__(self, instance_id, config):
        super().__init__(instance_id, config)
        h = {"Authorization": f"Token {self.config['token']}"} if self.config.get("token") else {}
        self.http = httpx.Client(base_url=self.config["url"].rstrip("/"), headers=h, timeout=60)
        track_http(self.http)
        self._measurements: set[str] | None = None
        self._tags: dict[str, set[str]] = {}
        self._lock = threading.Lock()

    def close(self):
        self.http.close()

    def query(self, q: str) -> list[dict]:
        params = {"db": self.config["database"], "q": q, "epoch": "ms"}
        if self.config.get("username"):
            params.update(u=self.config["username"], p=self.config.get("password", ""))
        body = self.http.get("/query", params=params).raise_for_status().json()
        res = (body.get("results") or [{}])[0]
        if res.get("error"):
            raise RuntimeError(res["error"])
        return res.get("series") or []

    def test(self) -> dict:
        def go():
            self.http.get("/ping").raise_for_status()
            ms = self.query("SHOW MEASUREMENTS")
            return f"{len(ms[0]['values']) if ms else 0} measurements in '{self.config['database']}'"
        return timed(go)

    def _index(self, m: str) -> set[str]:
        with self._lock:
            if self._measurements is not None and time.time() - self._index_at > CATALOG_TTL_S:
                self._measurements, self._tags = None, {}       # refreshed every 2 minutes
            if self._measurements is None:
                self._index_at = time.time()
                s = self.query("SHOW MEASUREMENTS")
                self._measurements = {v[0] for v in s[0]["values"]} if s else set()
            if m not in self._measurements:
                return set()
            if m not in self._tags:
                s = self.query(f'SHOW TAG VALUES FROM {q_ident(m)} WITH KEY = {q_ident(self.config["tag_key"])}')
                self._tags[m] = {v[1] for v in s[0]["values"]} if s else set()
            return self._tags[m]

    def point(self, address: dict, desc: dict | None = None) -> dict:
        k = self.config["tag_key"]
        return {"label": f"{address['measurement']} WHERE {k}='{address['tag']}'",
                "parts": [["database", self.config["database"]], ["measurement", address["measurement"]], [f"tag {k}", address["tag"]]]}

    ADDRESS = [("measurement", "Measurement"), ("tag", "Tag value")]

    def rule(self) -> list[dict]:
        return [{"label": "Measurement", "template": self.config["measurement_template"], "note": ""},
                {"label": f"Tag {self.config['tag_key']}", "template": self.config["tag_template"], "note": ""}]

    def bind(self, leaf: ContextNode, variables: dict) -> dict | None:
        try:
            m = render(self.config["measurement_template"], variables)
            tag = render(self.config["tag_template"], variables)
        except MissingVariable:
            return None
        return {"measurement": m, "tag": tag} if tag in self._index(m) else None

    def _tag_value(self, address, key) -> str | None:
        if not key:
            return None
        s = self.query(f'SHOW TAG VALUES FROM {q_ident(address["measurement"])} WITH KEY = {q_ident(key)} '
                       f'WHERE {q_ident(self.config["tag_key"])} = {q_str(address["tag"])}')
        return s[0]["values"][0][1] if s and s[0]["values"] else None

    def describe(self, address: dict) -> dict | None:
        s = self.query(f'SHOW FIELD KEYS FROM {q_ident(address["measurement"])}')
        if not s:
            return None
        fields = {k: "STRING" if t == "string" else "NUMBER" for k, t in s[0]["values"]}
        return {"fields": fields, "unit": self._tag_value(address, self.config.get("unit_tag")),
                "semantics": self._tag_value(address, self.config.get("kind_tag"))}

    def _select(self, address, fields, where_time: str, tail: str = "") -> list[dict]:
        cols = ", ".join(q_ident(f) for f in fields) or "*"
        s = self.query(f'SELECT {cols} FROM {q_ident(address["measurement"])} WHERE '
                       f'{q_ident(self.config["tag_key"])} = {q_str(address["tag"])}{where_time}{tail}')
        if not s:
            return []
        columns = s[0]["columns"]
        return [{"timestamp": int(v[0]), **{c: v[i] for i, c in enumerate(columns) if c in fields}} for v in s[0]["values"]]

    def read(self, address: dict, fields: list[str], t_from: int, t_to: int) -> Iterator[list[dict]]:
        step = int(float(self.config["chunk_hours"]) * 3_600_000)
        start = t_from
        while start <= t_to:
            end = min(t_to, start + step - 1)
            rows = self._select(address, fields, f" AND time >= {start}ms AND time <= {end}ms", " ORDER BY time ASC")
            if rows:
                yield rows
            start = end + 1

    def last(self, address: dict, fields: list[str], n: int = 1) -> list[dict]:
        return self._select(address, fields, "", f" ORDER BY time DESC LIMIT {int(n)}")[::-1]
