"""Incremental ingestion: raw source data -> mergeable one-minute partials.

Each stream (one source address) keeps a watermark: the last processed timestamp and the
last value of every field. Every cycle reads only the new points through the
TimeSeriesSource interface, whatever the source is (Clawdite HDM, InfluxDB, Kafka, ...).

Numeric partials (per series and minute): n, sum, sum of squares, min, max, first, last,
area and duration for the time-weighted mean (LOCF), counter increase (reset-aware).
State partials: milliseconds spent in each state and transitions. Every column merges by
sum/min/max, so hourly or daily aggregates are roll-ups of minutes: no re-reading of raw data.
"""
from __future__ import annotations

import json
import threading
import time
from collections import defaultdict

import pandas as pd

from aiseam.catalog import Catalog, Series
from aiseam.adapters.instances import Instances
from aiseam.db import DB
from aiseam.events import events, jobs, now_ms

MIN = 60_000

NUM_UPSERT = """
INSERT INTO p_num SELECT * FROM stg_num
ON CONFLICT (series_key, bucket) DO UPDATE SET
  n = p_num.n + excluded.n, s = p_num.s + excluded.s, ss = p_num.ss + excluded.ss,
  mn = least(p_num.mn, excluded.mn), mx = greatest(p_num.mx, excluded.mx),
  first_v = CASE WHEN p_num.first_ts IS NULL OR (excluded.first_ts IS NOT NULL AND excluded.first_ts < p_num.first_ts)
                 THEN excluded.first_v ELSE p_num.first_v END,
  first_ts = CASE WHEN p_num.first_ts IS NULL OR (excluded.first_ts IS NOT NULL AND excluded.first_ts < p_num.first_ts)
                 THEN excluded.first_ts ELSE p_num.first_ts END,
  last_v = CASE WHEN p_num.last_ts IS NULL OR (excluded.last_ts IS NOT NULL AND excluded.last_ts > p_num.last_ts)
                 THEN excluded.last_v ELSE p_num.last_v END,
  last_ts = CASE WHEN p_num.last_ts IS NULL OR (excluded.last_ts IS NOT NULL AND excluded.last_ts > p_num.last_ts)
                 THEN excluded.last_ts ELSE p_num.last_ts END,
  tw_area = p_num.tw_area + excluded.tw_area, tw_dur = p_num.tw_dur + excluded.tw_dur,
  inc = p_num.inc + excluded.inc
"""

STATE_UPSERT = """
INSERT INTO p_state SELECT * FROM stg_state
ON CONFLICT (series_key, bucket, state) DO UPDATE SET
  dur = p_state.dur + excluded.dur, n = p_state.n + excluded.n
"""


def split_minutes(a: int, b: int):
    cur = a
    while cur < b:
        start = cur - cur % MIN
        nxt = min(b, start + MIN)
        yield start, nxt - cur
        cur = nxt


def compute_partials(points: list[dict], fields: list[Series], prev: dict, max_gap_ms: int):
    """prev: {field: [ts, value]} - updated in place."""
    num = {}
    st = defaultdict(lambda: [0, 0])
    for p in points:
        t = p["timestamp"]
        b = t - t % MIN
        for f in fields:
            v = p.get(f.field)
            if v is None:
                continue
            pv = prev.get(f.field)
            gap_ok = pv is not None and 0 < t - pv[0] <= max_gap_ms
            if f.dtype == "number":
                try:
                    v = float(v)
                except (TypeError, ValueError):
                    continue
                a = num.get((f.key, b))
                if a is None:
                    a = num[(f.key, b)] = [0, 0.0, 0.0, None, None, None, None, None, None, 0.0, 0, 0.0]
                a[0] += 1
                a[1] += v
                a[2] += v * v
                a[3] = v if a[3] is None or v < a[3] else a[3]
                a[4] = v if a[4] is None or v > a[4] else a[4]
                if a[5] is None:
                    a[5], a[6] = t, v
                a[7], a[8] = t, v
                if gap_ok:
                    pval = pv[1]
                    for bs, dt in split_minutes(pv[0], t):
                        aa = num.get((f.key, bs))
                        if aa is None:
                            aa = num[(f.key, bs)] = [0, 0.0, 0.0, None, None, None, None, None, None, 0.0, 0, 0.0]
                        aa[9] += pval * dt
                        aa[10] += dt
                    if f.semantics == "counter":
                        d = v - pval
                        a[11] += d if d >= 0 else v   # counter reset: count from the new zero
            else:
                v = str(v)
                if gap_ok:
                    for bs, dt in split_minutes(pv[0], t):
                        st[(f.key, bs, pv[1])][0] += dt
                    if v != pv[1]:
                        st[(f.key, b, v)][1] += 1
                else:
                    st[(f.key, b, v)]  # create the row so the state appears even without duration
            prev[f.field] = [t, v]
    num_rows = [(k[0], k[1], *a) for k, a in num.items()]
    st_rows = [(k[0], k[1], k[2], a[0], a[1]) for k, a in st.items()]
    return num_rows, st_rows


class Ingestor:
    def __init__(self, db: DB, catalog: Catalog, instances: Instances, settings: dict):
        self.db = db
        self.catalog = catalog
        self.instances = instances
        self.settings = settings
        self.last_cycle: dict = {}
        # cycle() and extend_back() must never process the same interval twice
        self.lock = threading.RLock()

    def streams(self) -> dict[str, list[Series]]:
        out: dict[str, list[Series]] = defaultdict(list)
        for s in self.catalog.snap.series:
            out[s.stream_key].append(s)
        return out

    def _write(self, num_rows, st_rows):
        with self.db.lock:
            con = self.db.con
            if num_rows:
                cols = list(zip(*num_rows))
                df = pd.DataFrame({
                    "series_key": cols[0], "bucket": cols[1], "n": cols[2], "s": cols[3], "ss": cols[4],
                    "mn": pd.array(cols[5], dtype="Float64"), "mx": pd.array(cols[6], dtype="Float64"),
                    "first_ts": pd.array(cols[7], dtype="Int64"), "first_v": pd.array(cols[8], dtype="Float64"),
                    "last_ts": pd.array(cols[9], dtype="Int64"), "last_v": pd.array(cols[10], dtype="Float64"),
                    "tw_area": cols[11], "tw_dur": cols[12], "inc": cols[13],
                })
                con.register("stg_num", df)
                con.execute(NUM_UPSERT).fetchall()
                con.unregister("stg_num")
            if st_rows:
                cols = list(zip(*st_rows))
                df = pd.DataFrame({"series_key": cols[0], "bucket": cols[1], "state": cols[2],
                                   "dur": cols[3], "n": cols[4]})
                con.register("stg_state", df)
                con.execute(STATE_UPSERT).fetchall()
                con.unregister("stg_state")

    def _state(self, skey: str) -> dict | None:
        rows = self.db.query("SELECT * FROM ingest_state WHERE stream_key = ?", [skey])
        if not rows:
            return None
        r = rows[0]
        r["last_vals"] = json.loads(r["last_vals"]) if r["last_vals"] else {}
        return r

    def _save_state(self, skey: str, last_ts: int, prev: dict, covered_from: int):
        self.db.execute("INSERT OR REPLACE INTO ingest_state VALUES (?, ?, ?, ?, ?)",
                        [skey, last_ts, json.dumps(prev), covered_from, now_ms()])

    def cycle(self, job_id: str | None = None) -> dict:
        """One ingestion round over every stream of the catalog."""
        with self.lock:
            return self._cycle(job_id)

    def _cycle(self, job_id: str | None = None) -> dict:
        t0 = time.perf_counter()
        now = now_ms()
        max_gap = int(self.settings["max_gap_s"] * 1000)
        streams = self.streams()
        by_source: dict[str, list] = defaultdict(list)
        states: dict[str, dict] = {}
        new_streams = 0
        for skey, fields in streams.items():
            st = self._state(skey)
            if st is None:
                start = now - int(self.settings["initial_backfill_h"] * 3_600_000)
                st = {"last_ts": start - 1, "last_vals": {}, "covered_from": start}
                new_streams += 1
            states[skey] = st
            by_source[fields[0].source_id].append((skey, fields[0].address, [f.field for f in fields], st["last_ts"] + 1))
        total_pts, done = 0, 0
        for source_id, reqs in by_source.items():
            try:
                src = self.instances.live(source_id)
            except KeyError:          # the source was unplugged meanwhile (e.g. a preset applied): the catalog re-binds
                continue
            name = getattr(self.catalog, "_ctx_names", {}).get(source_id, source_id)
            try:
                for skey, page in src.read_many(reqs, now):
                    page.sort(key=lambda p: p["timestamp"])
                    page = [p for p in page if p["timestamp"] > states[skey]["last_ts"]]
                    if not page:
                        continue
                    num_rows, st_rows = compute_partials(page, streams[skey], states[skey]["last_vals"], max_gap)
                    self._write(num_rows, st_rows)
                    states[skey]["last_ts"] = page[-1]["timestamp"]
                    total_pts += len(page)
            except Exception as e:  # noqa: BLE001
                events.add("error", f"Ingestion from {name}: {type(e).__name__}: {e}")
            for skey, *_ in reqs:
                st = states[skey]
                self._save_state(skey, st["last_ts"], st["last_vals"], st["covered_from"])
            done += len(reqs)
            if job_id:
                jobs.update(job_id, progress=done / max(1, len(streams)),
                            message=f"{done}/{len(streams)} streams · {total_pts:,} points")
        self.last_cycle = {"at": now, "points": total_pts, "streams": len(streams), "new_streams": new_streams,
                           "seconds": round(time.perf_counter() - t0, 2)}
        return self.last_cycle

    def extend_back(self, series: list[Series], t_from: int, job_id: str | None = None) -> int:
        """Extend partial coverage backwards (history requested by an aggregation)."""
        with self.lock:
            return self._extend_back(series, t_from, job_id)

    def _extend_back(self, series: list[Series], t_from: int, job_id: str | None = None) -> int:
        """Batched per source (read_many), so log-style sources scan each topic once."""
        streams = self.streams()
        keys = sorted({s.stream_key for s in series})
        max_gap = int(self.settings["max_gap_s"] * 1000)
        by_source: dict[str, list] = defaultdict(list)
        covered: dict[str, int] = {}
        for skey in keys:
            st = self._state(skey)
            if st is None or st["covered_from"] <= t_from or skey not in streams:
                continue
            fields = streams[skey]
            covered[skey] = st["covered_from"]
            by_source[fields[0].source_id].append((skey, fields[0].address, [f.field for f in fields], t_from))
        total, done, todo = 0, 0, len(covered)
        for source_id, reqs in by_source.items():
            try:
                src = self.instances.live(source_id)
            except KeyError:          # the source was unplugged meanwhile: the catalog will re-bind
                continue
            prev: dict[str, dict] = defaultdict(dict)
            t_to = max(covered[k] for k, *_ in reqs) - 1
            for skey, page in src.read_many(reqs, t_to):
                page = sorted((p for p in page if p["timestamp"] < covered[skey]), key=lambda p: p["timestamp"])
                if not page:
                    continue
                num_rows, st_rows = compute_partials(page, streams[skey], prev[skey], max_gap)
                self._write(num_rows, st_rows)
                total += len(page)
            for skey, *_ in reqs:
                self.db.execute("UPDATE ingest_state SET covered_from = ? WHERE stream_key = ?", [t_from, skey])
            done += len(reqs)
            if job_id:
                jobs.update(job_id, progress=done / max(1, todo) * 0.5,
                            message=f"history from {source_id}: {done}/{todo} streams · {total:,} points")
        return total

    def purge(self, keep_stream_keys: set[str]) -> int:
        """Drop partials and watermarks of streams that are no longer bound (e.g. after swapping adapters)."""
        rows = self.db.query("SELECT stream_key FROM ingest_state")
        gone = [r["stream_key"] for r in rows if r["stream_key"] not in keep_stream_keys]
        for k in gone:
            self.db.execute("DELETE FROM ingest_state WHERE stream_key = ?", [k])
            self.db.execute("DELETE FROM p_num WHERE starts_with(series_key, ?)", [k + "|"])
            self.db.execute("DELETE FROM p_state WHERE starts_with(series_key, ?)", [k + "|"])
        return len(gone)

    def coverage(self) -> dict:
        r = self.db.query("SELECT min(covered_from) AS f, max(last_ts) AS t, count(*) AS n FROM ingest_state")[0]
        return {"from": r["f"], "to": r["t"], "streams": r["n"]}
