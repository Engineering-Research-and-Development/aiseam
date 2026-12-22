"""Independent reference: recompute aggregates straight from the plant generator (sims/plant.py).

Every simulated system (Clawdite, InfluxDB, Kafka, OPC UA, NGSI-LD, TimescaleDB, ...) serves the
values of this generator, so any context × source combination must give these numbers.
"""
from __future__ import annotations

from sims import plant

MIN = 60_000


def raw(asset: str, signal: str, field: str, a: int, b: int) -> list[tuple[int, object]]:
    """Samples in [a - 2 min, b] (b included: the point at b closes the last LOCF interval)."""
    return [(r["timestamp"], r[field]) for r in plant.series_samples(asset, signal, a - 2 * MIN, b) if field in r]


def locf(points, a: int, b: int, max_gap_ms: int = 120_000):
    """Area, duration and time per state of a step function (last value carried forward) inside [a, b)."""
    area, dur, by_state = 0.0, 0, {}
    for (t0, v0), (t1, _) in zip(points, points[1:]):
        if t1 - t0 > max_gap_ms:
            continue
        lo, hi = max(t0, a), min(t1, b)
        if hi > lo:
            if isinstance(v0, str):
                by_state[v0] = by_state.get(v0, 0) + (hi - lo)
            else:
                area += v0 * (hi - lo)
            dur += hi - lo
    return area, dur, by_state


def twa(asset, signal, field, a, b):
    area, dur, _ = locf(raw(asset, signal, field, a, b), a, b)
    return area / dur if dur else None


def avg(asset, signal, field, a, b):
    vals = [v for t, v in raw(asset, signal, field, a, b) if a <= t < b]
    return sum(vals) / len(vals) if vals else None


def delta(asset, signal, field, a, b):
    pts = raw(asset, signal, field, a, b)
    inc = 0.0
    for (t0, v0), (t1, v1) in zip(pts, pts[1:]):
        if a <= t1 < b:
            inc += v1 - v0 if v1 >= v0 else v1
    return inc


def ratio_in(asset, signal, field, state, a, b):
    _, dur, st = locf(raw(asset, signal, field, a, b), a, b)
    return 100 * st.get(state, 0) / dur if dur else None


def max_of(assets, signal, field, a, b):
    vals = [v for x in assets for t, v in raw(x, signal, field, a, b) if a <= t < b]
    return max(vals) if vals else None
