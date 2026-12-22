"""Raw history through the TimeSeriesSource interface, with LTTB downsampling.

An agent (or a chart) must never receive hundreds of thousands of points: `max_points`
caps the response, with LTTB for numeric series (keeps the signal shape) and run-length
segments for states.
"""
from __future__ import annotations

from collections import defaultdict

from aiseam.adapters.instances import Instances
from aiseam.catalog import Catalog, Series
from aiseam.events import now_ms

MAX_RAW_SPAN_MS = 7 * 86_400_000
RANGES = {"1h": 3_600_000, "6h": 21_600_000, "1d": 86_400_000, "1w": 604_800_000}


def lttb(points: list[tuple[int, float]], n: int) -> list[tuple[int, float]]:
    if n >= len(points) or n < 3:
        return points
    out = [points[0]]
    every = (len(points) - 2) / (n - 2)
    a = 0
    for i in range(n - 2):
        s = int((i + 1) * every) + 1
        e = min(int((i + 2) * every) + 1, len(points))
        avg_x = sum(p[0] for p in points[s:e]) / max(1, e - s)
        avg_y = sum(p[1] for p in points[s:e]) / max(1, e - s)
        rs, re_ = int(i * every) + 1, int((i + 1) * every) + 1
        ax, ay = points[a]
        best, best_area = rs, -1.0
        for j in range(rs, re_):
            area = abs((ax - avg_x) * (points[j][1] - ay) - (ax - points[j][0]) * (avg_y - ay))
            if area > best_area:
                best, best_area = j, area
        out.append(points[best])
        a = best
    out.append(points[-1])
    return out


def fetch(instances: Instances, s: Series, t_from=None, t_to=None, rng=None, last=None) -> tuple[str, list[dict]]:
    src = instances.live(s.source_id)
    if last:
        return "last", src.last(s.address, [s.field], min(int(last), 10_000))
    t_to = t_to or now_ms()
    if rng:
        if rng not in RANGES:
            raise ValueError(f"range must be one of {list(RANGES)}")
        t_from = t_to - RANGES[rng]
    t_from = t_from or t_to - 3_600_000
    if t_to - t_from > MAX_RAW_SPAN_MS:
        raise ValueError("raw history is limited to 7 days per request: use an aggregation")
    pts: list[dict] = []
    for page in src.read(s.address, [s.field], t_from, t_to):
        pts.extend(page)
    return ("range" if rng else "interval"), pts


def history(instances: Instances, catalog: Catalog, path: str, t_from=None, t_to=None, rng=None, last=None,
            max_points: int = 500) -> dict:
    s = catalog.snap.series_by_path.get(path)
    if s is None:
        raise KeyError(f"no series with path '{path}'")
    modality, raw = fetch(instances, s, t_from, t_to, rng, last)
    raw.sort(key=lambda p: p["timestamp"])
    base = {"path": path, "kind": s.kind, "dtype": s.dtype, "unit": s.unit, "source": s.source_id,
            "source_type": s.source_type, "modality": modality, "raw_count": len(raw)}
    vals = [(p["timestamp"], p.get(s.field)) for p in raw if p.get(s.field) is not None]
    if s.dtype == "number":
        pts = [(t, float(v)) for t, v in vals]
        if not pts:
            return {**base, "points": [], "stats": None}
        ys = [v for _, v in pts]
        stats = {"count": len(ys), "min": min(ys), "max": max(ys), "avg": sum(ys) / len(ys),
                 "first": ys[0], "last": ys[-1], "from": pts[0][0], "to": pts[-1][0]}
        ds = lttb(pts, max(3, int(max_points)))
        return {**base, "downsampled": len(ds) < len(pts), "points": [[t, round(v, 4)] for t, v in ds],
                "stats": stats}
    segs: list[list] = []
    for t, v in vals:
        v = str(v)
        if segs and segs[-1][2] == v:
            segs[-1][1] = t
        else:
            if segs:
                segs[-1][1] = t
            segs.append([t, t, v])
    dur: dict[str, int] = defaultdict(int)
    for a, b, v in segs:
        dur[v] += b - a
    tot = sum(dur.values()) or 1
    stats = {"count": len(vals), "states": {k: {"seconds": v / 1000, "percent": round(100 * v / tot, 1)}
                                            for k, v in sorted(dur.items())},
             "transitions": max(0, len(segs) - 1), "last": vals[-1][1] if vals else None}
    return {**base, "segments": segs[-int(max_points):], "truncated": len(segs) > max_points, "stats": stats}


def current(instances: Instances, catalog: Catalog, path: str) -> dict:
    s = catalog.snap.series_by_path.get(path)
    if s is None:
        raise KeyError(f"no series with path '{path}'")
    v = instances.live(s.source_id).last(s.address, [s.field], 1)
    last = v[-1] if v else None
    return {"path": path, "unit": s.unit, "kind": s.kind, "source": s.source_id,
            "timestamp": last["timestamp"] if last else None,
            "value": last.get(s.field) if last else None}
