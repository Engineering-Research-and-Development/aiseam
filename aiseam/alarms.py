"""Alarms: rules on single signals or on aggregations, evaluated after every ingestion cycle.

A rule watches either the signals a context selector matches (one alarm per signal) or the groups of an
aggregation (one alarm per group). It fires when its condition holds for `delay_s` seconds and clears
once the value is back past the threshold by `deadband` (no chattering around the limit).

States follow the ISA-18.2 life cycle, simplified:
    normal -> active, unacknowledged -> active, acknowledged -> normal
    active, unacknowledged -> returned to normal, unacknowledged -> (ack) normal
An alarm that returns to normal before anyone acknowledged it stays listed until it is acknowledged.

Active alarms are served by REST and MCP and published on MQTT (retained, one topic per alarm, plus an
events topic): external systems pick whichever suits them.
"""
from __future__ import annotations

import hashlib
import json
import threading
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from aiseam.catalog import Catalog
from aiseam.db import DB
from aiseam.events import events, now_ms

NAME_RE = r"^[a-z][a-z0-9_]{2,48}$"
SEVERITIES = ["critical", "high", "medium", "low"]
OPS = {"gt": ">", "ge": "≥", "lt": "<", "le": "≤", "eq": "=", "ne": "≠", "stale": "no data for"}
HISTORY_KEEP = 5000

SCHEMA = [
    """CREATE TABLE IF NOT EXISTS alarm_rules (
        name TEXT PRIMARY KEY, definition JSON, owner TEXT, created_at BIGINT, updated_at BIGINT)""",
    """CREATE TABLE IF NOT EXISTS alarm_state (id TEXT PRIMARY KEY, data JSON)""",
    """CREATE TABLE IF NOT EXISTS alarm_events (
        ts BIGINT, id TEXT, rule TEXT, subject TEXT, event TEXT, severity TEXT, value TEXT, message TEXT, actor TEXT)""",
]


class AlarmRule(BaseModel):
    name: str = Field(pattern=NAME_RE, description="Identifier (lowercase letters, digits, underscore)")
    title: str = ""
    description: str = ""
    target: Literal["signal", "aggregation"] = "signal"
    select: str | None = Field(None, description="Signal rules: a path or a selector with wildcards (+ one level, # every level below)")
    field: str | None = Field(None, description="Signal rules: pick one field (e.g. acc-x) when the node has several")
    aggregation: str | None = Field(None, description="Aggregation rules: the aggregation to watch")
    window: Literal["current", "last_complete"] = Field(
        "current", description="Aggregation rules: watch the window in progress, or the last complete one")
    condition: Literal["gt", "ge", "lt", "le", "eq", "ne", "stale"] = "gt"
    threshold: float | str | None = Field(None, description="Number, or a state (e.g. FAULT) with eq / ne")
    deadband: float = Field(0, ge=0, description="To clear, the value must be back past the threshold by this much")
    delay_s: int = Field(0, ge=0, le=86_400, description="The condition must hold this long before the alarm fires")
    stale_s: int = Field(300, ge=10, le=7 * 86_400, description="Condition 'stale': seconds without a new value")
    severity: Literal["critical", "high", "medium", "low"] = "medium"
    message: str = Field("", description="Text for operators; {subject} {value} {unit} {threshold} are replaced")
    enabled: bool = True

    @model_validator(mode="after")
    def _check(self):
        if self.target == "signal" and not self.select:
            raise ValueError("a signal rule needs 'select' (a path or a selector)")
        if self.target == "aggregation" and not self.aggregation:
            raise ValueError("an aggregation rule needs 'aggregation'")
        if self.condition != "stale" and (self.threshold is None or self.threshold == ""):
            raise ValueError(f"condition '{self.condition}' needs a threshold")
        if self.condition in ("gt", "ge", "lt", "le") and not _is_num(self.threshold):
            raise ValueError(f"condition '{self.condition}' needs a numeric threshold")
        if self.target == "aggregation" and self.condition in ("eq", "ne") and not _is_num(self.threshold):
            raise ValueError("aggregation results are numbers: use a numeric threshold")
        return self


def _is_num(v) -> bool:
    try:
        float(v)
        return True
    except (TypeError, ValueError):
        return False


def alarm_id(rule: str, subject: str) -> str:
    return hashlib.sha1(f"{rule}|{subject}".encode()).hexdigest()[:12]


def describe(r: AlarmRule, unit: str | None = None) -> str:
    """The condition in words, e.g. 'temperature > 70 °C for 60 s'."""
    if r.condition == "stale":
        return f"no new value for {r.stale_s} s"
    thr = r.threshold
    if _is_num(thr):
        thr = f"{float(thr):g}"
    s = f"{OPS[r.condition]} {thr}{(' ' + unit) if unit and _is_num(r.threshold) else ''}"
    if r.delay_s:
        s += f" for {r.delay_s} s"
    return s


class Alarms:
    """Rules, live alarm states and history. `evaluate()` runs after each ingestion cycle."""

    def __init__(self, db: DB, catalog: Catalog, aggs, publisher=None):
        self.db, self.catalog, self.aggs, self.publisher = db, catalog, aggs, publisher
        with db.lock:
            for stmt in SCHEMA:
                db.con.execute(stmt).fetchall()
        self._lock = threading.RLock()
        self.state: dict[str, dict] = {r["id"]: json.loads(r["data"]) for r in db.query("SELECT id, data FROM alarm_state")}
        self.pending: dict[str, int] = {}      # condition true, waiting for delay_s
        self.last_eval: dict = {"at": None, "ms": None, "rules": 0, "subjects": 0, "errors": {}}

    # ------------------------------------------------------------------ rules
    def rules(self) -> list[dict]:
        out = []
        for r in self.db.query("SELECT name, definition, owner, created_at, updated_at FROM alarm_rules ORDER BY name"):
            d = json.loads(r["definition"])
            mine = [a for a in self.state.values() if a["rule"] == r["name"]]
            out.append({"name": r["name"], "definition": d, "owner": r["owner"], "created_at": r["created_at"],
                        "updated_at": r["updated_at"], "condition_text": describe(AlarmRule(**d)),
                        "active": sum(a["state"] == "active" for a in mine),
                        "unacked": sum(not a["acked"] for a in mine),
                        "error": self.last_eval["errors"].get(r["name"])})
        return out

    def rule(self, name: str) -> AlarmRule:
        v = self.db.scalar("SELECT definition FROM alarm_rules WHERE name = ?", [name])
        if v is None:
            raise KeyError(name)
        return AlarmRule(**json.loads(v))

    def save_rule(self, r: AlarmRule, owner: str = "user", create: bool = False) -> dict:
        self._validate_target(r)
        exists = self.db.scalar("SELECT count(*) FROM alarm_rules WHERE name = ?", [r.name])
        if create and exists:
            raise ValueError(f"an alarm rule named '{r.name}' already exists")
        now = now_ms()
        if exists:
            self.db.execute("UPDATE alarm_rules SET definition = ?, updated_at = ? WHERE name = ?",
                            [r.model_dump_json(), now, r.name])
            events.add("alarm", f"Alarm rule '{r.name}' updated")
        else:
            self.db.execute("INSERT INTO alarm_rules VALUES (?, ?, ?, ?, ?)", [r.name, r.model_dump_json(), owner, now, now])
            events.add("alarm", f"Alarm rule '{r.name}' created")
        self.evaluate(only=r.name)
        return next(x for x in self.rules() if x["name"] == r.name)

    def delete_rule(self, name: str) -> bool:
        if not self.db.scalar("SELECT count(*) FROM alarm_rules WHERE name = ?", [name]):
            return False
        self.db.execute("DELETE FROM alarm_rules WHERE name = ?", [name])
        with self._lock:
            for aid in [k for k, a in self.state.items() if a["rule"] == name]:
                self._end(aid, "rule deleted")
        events.add("alarm", f"Alarm rule '{name}' deleted")
        return True

    def _validate_target(self, r: AlarmRule):
        if r.target == "aggregation":
            try:
                self.aggs.get(r.aggregation)
            except KeyError as e:
                raise ValueError(f"no aggregation named '{r.aggregation}'") from e

    # ------------------------------------------------------------------ evaluation
    def _signal_values(self, r: AlarmRule) -> list[dict]:
        series = self.catalog.resolve(r.select or "")
        if r.field:
            f = r.field.lower()
            series = [s for s in series if s.field.lower() == f or s.path.endswith("/" + f)]
        if not series:
            return []
        keys = sorted({s.stream_key for s in series})
        rows = self.db.query(f"SELECT stream_key, last_vals FROM ingest_state WHERE stream_key IN ({','.join('?' * len(keys))})", keys)
        last = {x["stream_key"]: json.loads(x["last_vals"]) if x["last_vals"] else {} for x in rows}
        out = []
        for s in series:
            tv = last.get(s.stream_key, {}).get(s.field)
            out.append({"subject": s.path, "kind": "signal", "value": tv[1] if tv else None, "at": tv[0] if tv else None,
                        "unit": s.unit, "dtype": s.dtype, "node_path": s.node_path, "source": s.source})
        return out

    def _aggregation_values(self, r: AlarmRule) -> list[dict]:
        res = self.aggs.results(r.aggregation, last=3)
        rows = res["results"]
        if r.window == "last_complete":
            rows = [x for x in rows if x["complete"]]
        latest: dict[str, dict] = {}
        for x in rows:
            g = x["grp"] or "all"
            if g not in latest or x["window_start"] > latest[g]["window_start"]:
                latest[g] = x
        return [{"subject": g, "kind": "aggregation", "value": x["value"], "at": x["window_end"], "unit": res.get("unit"),
                 "dtype": "number", "label": x["label"], "window_start": x["window_start"], "window_end": x["window_end"]}
                for g, x in sorted(latest.items())]

    def values(self, r: AlarmRule) -> list[dict]:
        return self._signal_values(r) if r.target == "signal" else self._aggregation_values(r)

    @staticmethod
    def check(r: AlarmRule, v: dict, active: bool, now: int) -> bool | None:
        """True: condition holds, False: back to normal, None: no value to judge."""
        if r.condition == "stale":
            return v["at"] is None or now - v["at"] > r.stale_s * 1000
        x = v["value"]
        if x is None:
            return None
        if r.condition in ("eq", "ne"):
            if _is_num(r.threshold) and _is_num(x):
                same = abs(float(x) - float(r.threshold)) < 1e-9
            else:
                same = str(x).strip().lower() == str(r.threshold).strip().lower()
            return same if r.condition == "eq" else not same
        if not _is_num(x):
            return None
        x, t, db = float(x), float(r.threshold), (r.deadband if active else 0.0)
        return {"gt": x > t - db, "ge": x >= t - db, "lt": x < t + db, "le": x <= t + db}[r.condition]

    def preview(self, r: AlarmRule) -> dict:
        """Dry run: what this rule would say right now, without storing anything."""
        self._validate_target(r)
        now = now_ms()
        vals = self.values(r)
        rows = []
        for v in vals:
            c = self.check(r, v, False, now)
            rows.append({**v, "would_fire": bool(c), "judged": c is not None})
        unit = next((v["unit"] for v in vals if v.get("unit")), None)
        return {"subjects": len(rows), "would_fire": sum(x["would_fire"] for x in rows),
                "condition_text": describe(r, unit), "rows": rows[:200]}

    def evaluate(self, only: str | None = None):
        t0, now = now_ms(), now_ms()
        rules = self.db.query("SELECT name, definition FROM alarm_rules" + (" WHERE name = ?" if only else ""),
                              [only] if only else [])
        n_subj = 0
        errors = dict(self.last_eval["errors"]) if only else {}
        with self._lock:
            seen: set[str] = set()
            for row in rules:
                r = AlarmRule(**json.loads(row["definition"]))
                if not r.enabled:
                    for aid in [k for k, a in self.state.items() if a["rule"] == r.name]:
                        self._end(aid, "rule disabled")
                    continue
                try:
                    vals = self.values(r)
                    errors.pop(r.name, None)
                except Exception as e:  # noqa: BLE001
                    errors[r.name] = f"{type(e).__name__}: {e}"
                    seen |= {k for k, a in self.state.items() if a["rule"] == r.name}  # keep them as they are
                    continue
                n_subj += len(vals)
                for v in vals:
                    aid = alarm_id(r.name, v["subject"])
                    seen.add(aid)
                    cur = self.state.get(aid)
                    c = self.check(r, v, bool(cur and cur["state"] == "active"), now)
                    if c is None:
                        continue
                    self._step(r, aid, v, c, now)
            # subjects that disappeared (signal removed from the context, rule narrowed): end their alarms
            names = {x["name"] for x in rules}
            for aid in [k for k, a in self.state.items() if a["rule"] in names and k not in seen]:
                self._end(aid, "no longer watched")
            if not only:
                for aid in [k for k in self.pending if k not in seen]:
                    self.pending.pop(aid, None)
        self.last_eval = {"at": now, "ms": now_ms() - t0, "rules": len(rules) if not only else self.last_eval["rules"],
                          "subjects": n_subj if not only else self.last_eval["subjects"], "errors": errors}

    def _step(self, r: AlarmRule, aid: str, v: dict, cond: bool, now: int):
        cur = self.state.get(aid)
        value = v["value"]
        if cond:
            if cur and cur["state"] == "active":
                cur.update(value=value, value_at=v["at"], severity=r.severity)
                self._save(aid, publish=False)
                return
            since = self.pending.setdefault(aid, now)
            if now - since < r.delay_s * 1000:
                return
            self.pending.pop(aid, None)
            if cur:  # returned to normal but not acknowledged yet: active again
                cur.update(state="active", acked=False, acked_at=None, acked_by=None, value=value, value_at=v["at"],
                           raised_at=now, cleared_at=None, count=cur.get("count", 1) + 1, severity=r.severity,
                           message=self._message(r, v), note=self._note(r, v))
                self._save(aid)
                self._log(aid, "raised", cur)
                return
            a = {"id": aid, "rule": r.name, "title": r.title or r.name, "subject": v["subject"], "kind": v["kind"],
                 "severity": r.severity, "state": "active", "acked": False, "value": value, "value_at": v["at"],
                 "unit": v.get("unit"), "threshold": r.threshold, "condition": r.condition,
                 "condition_text": describe(r, v.get("unit")), "raised_at": now, "condition_since": since,
                 "acked_at": None, "acked_by": None, "cleared_at": None, "count": 1,
                 "message": self._message(r, v), "note": self._note(r, v), "aggregation": r.aggregation,
                 "node_path": v.get("node_path")}
            self.state[aid] = a
            self._save(aid)
            self._log(aid, "raised", a)
        else:
            self.pending.pop(aid, None)
            if not cur or cur["state"] != "active":
                return
            cur.update(value=value, value_at=v["at"])
            if cur["acked"]:
                self._end(aid, "cleared")
            else:
                cur.update(state="returned", cleared_at=now)
                self._save(aid)
                self._log(aid, "returned", cur)

    @staticmethod
    def _note(r: AlarmRule, v: dict) -> str | None:
        """The rule's own message for operators, with its placeholders filled; None when it has none."""
        if not r.message:
            return None
        val = v["value"]
        if _is_num(val):
            val = f"{float(val):.4g}"
        out = r.message
        for k, x in {"subject": v["subject"], "value": val, "unit": v.get("unit") or "", "threshold": r.threshold}.items():
            out = out.replace("{" + k + "}", str(x))
        return out

    @staticmethod
    def _message(r: AlarmRule, v: dict) -> str:
        """Short default text: where, the value and the limit."""
        val = v["value"]
        if _is_num(val):
            val = f"{float(val):.4g}"
        subj = v["subject"]
        short = "/".join(subj.split("/")[-2:]) if v["kind"] == "signal" else subj.split("/")[-1]
        if r.condition == "stale":
            return f"{short}: no new value for more than {r.stale_s} s"
        unit = f" {v['unit']}" if v.get("unit") and _is_num(v["value"]) else ""
        return f"{short}: {val}{unit} (limit {describe(r, v.get('unit'))})"

    # ------------------------------------------------------------------ operator actions
    def acknowledge(self, ids: list[str], by: str = "operator", comment: str = "") -> list[str]:
        done = []
        with self._lock:
            for aid in ids:
                a = self.state.get(aid)
                if not a or a["acked"]:
                    continue
                if a["state"] == "returned":
                    a.update(acked=True, acked_at=now_ms(), acked_by=by)
                    self._log(aid, "acknowledged", a, by=by, comment=comment)
                    self._end(aid, "acknowledged after return to normal", log=False)
                else:
                    a.update(acked=True, acked_at=now_ms(), acked_by=by, ack_comment=comment or None)
                    self._save(aid)
                    self._log(aid, "acknowledged", a, by=by, comment=comment)
                done.append(aid)
        return done

    # ------------------------------------------------------------------ queries
    def active(self, severity: str | None = None, rule: str | None = None, subject: str | None = None,
               unacked: bool = False) -> list[dict]:
        with self._lock:
            items = [dict(a) for a in self.state.values()]
        if severity:
            sev = [s.strip() for s in severity.split(",")]
            items = [a for a in items if a["severity"] in sev]
        if rule:
            items = [a for a in items if a["rule"] == rule]
        if subject:
            p = subject.rstrip("/#").rstrip("/")
            items = [a for a in items if a["subject"] == p or a["subject"].startswith(p + "/")]
        if unacked:
            items = [a for a in items if not a["acked"]]
        items.sort(key=lambda a: (SEVERITIES.index(a["severity"]), a["state"] != "active", -a["raised_at"]))
        return items

    def summary(self) -> dict:
        items = self.active()
        return {"total": len(items), "active": sum(a["state"] == "active" for a in items),
                "unacked": sum(not a["acked"] for a in items),
                "by_severity": {s: sum(a["severity"] == s for a in items) for s in SEVERITIES},
                "rules": self.db.scalar("SELECT count(*) FROM alarm_rules"), "last_eval": self.last_eval}

    def history(self, limit: int = 200, rule: str | None = None, since: int | None = None) -> list[dict]:
        sql, p = ('SELECT ts AS "at", id, rule, subject, event, severity, value, message, actor AS "by" '
                  "FROM alarm_events WHERE 1=1"), []
        if rule:
            sql += " AND rule = ?"
            p.append(rule)
        if since:
            sql += " AND ts >= ?"
            p.append(since)
        sql += " ORDER BY ts DESC LIMIT ?"
        p.append(int(limit))
        return self.db.query(sql, p)

    # ------------------------------------------------------------------ persistence + publishing
    def _save(self, aid: str, publish: bool = True):
        a = self.state[aid]
        self.db.execute("INSERT OR REPLACE INTO alarm_state VALUES (?, ?)", [aid, json.dumps(a)])
        if publish and self.publisher:
            self.publisher.alarm(a)

    def _end(self, aid: str, why: str, log: bool = True):
        a = self.state.pop(aid, None)
        self.pending.pop(aid, None)
        if not a:
            return
        self.db.execute("DELETE FROM alarm_state WHERE id = ?", [aid])
        if log:
            self._log(aid, "normal", {**a, "state": "normal"}, comment=why)
        if self.publisher:
            self.publisher.cleared(a)

    def _log(self, aid: str, event: str, a: dict, by: str | None = None, comment: str = ""):
        v = a.get("value")
        self.db.execute("INSERT INTO alarm_events VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        [now_ms(), aid, a["rule"], a["subject"], event, a["severity"],
                         None if v is None else str(v), comment or a.get("note") or a.get("message"), by])
        if self.publisher:
            self.publisher.event({"event": event, "at": now_ms(), "by": by, "comment": comment or None, **a})
        if event == "raised":
            events.add("alarm", f"{a['title']} ({a['severity']}): {a['message']}")
        n = self.db.scalar("SELECT count(*) FROM alarm_events")
        if n and n > HISTORY_KEEP * 1.2:
            cut = self.db.scalar("SELECT ts FROM alarm_events ORDER BY ts DESC LIMIT 1 OFFSET ?", [HISTORY_KEEP])
            self.db.execute("DELETE FROM alarm_events WHERE ts < ?", [cut])

    def republish(self):
        """After (re)connecting to the broker: every current alarm again, as retained messages."""
        if self.publisher:
            with self._lock:
                for a in self.state.values():
                    self.publisher.alarm(a)

