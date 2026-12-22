"""TimescaleDB / PostgreSQL (long-format telemetry table).

Default layout: telemetry(ts, asset, signal, field, value, value_text) plus an optional metadata
table signals(asset, signal, field, unit, kind, dtype, categories). Column and table names are
configurable. Hypertables are transparent: plain SQL with a time range, chunked.
"""
from __future__ import annotations

import threading
import time
from datetime import datetime, timezone
from typing import Iterator

from aiseam.adapters.base import PG_HOST, ConfigField, ContextNode, MissingVariable, TimeSeriesSource, render, timed


def _ident(s: str) -> str:
    if not s.replace("_", "").isalnum():
        raise ValueError(f"invalid SQL identifier: {s}")
    return s


CATALOG_TTL_S = 120


class TimescaleDB(TimeSeriesSource):
    type_id = "timescaledb"
    label = "TimescaleDB / PostgreSQL"
    description = "Telemetry in a (hyper)table in long format: one row per timestamp, asset, signal and field."
    standard = "PostgreSQL wire protocol · SQL"
    ok_code = "OK"
    config_fields = [
        ConfigField("dsn", "Connection string", "password", f"postgresql://postgres:postgres@{PG_HOST}:5432/postgres", required=True),
        ConfigField("table", "Telemetry table", default="telemetry"),
        ConfigField("time_column", "Time column", default="ts"),
        ConfigField("asset_column", "Asset column", default="asset"),
        ConfigField("signal_column", "Signal column", default="signal"),
        ConfigField("field_column", "Field column", default="field"),
        ConfigField("value_column", "Numeric value column", default="value"),
        ConfigField("text_column", "Text value column", default="value_text"),
        ConfigField("meta_table", "Metadata table (optional)", default="signals"),
        ConfigField("asset_template", "Asset template", default="{asset}"),
        ConfigField("signal_template", "Signal template", default="{signal}"),
        ConfigField("chunk_hours", "Hours per query", "number", 24),
    ]

    def __init__(self, instance_id, config):
        super().__init__(instance_id, config)
        self._conn = None
        self._lock = threading.RLock()
        self._known: dict[tuple[str, str], dict] | None = None
        self._known_at = 0.0

    def _c(self):
        import psycopg
        with self._lock:
            if self._conn is None or self._conn.closed:
                self._conn = psycopg.connect(self.config["dsn"], autocommit=True, connect_timeout=10)
                # no server-side prepared statements: safe behind poolers (PgBouncer) and shared sessions (PGlite)
                self._conn.prepare_threshold = None
            return self._conn

    def _q(self, sql: str, params=None) -> list[tuple]:
        import psycopg
        with self._lock:
            try:
                return self._c().execute(sql, params).fetchall()
            except psycopg.OperationalError:
                self._conn = None
                return self._c().execute(sql, params).fetchall()

    def close(self):
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None

    def test(self) -> dict:
        def go():
            v = self._q("SELECT version()")[0][0].split(",")[0]
            n = self._q(f"SELECT count(*) FROM {_ident(self.config['table'])}")[0][0]
            ts = self._q("SELECT extversion FROM pg_extension WHERE extname = 'timescaledb'")
            return f"{v} · {n:,} rows · TimescaleDB {'v' + ts[0][0] if ts else 'not installed (plain PostgreSQL)'}"
        return timed(go)

    def _catalog(self) -> dict[tuple[str, str], dict]:
        with self._lock:
            # refreshed every 2 minutes: signals that appear later (a source still loading, a new asset) get bound
            if self._known is None or time.time() - self._known_at > CATALOG_TTL_S:
                c = self.config
                meta = c.get("meta_table")
                known: dict[tuple[str, str], dict] = {}
                if meta:
                    for asset, signal, field, unit, kind, dtype, cats in self._q(
                            f"SELECT asset, signal, field, unit, kind, dtype, categories FROM {_ident(meta)}"):
                        d = known.setdefault((asset, signal), {"fields": {}, "unit": unit, "semantics": kind,
                                                               "categories": cats.split(",") if cats else None})
                        d["fields"][field] = "STRING" if (dtype or "").upper() == "STRING" else "NUMBER"
                else:
                    for asset, signal, field, has_text in self._q(
                            f"SELECT {_ident(c['asset_column'])}, {_ident(c['signal_column'])}, {_ident(c['field_column'])}, "
                            f"bool_or({_ident(c['text_column'])} IS NOT NULL) FROM {_ident(c['table'])} "
                            f"WHERE {_ident(c['time_column'])} > now() - interval '1 day' GROUP BY 1, 2, 3"):
                        known.setdefault((asset, signal), {"fields": {}})["fields"][field] = "STRING" if has_text else "NUMBER"
                self._known = known
                self._known_at = time.time()
            return self._known

    def point(self, address: dict, desc: dict | None = None) -> dict:
        c = self.config
        return {"label": f"{c['table']} WHERE {c['asset_column']}='{address['asset']}' AND {c['signal_column']}='{address['signal']}'",
                "parts": [["table", c["table"]], [c["asset_column"], address["asset"]], [c["signal_column"], address["signal"]]]}

    ADDRESS = [("asset", "Asset"), ("signal", "Signal")]

    def rule(self) -> list[dict]:
        return [{"label": f"Column {self.config['asset_column']}", "template": self.config["asset_template"], "note": ""},
                {"label": f"Column {self.config['signal_column']}", "template": self.config["signal_template"], "note": ""}]

    def bind(self, leaf: ContextNode, variables: dict) -> dict | None:
        try:
            a, s = render(self.config["asset_template"], variables), render(self.config["signal_template"], variables)
        except MissingVariable:
            return None
        return {"asset": a, "signal": s} if (a, s) in self._catalog() else None

    def describe(self, address: dict) -> dict | None:
        return self._catalog().get((address["asset"], address["signal"]))

    def _rows(self, address, fields, where: str, params: list, tail: str) -> list[dict]:
        c = self.config
        sql = (f"SELECT (extract(epoch from {_ident(c['time_column'])}) * 1000)::bigint, {_ident(c['field_column'])}, "
               f"{_ident(c['value_column'])}, {_ident(c['text_column'])} FROM {_ident(c['table'])} "
               f"WHERE {_ident(c['asset_column'])} = %s AND {_ident(c['signal_column'])} = %s "
               f"AND {_ident(c['field_column'])} = ANY(%s){where} {tail}")
        out: dict[int, dict] = {}
        for t, f, v, vt in self._q(sql, [address["asset"], address["signal"], list(fields)] + params):
            out.setdefault(int(t), {"timestamp": int(t)})[f] = vt if vt is not None else v
        return [out[t] for t in sorted(out)]

    def read(self, address: dict, fields: list[str], t_from: int, t_to: int) -> Iterator[list[dict]]:
        step = int(float(self.config["chunk_hours"]) * 3_600_000)
        tc = _ident(self.config["time_column"])
        start = t_from
        while start <= t_to:
            end = min(t_to, start + step - 1)
            rows = self._rows(address, fields, f" AND {tc} >= %s AND {tc} <= %s",
                              [datetime.fromtimestamp(start / 1000, tz=timezone.utc),
                               datetime.fromtimestamp(end / 1000, tz=timezone.utc)], f"ORDER BY {tc}")
            if rows:
                yield rows
            start = end + 1

    def last(self, address: dict, fields: list[str], n: int = 1) -> list[dict]:
        tc = _ident(self.config["time_column"])
        return self._rows(address, fields, "", [], f"ORDER BY {tc} DESC LIMIT {int(n) * max(1, len(fields))}")[-n:]
