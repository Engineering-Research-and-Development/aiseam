"""Shared plant model and deterministic data generator for every simulator.

All simulated systems (UNS KG, Clawdite, AAS, NGSI-LD, InfluxDB, TimescaleDB, OPC UA,
Kafka) describe the same plant and serve the same numbers. Every value is a pure
function of (asset, signal, timestamp), so any context x source combination yields
identical aggregates and the tests can check them.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from functools import lru_cache
from zoneinfo import ZoneInfo

NS = uuid.UUID("6f1c2a9e-1b7d-4c55-9a3e-2d3f4b5c6a71")
PERIOD_MS = int(float(os.getenv("SIM_PERIOD_S", "15")) * 1000)
SEG_MS = 5 * 60 * 1000            # machine state changes at most every 5 minutes
DAY_MS = 86_400_000
TZ = ZoneInfo("Europe/Rome")
COUNTER_RESET_DAYS = 10           # energy counters reset every 10 days (UTC)
LEVELS = ["enterprise", "site", "area", "line", "cell", "asset"]
NAMING_RULE = r"^[a-z0-9][a-z0-9-]*$"
ENTERPRISE, SITE, AREA = "demo", "plant", "assembly"
SHIFTS = {"morning": (6, 14), "afternoon": (14, 22), "night": (22, 6)}
STATE_FILE = os.getenv("SIM_STATE_FILE", os.path.join(os.path.dirname(__file__), "..", "data", "sim_state.json"))


def uid(*parts: str) -> str:
    return str(uuid.uuid5(NS, "/".join(parts)))


def now_ms() -> int:
    return int(time.time() * 1000)


def clawdite_descriptor_id(model: str, signal: str) -> str:
    return uid("descriptor", model, signal)


def clawdite_model_id(model: str) -> str:
    return uid("model", model)


# --------------------------------------------------------------------------- model
@dataclass(frozen=True)
class Signal:
    key: str                 # signal name used in paths and in every system (temperature, energy, ...)
    kind: str                # measurement | state
    fields: tuple            # ((field, "NUMBER"|"STRING"), ...)
    unit: str | None = None
    unit_code: str | None = None   # UN/CEFACT code (used by NGSI-LD)
    semantics: str = "gauge"       # gauge | counter | state
    categories: tuple = ()
    clawdite_name: str = ""        # descriptor name in Clawdite


SIGNALS = {
    "temperature": Signal("temperature", "measurement", (("temp", "NUMBER"),), "°C", "CEL", "gauge",
                          clawdite_name="Temperature"),
    "vibration": Signal("vibration", "measurement", (("acc_x", "NUMBER"), ("acc_y", "NUMBER"), ("acc_z", "NUMBER")),
                        "m/s²", "MSK", "gauge", clawdite_name="Vibration"),
    "energy": Signal("energy", "measurement", (("kwh", "NUMBER"),), "kWh", "KWH", "counter", clawdite_name="Energy"),
    "status": Signal("status", "state", (("status", "STRING"),), None, None, "state",
                     ("RUNNING", "IDLE", "FAULT"), clawdite_name="MachineStatus"),
    "heart-rate": Signal("heart-rate", "measurement", (("hr", "NUMBER"),), "bpm", "4N", "gauge", clawdite_name="HR"),
    "fatigue": Signal("fatigue", "state", (("fatigue", "NUMBER"),), None, None, "gauge", clawdite_name="FatigueLevel"),
}

MODELS = {
    "robot": {"name": "Cobot C10", "category": "Robot", "signals": ["temperature", "vibration", "energy", "status"]},
    "press": {"name": "Hydraulic press P200", "category": "Press", "signals": ["temperature", "energy", "status"]},
    "operator": {"name": "Assembly operator", "category": "Operator", "signals": ["heart-rate", "fatigue"]},
}


@dataclass
class Asset:
    name: str
    model: str
    line: str
    cell: str
    shift: str | None = None
    spare: bool = False        # exists in data systems, mapped in context systems only on demand
    id: str = field(default="")

    def __post_init__(self):
        self.id = uid("entity", self.name)

    @property
    def path(self) -> str:
        return f"{ENTERPRISE}/{SITE}/{AREA}/{self.line}/{self.cell}/{self.name}"

    @property
    def signals(self) -> list[Signal]:
        return [SIGNALS[s] for s in MODELS[self.model]["signals"]]


def _build() -> list[Asset]:
    out, op = [], 0
    for li, line in enumerate(["line-1", "line-2"], start=1):
        for ci, cell in enumerate(["cell-1", "cell-2"], start=1):
            r = (li - 1) * 2 + ci
            out.append(Asset(f"robot-{r}", "robot", line, cell))
            out.append(Asset(f"press-{r}", "press", line, cell))
            op += 1
            out.append(Asset(f"operator-{op}", "operator", line, cell, shift="morning" if op % 2 else "afternoon"))
    out.append(Asset("robot-9", "robot", "line-2", "cell-2", spare=True))
    return out


ASSETS = _build()
ASSET_BY_NAME = {a.name: a for a in ASSETS}
ASSET_BY_ID = {a.id: a for a in ASSETS}
LINES = sorted({a.line for a in ASSETS})


def cells() -> list[tuple[str, str]]:
    return sorted({(a.line, a.cell) for a in ASSETS})


# --------------------------------------------------------------------------- shared sim state
_state_cache = {"mtime": None, "data": {"robot9": False}}


def sim_state() -> dict:
    try:
        m = os.path.getmtime(STATE_FILE)
        if m != _state_cache["mtime"]:
            with open(STATE_FILE) as f:
                _state_cache["data"] = {"robot9": False, **json.load(f)}
            _state_cache["mtime"] = m
    except (OSError, ValueError):
        _state_cache["data"] = {"robot9": False}
        _state_cache["mtime"] = None
    return _state_cache["data"]


def set_sim_state(**kw) -> dict:
    data = {**sim_state(), **kw}
    os.makedirs(os.path.dirname(os.path.abspath(STATE_FILE)), exist_ok=True)
    with open(STATE_FILE, "w") as f:
        json.dump(data, f)
    return sim_state()


def visible_assets() -> list[Asset]:
    """Assets mapped in the context systems (the spare robot only when enabled)."""
    show = sim_state().get("robot9", False)
    return [a for a in ASSETS if not a.spare or show]


# --------------------------------------------------------------------------- generator
def rnd(*key) -> float:
    h = hashlib.blake2b(repr(key).encode(), digest_size=8).digest()
    return int.from_bytes(h, "big") / 2**64


@lru_cache(maxsize=4096)
def _utc_offset_ms(hour_bucket: int) -> int:
    dt = datetime.fromtimestamp(hour_bucket * 3600, tz=timezone.utc).astimezone(TZ)
    return int(dt.utcoffset().total_seconds() * 1000)


def local_ms(t: int) -> int:
    return t + _utc_offset_ms(t // 3_600_000)


def local_hour(t: int) -> float:
    return (local_ms(t) % DAY_MS) / 3_600_000


@lru_cache(maxsize=300_000)
def _status_seg(asset: str, seg: int) -> str:
    h = local_hour(seg * SEG_MS)
    p_run = 0.45 if (h >= 22 or h < 6) else 0.82
    r = rnd(asset, "st", seg)
    if r < 0.04:
        return "FAULT"
    return "RUNNING" if r < 0.04 + p_run else "IDLE"


def status_at(asset: str, t: int) -> str:
    return _status_seg(asset, t // SEG_MS)


RATE_KW = {"robot": {"RUNNING": 4.5, "IDLE": 0.8, "FAULT": 0.3}, "press": {"RUNNING": 11.0, "IDLE": 1.5, "FAULT": 0.5}}


@lru_cache(maxsize=20_000)
def _day_prefix(asset: str, model: str, day: int) -> tuple:
    rates, acc, s = RATE_KW[model], [0.0], 0.0
    first = day * DAY_MS // SEG_MS
    for i in range(DAY_MS // SEG_MS):
        s += rates[_status_seg(asset, first + i)] * (SEG_MS / 3_600_000)
        acc.append(s)
    return tuple(acc)


@lru_cache(maxsize=20_000)
def _day_start(asset: str, model: str, day: int) -> float:
    if day % COUNTER_RESET_DAYS == 0:
        return 0.0
    return _day_start(asset, model, day - 1) + _day_prefix(asset, model, day - 1)[-1]


def energy_at(asset: str, model: str, t: int) -> float:
    day, seg = t // DAY_MS, (t % DAY_MS) // SEG_MS
    seg_start = day * DAY_MS + seg * SEG_MS
    rate = RATE_KW[model][status_at(asset, t)]
    return _day_start(asset, model, day) + _day_prefix(asset, model, day)[seg] + rate * (t - seg_start) / 3_600_000


def on_shift(shift: str, t: int) -> tuple[bool, float]:
    start, end = SHIFTS[shift]
    h = local_hour(t)
    if start < end:
        return (True, h - start) if start <= h < end else (False, 0.0)
    if h >= start:
        return True, h - start
    if h < end:
        return True, h + 24 - start
    return False, 0.0


def sample(asset_name: str, signal: str, t: int) -> dict | None:
    """One sample with flat keys (timestamp + fields), the Clawdite/MQTT message shape."""
    a = ASSET_BY_NAME[asset_name]
    if a.model in ("robot", "press"):
        st = status_at(a.name, t)
        if signal == "status":
            return {"timestamp": t, "status": st}
        if signal == "temperature":
            base = 42.0 if a.model == "robot" else 58.0
            off = rnd(a.name, "off") * 4
            daily = 4 * math.sin(2 * math.pi * (local_ms(t) % DAY_MS) / DAY_MS - math.pi / 2)
            effect = {"RUNNING": 6.0, "IDLE": -3.0, "FAULT": 14.0}[st]
            return {"timestamp": t, "temp": round(base + off + daily + effect + (rnd(a.name, "t", t) - 0.5) * 1.2, 2)}
        if signal == "vibration" and a.model == "robot":
            amp = {"RUNNING": 0.9, "IDLE": 0.08, "FAULT": 2.8}[st]
            return {"timestamp": t,
                    "acc_x": round(amp * (2 * rnd(a.name, "x", t) - 1), 3),
                    "acc_y": round(0.7 * amp * (2 * rnd(a.name, "y", t) - 1), 3),
                    "acc_z": round(9.81 + 0.5 * amp * (2 * rnd(a.name, "z", t) - 1), 3)}
        if signal == "energy":
            return {"timestamp": t, "kwh": round(energy_at(a.name, a.model, t), 3)}
        return None
    present, hours_in = on_shift(a.shift, t)
    if not present:
        return None  # wearables only transmit during the shift
    if signal == "heart-rate":
        work = 8 * math.sin(2 * math.pi * t / (47 * 60_000)) + 6 * rnd(a.name, "w", t // 60_000)
        return {"timestamp": t, "hr": round(72 + work + 1.6 * hours_in + (rnd(a.name, "hr", t) - 0.5) * 6, 1)}
    if signal == "fatigue":
        return {"timestamp": t, "fatigue": min(10, int(hours_in * 1.3 + rnd(a.name, "f", t // 600_000) * 1.5))}
    return None


def slots(t_from: int, t_to: int) -> range:
    """Sampling instants in [t_from, t_to], aligned to the period."""
    first = -(-t_from // PERIOD_MS) * PERIOD_MS
    return range(first, t_to + 1, PERIOD_MS)


def series_samples(asset: str, signal: str, t_from: int, t_to: int) -> list[dict]:
    t_to = min(t_to, now_ms())
    return [s for t in slots(t_from, t_to) if (s := sample(asset, signal, t)) is not None]


def last_sample(asset: str, signal: str, t: int | None = None, max_back_ms: int = 16 * 3_600_000) -> dict | None:
    t = (t or now_ms()) // PERIOD_MS * PERIOD_MS
    stop = t - max_back_ms
    while t > stop:
        s = sample(asset, signal, t)
        if s is not None:
            return s
        t -= PERIOD_MS
    return None


def all_series() -> list[tuple[Asset, Signal]]:
    return [(a, s) for a in ASSETS for s in a.signals]
