"""Configured adapter instances: the plug-and-play layer behind the GUI.

An instance = (kind, adapter type, name, enabled, config). Sources are ordered: a context leaf
is bound to the first enabled source that can serve it. Every change bumps `version`, which
tells the catalog to re-bind.
"""
from __future__ import annotations

import threading
import uuid

from aiseam.adapters import registry
from aiseam.adapters.base import Adapter, timed
from aiseam.db import DB

PRESETS = [
    {"id": "default", "label": "UNS Knowledge Graph + Clawdite + InfluxDB + TimescaleDB + CSV on S3",
     "description": "Context from a UNS Knowledge Graph; history from Clawdite (Orchestrator + HDM). "
                    "InfluxDB (energy meters), TimescaleDB (operator wearables) and CSV exports in an "
                    "S3-compatible bucket (vibration) sit next to it to show several time-series sources at once: "
                    "the graph says which signal lives where.",
     "context": [("uns-kg", "UNS Knowledge Graph")],
     "source": [("clawdite", "Clawdite"), ("influxdb", "InfluxDB"), ("timescaledb", "TimescaleDB"),
                ("csv", "CSV files on S3", {"storage": "s3"})]},
    {"id": "opcua", "label": "OPC UA (address space + historical access)",
     "description": "A single OPC UA server gives both the structure and the history.",
     "context": [("opcua", "OPC UA address space")], "source": [("opcua-ha", "OPC UA Historical Access")]},
    {"id": "aas-influx", "label": "Asset Administration Shell + InfluxDB",
     "description": "Asset twins from an AAS repository, time series in InfluxDB.",
     "context": [("aas", "AAS repository")], "source": [("influxdb", "InfluxDB")]},
    {"id": "ngsild", "label": "NGSI-LD / FIWARE (context + temporal API)",
     "description": "Entities and relationships from an NGSI-LD broker, history from its temporal API.",
     "context": [("ngsi-ld", "NGSI-LD broker")], "source": [("ngsi-ld-temporal", "NGSI-LD temporal")]},
    {"id": "yaml-kafka", "label": "YAML file + Kafka",
     "description": "A plant model kept as a YAML file under version control; telemetry history read from Kafka topics.",
     "context": [("yaml", "YAML plant model")], "source": [("kafka", "Kafka")]},
    {"id": "yaml-timescale", "label": "YAML file + TimescaleDB",
     "description": "A hand-written plant model for small sites, data in TimescaleDB/PostgreSQL.",
     "context": [("yaml", "YAML plant model")], "source": [("timescaledb", "TimescaleDB")]},
]


class Instances:
    def __init__(self, db: DB):
        self.db = db
        self._lock = threading.RLock()
        self._live: dict[str, Adapter] = {}
        self.version = 0
        self.last_tests: dict[str, dict] = {}
        # only context providers and sources (settings saved by older versions may hold other kinds)
        self.items: list[dict] = [i for i in db.get_setting("adapters") or [] if i.get("kind") in ("context", "source")]
        # drop instances of adapter types this version no longer has (e.g. the MQTT metadata provider)
        known = []
        for i in self.items:
            try:
                registry.get(i["kind"], i["type"])
                known.append(i)
            except KeyError:
                pass
        self.items = known
        if not self.items:
            self.apply_preset("default", save=False)
        self._save()

    # ------------------------------------------------------------------ persistence
    def _save(self):
        self.db.set_setting("adapters", self.items)
        self.version += 1

    def _drop_live(self, iid: str | None = None):
        for k in list(self._live):
            if iid is None or k == iid:
                try:
                    self._live.pop(k).close()
                except Exception:  # noqa: BLE001
                    pass

    # ------------------------------------------------------------------ access
    def list(self, kind: str | None = None) -> list[dict]:
        with self._lock:
            out = [dict(i, test=self.last_tests.get(i["id"])) for i in self.items if not kind or i["kind"] == kind]
            for i in out:
                try:
                    cls = registry.get(i["kind"], i["type"])
                    i["type_label"] = cls.label
                    i["standard"] = cls.standard
                except KeyError:
                    i["type_label"] = f"{i['type']} (missing)"
            return out

    def get(self, iid: str) -> dict:
        for i in self.items:
            if i["id"] == iid:
                return i
        raise KeyError(f"adapter instance '{iid}' not found")

    def live(self, iid: str) -> Adapter:
        with self._lock:
            if iid not in self._live:
                i = self.get(iid)
                self._live[iid] = registry.get(i["kind"], i["type"])(iid, i["config"])
            return self._live[iid]

    def enabled(self, kind: str) -> list[Adapter]:
        with self._lock:
            out = []
            for i in self.items:
                if i["kind"] == kind and i["enabled"]:
                    try:
                        out.append(self.live(i["id"]))
                    except Exception:  # noqa: BLE001 - a broken instance must not stop the others
                        pass
            return out

    # ------------------------------------------------------------------ changes
    def add(self, kind: str, type_id: str, name: str | None = None, config: dict | None = None,
            enabled: bool = True) -> dict:
        cls = registry.get(kind, type_id)
        with self._lock:
            item = {"id": f"{type_id}-{uuid.uuid4().hex[:6]}", "kind": kind, "type": type_id,
                    "name": name or cls.label, "enabled": enabled,
                    "config": {f.name: f.default for f in cls.config_fields} | (config or {})}
            self.items.append(item)
            self._save()
            return item

    def update(self, iid: str, name: str | None = None, config: dict | None = None, enabled: bool | None = None):
        with self._lock:
            i = self.get(iid)
            if name is not None:
                i["name"] = name
            if config is not None:
                i["config"] = config
            if enabled is not None:
                i["enabled"] = enabled
            self._drop_live(iid)
            self.last_tests.pop(iid, None)
            self._save()
            return i

    def remove(self, iid: str):
        with self._lock:
            self.get(iid)
            self.items = [i for i in self.items if i["id"] != iid]
            self._drop_live(iid)
            self._save()

    def move(self, iid: str, delta: int):
        with self._lock:
            i = self.get(iid)
            same = [x for x in self.items if x["kind"] == i["kind"]]
            pos = same.index(i)
            new = max(0, min(len(same) - 1, pos + delta))
            same.insert(new, same.pop(pos))
            others = [x for x in self.items if x["kind"] != i["kind"]]
            self.items = others + same
            self._save()

    def apply_preset(self, preset_id: str, save: bool = True) -> dict:
        p = next((x for x in PRESETS if x["id"] == preset_id), None)
        if not p:
            raise KeyError(f"unknown preset '{preset_id}'")
        with self._lock:
            self.items = []
            self._drop_live()
            self.last_tests.clear()
            for kind in ("context", "source"):
                for type_id, name, *extra in p[kind]:      # (type, name) or (type, name, config overrides)
                    cls = registry.get(kind, type_id)
                    self.items.append({"id": f"{type_id}-{uuid.uuid4().hex[:6]}", "kind": kind, "type": type_id,
                                       "name": name, "enabled": True,
                                       "config": {**{f.name: f.default for f in cls.config_fields}, **(extra[0] if extra else {})}})
            if save:
                self._save()
        return p

    # ------------------------------------------------------------------ tests
    def test(self, iid: str) -> dict:
        r = timed(lambda: None)
        try:
            r = self.live(iid).test()
        except Exception as e:  # noqa: BLE001
            r = {"ok": False, "detail": f"{type(e).__name__}: {e}", "ms": 0}
        self.last_tests[iid] = r
        return r

    @staticmethod
    def test_config(kind: str, type_id: str, config: dict) -> dict:
        a = registry.get(kind, type_id)("probe", config)
        try:
            return a.test()
        finally:
            a.close()
