"""Application state and background loop.

Every `interval_s` seconds:
1. refresh the catalog from the enabled context providers and bind leaves to the enabled sources
   (cheap when nothing changed: each provider reports a version);
2. read new points from the sources and update the one-minute partials;
3. run the aggregation scheduler; results are served by REST and MCP;
4. evaluate the alarm rules on the latest values and aggregation results (REST, MCP, MQTT).
When the catalog, the adapters or the aggregations change, REST routes and MCP tools are rebuilt.
"""
from __future__ import annotations

import os
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor

from aiseam.health import BindingHealth
from aiseam.adapters import registry as adapter_registry
from aiseam.adapters.instances import PRESETS, Instances
from aiseam.aggregations import AggregationDef, Aggregations
from aiseam.alarms import AlarmRule, Alarms
from aiseam.catalog import Catalog
from aiseam.db import DB
from aiseam.events import events, jobs, now_ms
from aiseam.functions import registry
from aiseam.ingest import Ingestor
from aiseam.mqtt_alarms import MqttAlarms

DEFAULT_INGEST = {"interval_s": 10, "initial_backfill_h": 24, "max_gap_s": 120}

SEED_AGGREGATIONS = [
    {"name": "line_temperature_15m", "title": "Average temperature per line (15 min)",
     "description": "Time-weighted average of robot and press temperatures, per line.",
     "select": "demo/plant/assembly/+/+/+/temperature", "function": "twa",
     "window": {"type": "fixed", "size": "15m"}, "group_by": "line", "backfill": "12h", "refresh_s": 30},
    {"name": "line_energy_per_shift", "title": "Energy used per shift and line",
     "description": "Increase of the kWh counters (reset-aware) per shift.",
     "select": "demo/plant/assembly/+/+/+/energy", "function": "delta",
     "window": {"type": "shift"}, "group_by": "line", "backfill": "1d", "refresh_s": 60},
    {"name": "line_running_per_shift", "title": "Machine time in RUNNING per shift and line",
     "select": "demo/plant/assembly/+/+/+/status", "function": "duration_in", "params": {"state": "RUNNING"},
     "window": {"type": "shift"}, "group_by": "line", "backfill": "1d", "refresh_s": 60},
    {"name": "kwh_per_running_hour", "type": "derived", "title": "kWh per machine-hour in production",
     "description": "Derived: energy of the shift divided by the machine-hours in RUNNING.",
     "expression": "energy / (running / 3600)",
     "inputs": {"energy": "line_energy_per_shift", "running": "line_running_per_shift"}, "backfill": "1d",
     "unit": "kWh/h"},
    {"name": "asset_availability_daily", "title": "Daily availability per machine",
     "select": "demo/plant/assembly/+/+/+/status", "function": "ratio_in", "params": {"state": "RUNNING"},
     "window": {"type": "calendar", "unit": "day"}, "group_by": "asset", "backfill": "1d", "refresh_s": 120},
    {"name": "operator_heart_rate_shift", "title": "Average heart rate per operator and shift",
     "select": "demo/plant/assembly/+/+/+/heart-rate", "function": "avg",
     "window": {"type": "shift"}, "group_by": "asset", "backfill": "1d", "refresh_s": 60},
    {"name": "vibration_peak_rolling", "title": "Peak X vibration, 15-minute rolling window",
     "select": "demo/plant/assembly/+/+/+/vibration", "field": "acc-x", "function": "max",
     "window": {"type": "rolling", "size": "15m", "step": "5m"}, "group_by": "asset", "backfill": "6h",
     "refresh_s": 30},
]

SEED_ALARMS = [
    {"name": "machine_fault", "title": "Machine in FAULT", "target": "signal",
     "description": "Any robot or press reporting FAULT.",
     "select": "demo/plant/assembly/+/+/+/status", "condition": "eq", "threshold": "FAULT", "severity": "high"},
    {"name": "temperature_high", "title": "Machine temperature above 70 °C", "target": "signal",
     "description": "Holds for a minute before it fires; clears below 68 °C.",
     "select": "demo/plant/assembly/+/+/+/temperature", "condition": "gt", "threshold": 70, "deadband": 2,
     "delay_s": 60, "severity": "medium"},
    {"name": "operator_fatigue_high", "title": "Operator fatigue at 8 or more", "target": "signal",
     "description": "Fatigue level from the wearables (0-10).",
     "select": "demo/plant/assembly/+/+/+/fatigue", "condition": "ge", "threshold": 8, "deadband": 1,
     "severity": "high"},
    {"name": "availability_low", "title": "Availability below 60 % today", "target": "aggregation",
     "description": "Share of today in RUNNING, per machine, on the day in progress.",
     "aggregation": "asset_availability_daily", "window": "current", "condition": "lt", "threshold": 60,
     "deadband": 2, "delay_s": 300, "severity": "low"},
    {"name": "status_no_data", "title": "Machine status not updated for 5 minutes", "target": "signal",
     "select": "demo/plant/assembly/+/+/+/status", "condition": "stale", "stale_s": 300, "severity": "medium"},
]


class Runtime:
    def __init__(self):
        self.db = DB()
        self.settings = {**DEFAULT_INGEST, **(self.db.get_setting("ingest") or {})}
        self.adapter_registry = adapter_registry
        self.instances = Instances(self.db)
        self.presets = PRESETS
        self.catalog = Catalog()
        self.catalog.overrides = self.db.get_setting("binding_overrides") or {}
        self.registry = registry
        self.ingestor = Ingestor(self.db, self.catalog, self.instances, self.settings)
        self.aggs = Aggregations(self.db, self.catalog, self.ingestor, self.registry,
                                 on_change=self.notify)
        self.mqtt = MqttAlarms(self.db)
        self.alarms = Alarms(self.db, self.catalog, self.aggs, publisher=self.mqtt)
        self.mqtt.on_connect_cb = self.alarms.republish
        self.mqtt.summary_fn = self.alarms.summary
        self.listeners: list = []
        self.pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix="aiseam-job")
        self.started_at = now_ms()
        self.ready = False
        self.last_error: str | None = None
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._pending_recompute: set[str] = set()
        self._adapters_changed = False
        self.health = BindingHealth(self)
        # the plant being monitored: a display name for people and agents (GUI, REST, MCP)
        self.plant = {"name": os.getenv("AISEAM_PLANT_NAME", "").strip(), **(self.db.get_setting("plant") or {})}

    # ------------------------------------------------------------------ events
    def notify(self):
        for fn in self.listeners:
            try:
                fn()
            except Exception:  # noqa: BLE001
                traceback.print_exc()

    def background(self, fn):
        return self.pool.submit(fn)

    def wake(self):
        self._wake.set()

    def adapters_changed(self, message: str):
        """Called by the API after any plug-and-play change: re-bind on the next loop turn."""
        self._adapters_changed = True
        events.add("adapters", message)
        self.wake()

    def set_plant(self, name: str) -> dict:
        name = " ".join(str(name or "").split())
        if len(name) > 80:
            raise ValueError("the plant name can be at most 80 characters")
        self.plant = {"name": name}
        self.db.set_setting("plant", self.plant)
        events.add("settings", f"Plant name set to '{name}'" if name else "Plant name cleared")
        self.notify()
        return self.plant

    # ------------------------------------------------------------------ manual mappings
    def set_override(self, path: str, source_id: str, address: dict | None) -> dict:
        """Map one leaf by hand: to this source, and to this native address (None: the source's own rule)."""
        src = next((a for a in self.instances.enabled("source") if a.id == source_id), None)
        if src is None:
            raise ValueError(f"'{source_id}' is not an enabled source")
        if address is not None:
            keys = [k for k, _ in src.ADDRESS]
            address = {k: str(v).strip() for k, v in address.items() if k in keys and str(v).strip()}
            missing = [k for k in keys if k not in address]
            if missing:
                raise ValueError(f"the address on {src.type_id} needs {', '.join(missing)}")
        name = next((i["name"] for i in self.instances.items if i["id"] == source_id), source_id)
        ov = {"source_id": source_id, "source_type": src.type_id, "address": address, "at": int(time.time() * 1000)}
        self.catalog.overrides = {**self.catalog.overrides, path: ov}
        self.db.set_setting("binding_overrides", self.catalog.overrides)
        events.add("binding", f"Manual mapping: {path} → {name}" + (f" {address}" if address else " (its own rule)"))
        self._rebind()
        return ov

    def clear_override(self, path: str) -> bool:
        if path not in self.catalog.overrides:
            return False
        self.catalog.overrides = {k: v for k, v in self.catalog.overrides.items() if k != path}
        self.db.set_setting("binding_overrides", self.catalog.overrides)
        events.add("binding", f"Manual mapping removed: {path} is bound automatically again")
        self._rebind()
        return True

    def _rebind(self):
        self._adapters_changed = True
        self.wake()

    def update_settings(self, ingest: dict):
        self.settings.update({k: v for k, v in ingest.items() if k in DEFAULT_INGEST})
        self.db.set_setting("ingest", self.settings)
        self.wake()

    # ------------------------------------------------------------------ loop
    def start(self):
        threading.Thread(target=self._loop, name="aiseam-loop", daemon=True).start()
        threading.Thread(target=self.health.loop, args=(self._stop,), name="aiseam-health", daemon=True).start()
        self.mqtt.start()

    def stop(self):
        self._stop.set()
        self._wake.set()
        self.mqtt.stop()
        self.pool.shutdown(wait=False, cancel_futures=True)

    def refresh_catalog(self, force: bool = False):
        diff = self.catalog.refresh(self.instances, force=force)
        for cid, err in self.catalog.errors.items():
            events.add("error", f"Context provider {self.catalog._ctx_names.get(cid, cid)}: {err}")
        if diff:
            msg = f"Catalog v{diff['version']}: {diff['nodes']} nodes, {diff['series']} series"
            if diff["unbound"]:
                msg += f", {diff['unbound']} unbound leaves"
            if self.ready and (diff["added"] or diff["removed"]):
                msg += f" (+{len(diff['added'])} / -{len(diff['removed'])} series)"
            events.add("context", msg, added=diff["added"][:20], removed=diff["removed"][:20])
            for w in diff["warnings"][:20]:
                events.add("warning", w)
            purged = self.ingestor.purge({s.stream_key for s in self.catalog.snap.series})
            if purged:
                events.add("ingest", f"Dropped the partials of {purged} streams that are no longer bound")
            self.notify()  # routes and tools first, then recomputations (they read the DB)
            if self.ready and diff["changed_series"]:
                self._mark_affected(diff["changed_series"])
        return diff

    def _mark_affected(self, changed: list):
        """Aggregations whose selector now includes/excludes series: their history must be recomputed."""
        for a in self.aggs.list():
            d = a["definition"]
            if d.get("type", "metric") == "metric" and any(self.catalog.matches(d.get("select"), s) for s in changed):
                self._pending_recompute.add(a["name"])
        for a in self.aggs.list():  # derived aggregations follow their inputs
            if set((a["definition"].get("inputs") or {}).values()) & self._pending_recompute:
                self._pending_recompute.add(a["name"])

    def _seed(self):
        if not (self.db.scalar("SELECT count(*) FROM aggregations") or self.db.get_setting("seeded")):
            self.db.set_setting("seeded", True)
            for spec in SEED_AGGREGATIONS:
                try:
                    self.aggs.create(AggregationDef(**spec), owner="seed", background=self.background)
                except Exception as e:  # noqa: BLE001
                    events.add("error", f"Seed '{spec['name']}': {e}")
        if not (self.db.scalar("SELECT count(*) FROM alarm_rules") or self.db.get_setting("alarms_seeded")):
            self.db.set_setting("alarms_seeded", True)
            for spec in SEED_ALARMS:
                try:
                    self.alarms.save_rule(AlarmRule(**spec), owner="seed", create=True)
                except Exception as e:  # noqa: BLE001
                    events.add("error", f"Seed alarm '{spec['name']}': {e}")

    def _recompute_pending(self):
        derived = {a["name"] for a in self.aggs.list() if a["definition"].get("type") == "derived"}
        names = sorted(self._pending_recompute, key=lambda n: (n in derived, n))
        self._pending_recompute.clear()
        events.add("aggregation", "Bound series changed: recomputing the history of " + ", ".join(names))

        def run():
            for n in names:  # sequential: derived ones after their inputs
                jid = jobs.create("backfill", f"Recompute {n} (bound series changed)", aggregation=n)
                self.aggs.run_backfill(n, jid)
        self.background(run)

    def _loop(self):
        while not self._stop.is_set():
            try:
                if not self.ready:
                    self.refresh_catalog(force=True)
                    jid = jobs.create("ingest", "Initial ingestion from the sources")
                    c = self.ingestor.cycle(job_id=jid)
                    jobs.update(jid, status="completed", progress=1.0,
                                message=f"{c['points']:,} points from {c['streams']} streams in {c['seconds']} s")
                    events.add("ingest", f"Initial ingestion: {c['points']:,} points in {c['seconds']} s")
                    self.ready = True
                    self.last_error = None
                    self._seed()
                else:
                    force = self._adapters_changed
                    self._adapters_changed = False
                    self.refresh_catalog(force=force)
                    c = self.ingestor.cycle()
                    if c["new_streams"]:
                        events.add("ingest", f"{c['new_streams']} new streams: initial history loaded "
                                             f"({c['points']:,} points)")
                    if self._pending_recompute:
                        self._recompute_pending()
                    self.aggs.tick()
                    self.alarms.evaluate()
                    self.last_error = None
            except Exception as e:  # noqa: BLE001
                self.last_error = str(e)
                events.add("error", f"Loop: {type(e).__name__}: {e}")
                traceback.print_exc()
            self._wake.wait(self.settings["interval_s"])
            self._wake.clear()

    # ------------------------------------------------------------------ status
    def _health_brief(self) -> dict:
        rep = self.health.report()
        return {"summary": rep["summary"], "last_run": rep["last_run"]}

    def status(self) -> dict:
        db = self.db
        snap = self.catalog.snap
        return {
            "ready": self.ready,
            "plant": self.plant,
            "last_error": self.last_error,
            "started_at": self.started_at,
            "catalog_version": snap.version,
            "context_version": snap.schema.get("version"),
            "nodes": len(snap.nodes),
            "series": len(snap.series),
            "binding": snap.binding,
            "levels": self.catalog.levels,
            "adapters": {k: [{"id": i["id"], "name": i["name"], "type": i["type"], "enabled": i["enabled"]}
                             for i in self.instances.items if i["kind"] == k]
                         for k in ("context", "source")},
            "context_errors": self.catalog.errors,
            "ingest": {**self.ingestor.last_cycle, "coverage": self.ingestor.coverage()},
            "partials": {"numeric_rows": db.scalar("SELECT count(*) FROM p_num"),
                         "state_rows": db.scalar("SELECT count(*) FROM p_state")},
            "aggregations": db.scalar("SELECT count(*) FROM aggregations"),
            "results": db.scalar("SELECT count(*) FROM agg_results"),
            "functions": len(self.registry.list()),
            "health": self._health_brief(),
            "alarms": {**{k: v for k, v in self.alarms.summary().items() if k != "last_eval"},
                       "mqtt": {"connected": self.mqtt.connected, "enabled": self.mqtt.cfg["enabled"]}},
            "settings": self.settings,
            "time": now_ms(),
        }


def wait_ready(rt: Runtime, timeout: float = 120):
    t0 = time.time()
    while not rt.ready and time.time() - t0 < timeout:
        time.sleep(0.5)
    return rt.ready
