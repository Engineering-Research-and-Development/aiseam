"""Binding health: does each leaf of the context actually answer in its time-series source?

For every leaf the context declares, AISEAM knows which source it is bound to and at which native
address. The probe asks that source for the last value of the leaf and records how it answered,
in the source's own terms (HTTP status line, OPC UA status, SQL error, timeout). Leaves no source
could bind are reported too, with the reason. Together they show whether the context
and the data sources are aligned.

States: ok | stale (answers, last value older than stale_after_s) | empty (answers, no values)
| error (the call failed) | unbound (no source serves the leaf).
"""
from __future__ import annotations

import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor, wait

from aiseam.events import events

STATES = ("ok", "stale", "empty", "error", "unbound")
WORKERS = 6
DEFAULTS = {"interval_s": 60, "stale_after_s": 43_200, "timeout_s": 8}


def now_ms() -> int:
    return int(time.time() * 1000)


class BindingHealth:
    def __init__(self, rt):
        self.rt = rt
        self.settings = {**DEFAULTS, **(rt.db.get_setting("health") or {})}
        self.rows: dict[str, dict] = {}                     # leaf path -> latest result
        self.history: dict[str, deque] = {}                 # leaf path -> recent results
        self.last_run: dict | None = None
        self.running = False
        self._lock = threading.Lock()
        self._run_lock = threading.Lock()
        self._probed_version = None
        self._pool = ThreadPoolExecutor(max_workers=WORKERS, thread_name_prefix="aiseam-probe")

    # ------------------------------------------------------------------ settings
    def update_settings(self, s: dict) -> dict:
        for k in DEFAULTS:
            if k in s and s[k] is not None:
                self.settings[k] = max(1, int(s[k]))
        self.rt.db.set_setting("health", self.settings)
        return self.settings

    # ------------------------------------------------------------------ probing
    def _leaves(self) -> tuple[list[dict], list[dict]]:
        snap = self.rt.catalog.snap
        names = {i["id"]: (i["name"], i["type"]) for i in self.rt.instances.items}
        bound: dict[str, dict] = {}
        for s in snap.series:
            b = bound.setdefault(s.node_path, {
                "path": s.node_path, "kind": s.kind, "context": names.get(s.context_id, (s.context_id,))[0],
                "source_id": s.source_id, "source": names.get(s.source_id, (s.source_id,))[0],
                "source_type": s.source_type, "address": s.address, "fields": [], "unit": s.unit})
            b["fields"].append(s.field)
        unbound = [{"path": u["path"], "kind": "leaf", "context": names.get(u["context"], (u["context"],))[0],
                    "source_id": u.get("source"), "source": names.get(u.get("source"), (u.get("source") or "—",))[0],
                    "source_type": names.get(u.get("source"), ("", None))[1], "address": u.get("address"),
                    "fields": [], "unit": None, "state": "unbound", "code": u.get("code") or "no match",
                    "detail": u["reason"]} for u in snap.unbound]
        return list(bound.values()), unbound

    def run(self, paths: list[str] | None = None) -> dict:
        """Probe every bound leaf (or only `paths`). Sources are probed in parallel."""
        with self._run_lock:
            self.running = True
            t0 = time.time()
            try:
                snap_version = self.rt.catalog.snap.version
                bound, unbound = self._leaves()
                if paths:
                    want = set(paths)
                    bound = [b for b in bound if b["path"] in want]
                    unbound = [u for u in unbound if u["path"] in want]
                sources = {i.id: i for i in self.rt.instances.enabled("source")}
                futures = {}
                for b in bound:
                    src = sources.get(b["source_id"])
                    if src is None:
                        continue
                    futures[self._pool.submit(src.probe, b["address"], b["fields"])] = b
                # leaves queue on the worker pool: a leaf's budget starts when it reaches a worker, so the
                # round may last up to timeout_s per batch of WORKERS leaves (capped at 60 s)
                rounds = -(-len(futures) // WORKERS) if futures else 1
                done, pending = wait(futures, timeout=min(60, self.settings["timeout_s"] * rounds) + 2)
                at = now_ms()
                results = []
                for f, b in futures.items():
                    if f in done:
                        try:
                            r = f.result()
                        except Exception as e:  # noqa: BLE001
                            r = {"state": "error", "code": type(e).__name__, "detail": str(e)[:300]}
                    else:
                        r = {"state": "error", "code": "timeout",
                             "detail": f"no answer within {self.settings['timeout_s']} s", "ms": self.settings["timeout_s"] * 1000}
                    if r["state"] == "ok" and r.get("last_ts") and at - r["last_ts"] > self.settings["stale_after_s"] * 1000:
                        r["state"] = "stale"
                        r["detail"] = f"last value {round((at - r['last_ts']) / 60000)} min ago"
                    results.append({**b, **r, "at": at})
                results += [{**u, "at": at, "ms": None} for u in unbound]
                self._store(results, full=paths is None)
                self._probed_version = snap_version
                self.last_run = {"at": at, "seconds": round(time.time() - t0, 2), "probed": len(futures),
                                 "unbound": len(unbound), "catalog_version": snap_version, "partial": bool(paths)}
                return self.report()
            finally:
                self.running = False

    def _store(self, results: list[dict], full: bool):
        changes: dict[tuple, list[str]] = {}
        with self._lock:
            if full:
                keep = {r["path"] for r in results}
                for p in list(self.rows):
                    if p not in keep:
                        self.rows.pop(p, None)
                        self.history.pop(p, None)
            for r in results:
                old = self.rows.get(r["path"])
                if old and (old["state"], old.get("code")) != (r["state"], r.get("code")):
                    changes.setdefault((r["source"], old["state"], r["state"], r.get("code")), []).append(r["path"])
                self.rows[r["path"]] = r
                h = self.history.setdefault(r["path"], deque(maxlen=30))
                h.append({k: r.get(k) for k in ("at", "state", "code", "ms", "last_ts", "detail")})
        for (src, a, b, code), ps in changes.items():
            first = ", ".join(p.split("/", 3)[-1] for p in ps[:3]) + (f" and {len(ps) - 3} more" if len(ps) > 3 else "")
            kind = "error" if b in ("error", "unbound") else "warning" if b in ("stale", "empty") else "health"
            events.add(kind if kind != "health" else "binding",
                       f"Binding {a} → {b} ({code}) on {src}: {first}", paths=ps[:20])

    # ------------------------------------------------------------------ reading
    def report(self, state: str | None = None, source: str | None = None, q: str | None = None) -> dict:
        with self._lock:
            rows = sorted(self.rows.values(), key=lambda r: (STATES.index(r["state"]) * -1, r["path"]))
        summary = {s: 0 for s in STATES}
        per_source: dict[str, dict] = {}
        codes: dict[str, int] = {}
        for r in rows:
            summary[r["state"]] += 1
            codes[r.get("code") or "—"] = codes.get(r.get("code") or "—", 0) + 1
            ps = per_source.setdefault(r.get("source") or "—", {"source": r.get("source") or "—", "type": r.get("source_type"),
                                                                 "leaves": 0, **{s: 0 for s in STATES}, "_ms": []})
            ps["leaves"] += 1
            ps[r["state"]] += 1
            if r.get("ms") is not None and r["state"] != "unbound":
                ps["_ms"].append(r["ms"])
        for ps in per_source.values():
            ms = sorted(ps.pop("_ms"))
            ps["p50_ms"] = ms[len(ms) // 2] if ms else None
            ps["max_ms"] = ms[-1] if ms else None
        if state:
            wanted = set(state.split(","))
            rows = [r for r in rows if r["state"] in wanted]
        if source:
            rows = [r for r in rows if r.get("source") == source]
        if q:
            ql = q.lower()
            rows = [r for r in rows if ql in r["path"].lower() or ql in str(r.get("code", "")).lower()]
        total = sum(summary.values())
        return {"summary": {"leaves": total, **summary, "aligned": summary["ok"] + summary["stale"],
                            "aligned_pct": round(100 * (summary["ok"] + summary["stale"]) / total, 1) if total else None},
                "codes": codes, "sources": sorted(per_source.values(), key=lambda x: x["source"]),
                "last_run": self.last_run, "running": self.running, "settings": self.settings,
                "rows": [{k: v for k, v in r.items() if k != "source_id"} for r in rows]}

    def leaf(self, path: str) -> dict:
        with self._lock:
            if path not in self.rows:
                raise KeyError(f"no binding result for '{path}'")
            return {"row": self.rows[path], "history": list(self.history.get(path, []))[::-1]}

    # ------------------------------------------------------------------ loop
    def due(self) -> bool:
        if not self.rt.ready or self.running:
            return False
        if self._probed_version != self.rt.catalog.snap.version:
            return True
        return self.last_run is None or now_ms() - self.last_run["at"] >= self.settings["interval_s"] * 1000

    def loop(self, stop: threading.Event):
        while not stop.is_set():
            try:
                if self.due():
                    self.run()
            except Exception as e:  # noqa: BLE001
                events.add("error", f"Binding health: {type(e).__name__}: {e}")
            stop.wait(2)
