"""Time windows: fixed, calendar, shift and rolling.

Boundaries are always whole minutes, because partials are per minute.
Time zones and daylight saving time are handled with zoneinfo.
"""
from __future__ import annotations

import re
from datetime import date, datetime, time as dtime, timedelta, timezone
from zoneinfo import ZoneInfo

MIN = 60_000
UNITS = {"m": MIN, "h": 60 * MIN, "d": 1440 * MIN, "w": 7 * 1440 * MIN}
DEFAULT_SHIFTS = [
    {"name": "morning", "start": "06:00", "end": "14:00"},
    {"name": "afternoon", "start": "14:00", "end": "22:00"},
    {"name": "night", "start": "22:00", "end": "06:00"},
]
MAX_WINDOWS = 20_000


def parse_duration(s: str) -> int:
    m = re.fullmatch(r"\s*(\d+)\s*([mhdw])\s*", str(s or ""))
    if not m:
        raise ValueError(f"invalid duration: {s!r} (use e.g. 5m, 1h, 1d, 1w)")
    v = int(m.group(1)) * UNITS[m.group(2)]
    if v < MIN:
        raise ValueError("the minimum duration is 1m")
    return v


def parse_time(s: str, now: int | None = None) -> int:
    """Accepts Unix ms, ISO 8601, or relative times such as 'now', 'now-24h', '-7d'."""
    if s is None or s == "":
        raise ValueError("missing time")
    if isinstance(s, (int, float)):
        return int(s)
    s = str(s).strip()
    if re.fullmatch(r"\d{11,14}", s):
        return int(s)
    now = now if now is not None else int(datetime.now(timezone.utc).timestamp() * 1000)
    if s == "now":
        return now
    m = re.fullmatch(r"(?:now)?\s*-\s*(\d+[mhdw])", s)
    if m:
        return now - parse_duration(m.group(1))
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError as e:
        raise ValueError(f"invalid time: {s!r}") from e
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=ZoneInfo("Europe/Rome"))
    return int(dt.timestamp() * 1000)


def _ms(dt: datetime) -> int:
    return int(dt.timestamp() * 1000)


def _local(ms: int, tz: ZoneInfo) -> datetime:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).astimezone(tz)


def _hhmm(s: str) -> dtime:
    h, m = s.split(":")
    return dtime(int(h), int(m))


def describe(spec: dict) -> str:
    t = spec.get("type")
    if t == "fixed":
        return f"fixed {spec.get('size')} windows"
    if t == "calendar":
        return {"day": "daily", "week": "weekly", "month": "monthly"}.get(spec.get("unit"), "") + \
            f" ({spec.get('tz', 'Europe/Rome')})"
    if t == "shift":
        return "per shift (" + ", ".join(s["name"] for s in spec.get("shifts") or DEFAULT_SHIFTS) + ")"
    if t == "rolling":
        return f"rolling {spec.get('size')} every {spec.get('step', '1m')}"
    return str(spec)


def validate(spec: dict):
    t = spec.get("type")
    if t not in ("fixed", "calendar", "shift", "rolling"):
        raise ValueError("window.type must be fixed, calendar, shift or rolling")
    ZoneInfo(spec.get("tz", "Europe/Rome"))
    if t in ("fixed", "rolling"):
        parse_duration(spec.get("size"))
    if t == "rolling":
        parse_duration(spec.get("step", "1m"))
    if t == "calendar" and spec.get("unit") not in ("day", "week", "month"):
        raise ValueError("window.unit must be day, week or month")
    if t == "shift":
        for s in spec.get("shifts") or DEFAULT_SHIFTS:
            _hhmm(s["start"]), _hhmm(s["end"])


def nominal_length(spec: dict) -> int:
    t = spec.get("type")
    if t in ("fixed", "rolling"):
        return parse_duration(spec["size"])
    if t == "calendar":
        return {"day": 1, "week": 7, "month": 31}[spec["unit"]] * UNITS["d"]
    return 12 * UNITS["h"]


def generate(spec: dict, t_from: int, t_to: int, now: int) -> list[tuple[int, int, str]]:
    """Windows that intersect [t_from, t_to] and started before now."""
    tz = ZoneInfo(spec.get("tz", "Europe/Rome"))
    t_to = min(t_to, now)
    out: list[tuple[int, int, str]] = []
    t = spec["type"]
    if t == "fixed":
        size = parse_duration(spec["size"])
        off = int(_local(t_from, tz).utcoffset().total_seconds() * 1000)
        start = (t_from + off) // size * size - off
        while start < t_to and len(out) < MAX_WINDOWS:
            end = start + size
            lab = _local(start, tz).strftime("%Y-%m-%d %H:%M" if size < UNITS["d"] else "%Y-%m-%d")
            out.append((start, end, lab))
            start = end
    elif t == "rolling":
        size, step = parse_duration(spec["size"]), parse_duration(spec.get("step", "1m"))
        end = (t_to // step) * step
        while end > t_from and len(out) < MAX_WINDOWS:
            out.append((end - size, end, "→ " + _local(end, tz).strftime("%m-%d %H:%M")))
            end -= step
        out.reverse()
    elif t == "calendar":
        unit = spec["unit"]
        d = _local(t_from, tz).date()
        if unit == "week":
            d = d - timedelta(days=d.weekday())
        if unit == "month":
            d = d.replace(day=1)
        while len(out) < MAX_WINDOWS:
            if unit == "day":
                nxt = d + timedelta(days=1)
                lab = d.isoformat()
            elif unit == "week":
                nxt = d + timedelta(days=7)
                iso = d.isocalendar()
                lab = f"{iso[0]}-W{iso[1]:02d}"
            else:
                nxt = (d.replace(day=28) + timedelta(days=4)).replace(day=1)
                lab = d.strftime("%Y-%m")
            s = _ms(datetime.combine(d, dtime(0), tz))
            if s >= t_to:
                break
            out.append((s, _ms(datetime.combine(nxt, dtime(0), tz)), lab))
            d = nxt
    elif t == "shift":
        shifts = spec.get("shifts") or DEFAULT_SHIFTS
        d: date = _local(t_from, tz).date() - timedelta(days=1)
        last = _local(t_to, tz).date()
        while d <= last and len(out) < MAX_WINDOWS:
            for sh in shifts:
                st, en = _hhmm(sh["start"]), _hhmm(sh["end"])
                s = _ms(datetime.combine(d, st, tz))
                e_day = d + timedelta(days=1) if (en.hour, en.minute) <= (st.hour, st.minute) else d
                e = _ms(datetime.combine(e_day, en, tz))
                if e > t_from and s < t_to:
                    out.append((s, e, f"{d.isoformat()} {sh['name']}"))
            d += timedelta(days=1)
        out.sort()
    return out
