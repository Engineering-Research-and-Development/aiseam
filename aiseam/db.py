"""DuckDB access.

DuckDB is embedded and enough for the PoC. In production the same logical schema (mergeable
one-minute partials) maps onto TimescaleDB + Toolkit (time_weight, counter_agg, state_agg with
continuous aggregates). Every access goes through a lock: one connection, serialized operations.
"""
from __future__ import annotations

import json
import os
import threading
from typing import Any

import duckdb

DB_PATH = os.getenv("AISEAM_DB", os.path.join(os.path.dirname(__file__), "..", "data", "aiseam.duckdb"))

SCHEMA = [
    """CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value JSON)""",
    """CREATE TABLE IF NOT EXISTS ingest_state (
        stream_key TEXT PRIMARY KEY, last_ts BIGINT, last_vals JSON, covered_from BIGINT, updated_at BIGINT)""",
    # One-minute numeric partials: every column merges by sum/min/max -> roll-ups without re-reading raw data
    """CREATE TABLE IF NOT EXISTS p_num (
        series_key TEXT, bucket BIGINT, n BIGINT, s DOUBLE, ss DOUBLE, mn DOUBLE, mx DOUBLE,
        first_ts BIGINT, first_v DOUBLE, last_ts BIGINT, last_v DOUBLE,
        tw_area DOUBLE, tw_dur BIGINT, inc DOUBLE, PRIMARY KEY (series_key, bucket))""",
    # One-minute state partials: time (ms) spent in each state + number of transitions
    """CREATE TABLE IF NOT EXISTS p_state (
        series_key TEXT, bucket BIGINT, state TEXT, dur BIGINT, n BIGINT,
        PRIMARY KEY (series_key, bucket, state))""",
    """CREATE TABLE IF NOT EXISTS aggregations (
        name TEXT PRIMARY KEY, version INTEGER, definition JSON, owner TEXT, status TEXT,
        created_at BIGINT, updated_at BIGINT, expires_at BIGINT, last_run BIGINT, last_error TEXT)""",
    """CREATE TABLE IF NOT EXISTS aggregation_versions (
        name TEXT, version INTEGER, definition JSON, created_at BIGINT, PRIMARY KEY (name, version))""",
    """CREATE TABLE IF NOT EXISTS agg_results (
        name TEXT, version INTEGER, window_start BIGINT, window_end BIGINT, label TEXT, grp TEXT,
        value DOUBLE, samples BIGINT, computed_at BIGINT,
        PRIMARY KEY (name, version, window_start, grp))""",
]


class DB:
    def __init__(self, path: str = DB_PATH):
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self.path = path
        self.con = duckdb.connect(path)
        self.lock = threading.RLock()
        with self.lock:
            for stmt in SCHEMA:
                self.con.execute(stmt).fetchall()

    def execute(self, sql: str, params: list | tuple | None = None) -> None:
        # results must always be consumed before releasing the lock (DuckDB constraint)
        with self.lock:
            self.con.execute(sql, params or []).fetchall()

    def query(self, sql: str, params: list | tuple | None = None) -> list[dict[str, Any]]:
        with self.lock:
            cur = self.con.execute(sql, params or [])
            cols = [c[0] for c in cur.description]
            return [dict(zip(cols, row)) for row in cur.fetchall()]

    def scalar(self, sql: str, params: list | tuple | None = None):
        with self.lock:
            rows = self.con.execute(sql, params or []).fetchall()  # fetchall: no pending results
            return rows[0][0] if rows else None

    # --- settings
    def get_setting(self, key: str, default=None):
        v = self.scalar("SELECT value FROM settings WHERE key = ?", [key])
        return json.loads(v) if v is not None else default

    def set_setting(self, key: str, value) -> None:
        self.execute("INSERT OR REPLACE INTO settings VALUES (?, ?)", [key, json.dumps(value)])
