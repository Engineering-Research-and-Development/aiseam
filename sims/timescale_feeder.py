"""TimescaleDB simulator: loads the plant telemetry into PostgreSQL/TimescaleDB and keeps it live.

Schema (long format, one row per field):
  telemetry(ts timestamptz, asset text, signal text, field text, value double precision, value_text text)
  signals(asset, signal, field, unit, kind, dtype, categories)        -- metadata for describe()
A hypertable is created when the timescaledb extension is available (docker-compose uses the
official TimescaleDB image); plain PostgreSQL works too.
"""
from __future__ import annotations

import atexit
import os
import signal
import sys
import time
from datetime import datetime, timezone

import psycopg

from sims import plant
from sims.postgres_embedded import start, stop

BACKFILL_H = float(os.getenv("SIM_PG_BACKFILL_H", "48"))

DDL = """
CREATE TABLE IF NOT EXISTS telemetry (ts timestamptz NOT NULL, asset text NOT NULL, signal text NOT NULL,
                                      field text NOT NULL, value double precision, value_text text);
CREATE INDEX IF NOT EXISTS telemetry_asset_signal_ts ON telemetry (asset, signal, ts);
CREATE TABLE IF NOT EXISTS signals (asset text, signal text, field text, unit text, kind text, dtype text,
                                    categories text, PRIMARY KEY (asset, signal, field));
"""


def iso(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).isoformat()


def rows(t_from: int, t_to: int):
    for a, s in plant.all_series():
        for r in plant.series_samples(a.name, s.key, t_from, t_to):
            for f, ftype in s.fields:
                v = r[f]
                yield (iso(r["timestamp"]), a.name, s.key, f, None if ftype == "STRING" else float(v),
                       v if ftype == "STRING" else None)


INSERT = ("INSERT INTO telemetry (ts, asset, signal, field, value, value_text) "
          "SELECT * FROM unnest(%s::timestamptz[], %s::text[], %s::text[], %s::text[], %s::float8[], %s::text[])")


def insert_rows(conn, t_from: int, t_to: int, chunk: int = 50_000) -> int:
    """Bulk insert with arrays (works on PostgreSQL, TimescaleDB and PGlite, which lacks COPY)."""
    n, buf = 0, []

    def flush():
        if buf:
            conn.execute(INSERT, [list(col) for col in zip(*buf)])
            buf.clear()
    for r in rows(t_from, t_to):
        buf.append(r)
        n += 1
        if len(buf) >= chunk:
            flush()
    flush()
    return n


def main():
    atexit.register(stop)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    dsn = start()
    print(f"timescale feeder: {dsn}", flush=True)
    with psycopg.connect(dsn, autocommit=True) as conn:
        try:
            conn.execute("CREATE EXTENSION IF NOT EXISTS timescaledb")
            timescale = True
        except psycopg.Error:
            timescale = False
        conn.execute(DDL)
        if timescale:
            conn.execute("SELECT create_hypertable('telemetry', 'ts', if_not_exists => TRUE, migrate_data => TRUE)")
        with conn.cursor() as cur:
            for a, s in plant.all_series():
                for f, ftype in s.fields:
                    cur.execute("INSERT INTO signals VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                                (a.name, s.key, f, s.unit, s.semantics, ftype, ",".join(s.categories) or None))
        last = conn.execute("SELECT extract(epoch from max(ts)) * 1000 FROM telemetry").fetchone()[0]
        now = plant.now_ms()
        start_ms = int(last) + 1 if last else now - int(BACKFILL_H * 3_600_000)
        t0 = time.time()
        n = insert_rows(conn, start_ms, now)
        print(f"timescale feeder: loaded {n:,} rows in {time.time() - t0:.1f} s (hypertable: {timescale})", flush=True)
        cursor = now
        while True:
            time.sleep(plant.PERIOD_MS / 1000)
            now = plant.now_ms()
            insert_rows(conn, cursor + 1, now)
            cursor = now


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as e:
        print(f"timescale feeder disabled: {e}", file=sys.stderr, flush=True)
        sys.exit(2)
