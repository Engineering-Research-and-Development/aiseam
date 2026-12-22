"""The two adapter interfaces.

- ContextProvider : where the plant structure comes from (tree, levels, naming, signal metadata).
- TimeSeriesSource: where the values come from (describe a signal, read a time range, last values).

The engine (catalog, ingestion, aggregations, REST, MCP, GUI) only talks to these interfaces.
A context leaf is bound to a source through *templates*: each source renders its native address
from the leaf variables ({path}, {asset}, {signal}, {level.line}, provider attributes ...). Since
templates only need the path and the names, any context provider works with any source.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from typing import Any, ClassVar, Iterator

SIM_HOST = os.getenv("AISEAM_SIM_HOST", "127.0.0.1")
PG_HOST = os.getenv("AISEAM_PG_HOST", SIM_HOST)


# --------------------------------------------------------------------------- configuration
@dataclass
class ConfigField:
    name: str
    label: str
    type: str = "string"          # string | password | integer | number | boolean | select | json | text
    default: Any = None
    description: str = ""
    options: list | None = None   # for select
    required: bool = False
    show_if: dict | None = None   # shown in the form only when other fields have these values, e.g. {"storage": "s3"}

    def public(self) -> dict:
        return asdict(self)


# --------------------------------------------------------------------------- context model
@dataclass
class ContextNode:
    path: str
    name: str
    kind: str                                   # a level name, or "measurement" / "state" for leaves
    attributes: dict = field(default_factory=dict)
    meta: dict = field(default_factory=dict)    # leaves: fields, unit, semantics, categories
    id: str | None = None

    @property
    def is_leaf(self) -> bool:
        return self.kind in ("measurement", "state")


@dataclass
class ContextSnapshot:
    nodes: list[ContextNode]
    levels: list[str]
    version: str
    naming_rule: str | None = r"^[a-z0-9][a-z0-9-]*$"
    separator: str = "/"
    info: dict = field(default_factory=dict)


# --------------------------------------------------------------------------- templates
_VAR = re.compile(r"\{([A-Za-z0-9_.\-]+)\}")


class MissingVariable(KeyError):
    pass


def render(template: str, variables: dict) -> str:
    def sub(m):
        k = m.group(1)
        if k not in variables or variables[k] in (None, ""):
            raise MissingVariable(k)
        return str(variables[k])
    return _VAR.sub(sub, template)


def address_key(address: dict) -> str:
    return json.dumps(address, sort_keys=True, separators=(",", ":"))


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9-]+", "-", str(s).lower()).strip("-")


# --------------------------------------------------------------------------- probing
_probe = threading.local()


def _on_response(response) -> None:
    _probe.http = (response.status_code, response.reason_phrase, f"{response.request.method} {response.request.url}")


def track_http(*clients) -> None:
    """Remember the status line of the last HTTP response on this thread (used by probe())."""
    for c in clients:
        hooks = {k: list(v) for k, v in c.event_hooks.items()}
        hooks.setdefault("response", []).append(_on_response)
        c.event_hooks = hooks


def error_code(e: Exception) -> tuple[str, str]:
    """A short protocol-level code ('404 Not Found', 'timeout', 'BadNodeIdUnknown') and a detail line."""
    import httpx
    if isinstance(e, httpx.HTTPStatusError):
        r = e.response
        try:
            body = r.json()
            msg = body.get("detail") or body.get("message") or body.get("title") or json.dumps(body)[:200]
        except Exception:  # noqa: BLE001
            m = re.search(r"<Code>(.*?)</Code>.*?<Message>(.*?)</Message>", r.text or "", re.S)   # XML errors (S3)
            msg = f"{m[1]}: {m[2]}" if m else (r.text or "").strip()[:200]
        return f"{r.status_code} {r.reason_phrase}", f"{r.request.method} {r.request.url} → {msg}"
    if isinstance(e, httpx.TimeoutException):
        return "timeout", f"no answer in time ({type(e).__name__})"
    if isinstance(e, httpx.ConnectError):
        return "unreachable", str(e) or "connection refused"
    if isinstance(e, httpx.HTTPError):
        return type(e).__name__, str(e)[:300]
    code = getattr(e, "sqlstate", None)
    return type(e).__name__ + (f" ({code})" if code else ""), str(e)[:300] or type(e).__name__


def timed(fn):
    """Run a test function and report ok/detail/ms."""
    t0 = time.perf_counter()
    try:
        detail = fn()
        return {"ok": True, "detail": detail, "ms": round((time.perf_counter() - t0) * 1000)}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "detail": f"{type(e).__name__}: {e}", "ms": round((time.perf_counter() - t0) * 1000)}


# --------------------------------------------------------------------------- base classes
class Adapter(ABC):
    kind: ClassVar[str] = ""
    type_id: ClassVar[str] = ""
    label: ClassVar[str] = ""
    description: ClassVar[str] = ""
    standard: ClassVar[str] = ""                 # protocol / standard it speaks
    config_fields: ClassVar[list[ConfigField]] = []

    def __init__(self, instance_id: str, config: dict):
        self.id = instance_id
        self.config = {f.name: f.default for f in self.config_fields}
        self.config.update({k: v for k, v in (config or {}).items() if v is not None})

    @classmethod
    def describe_type(cls) -> dict:
        return {"kind": cls.kind, "type": cls.type_id, "label": cls.label, "description": cls.description,
                "standard": cls.standard, "config": [f.public() for f in cls.config_fields],
                "module": cls.__module__}

    def cfg_json(self, name: str, default=None):
        v = self.config.get(name)
        if isinstance(v, str):
            try:
                return json.loads(v) if v.strip() else default
            except ValueError as e:
                raise ValueError(f"config '{name}' is not valid JSON: {e}") from e
        return v if v is not None else default

    @abstractmethod
    def test(self) -> dict:
        """Check connectivity: {"ok": bool, "detail": str, "ms": int}."""

    def close(self) -> None:
        pass


class ContextProvider(Adapter):
    kind = "context"

    @abstractmethod
    def snapshot(self, previous_version: str | None = None) -> ContextSnapshot | None:
        """Return the current tree, or None if it has not changed since previous_version."""


class TimeSeriesSource(Adapter):
    kind = "source"
    ok_code: ClassVar[str] = "OK"      # what a successful call is called in this protocol (HTTP sources report the status line)

    @abstractmethod
    def bind(self, leaf: ContextNode, variables: dict) -> dict | None:
        """Native address of the signal behind this leaf, or None if this source cannot serve it."""

    def describe(self, address: dict) -> dict | None:
        """Optional: {"fields": {name: "NUMBER"|"STRING"}, "unit": str, "semantics": str, "categories": [..]}."""
        return None

    def point(self, address: dict, desc: dict | None = None) -> dict:
        """The bound point in this source's own terms, for people: {"label": one line, "parts": [[name, value]]}.
        Must not call the source (it runs for every leaf on every re-bind)."""
        parts = [[k, v if isinstance(v, str) else json.dumps(v)] for k, v in address.items()]
        return {"label": " · ".join(f"{k} {v}" for k, v in parts), "parts": parts}

    # the keys of this source's native address, with labels, for editing a mapping by hand
    ADDRESS: list[tuple[str, str]] = []

    def rule(self) -> list[dict]:
        """How a context leaf becomes a point here: [{"label", "template", "note"}]. Templates use the leaf
        variables ({path}, {asset}, {signal}, {level.line}, provider attributes...)."""
        return []

    @abstractmethod
    def read(self, address: dict, fields: list[str], t_from: int, t_to: int) -> Iterator[list[dict]]:
        """Pages of records {"timestamp": ms, <field>: value}, ascending, within [t_from, t_to]."""

    def last(self, address: dict, fields: list[str], n: int = 1) -> list[dict]:
        """Last n records (default: read the last hour, then the last 24 h, and keep the tail)."""
        t_to = int(time.time() * 1000)
        out: list[dict] = []
        for span in (3_600_000, 86_400_000):
            out = []
            for page in self.read(address, fields, t_to - span, t_to):
                out.extend(page)
            if len(out) >= n:
                break
        return out[-n:]

    def probe(self, address: dict, fields: list[str]) -> dict:
        """Ask the source for the last value of one bound signal and report how it answered.

        state: ok (answered with a value) | empty (answered, no values) | error (failed);
        code: the protocol's own answer ('200 OK', '404 Not Found', 'Good', 'timeout', ...)."""
        _probe.http = None
        t0 = time.perf_counter()
        try:
            rows = self.last(address, fields, 1)
            ms = round((time.perf_counter() - t0) * 1000, 1)
            http = getattr(_probe, "http", None)
            res = {"code": f"{http[0]} {http[1]}" if http else self.ok_code, "ms": ms,
                   "request": http[2] if http else None}
            if not rows:
                return {**res, "state": "empty", "detail": "the source answered but holds no values for this signal"}
            r = rows[-1]
            return {**res, "state": "ok", "last_ts": r.get("timestamp"), "value": {f: r.get(f) for f in fields}}
        except Exception as e:  # noqa: BLE001
            code, detail = error_code(e)
            http = getattr(_probe, "http", None)
            return {"state": "error", "code": code, "detail": detail, "ms": round((time.perf_counter() - t0) * 1000, 1),
                    "request": http[2] if http else None}

    def read_many(self, requests: list[tuple[str, dict, list[str], int]], t_to: int) -> Iterator[tuple[str, list[dict]]]:
        """Batch read: requests are (key, address, fields, t_from). Log-style sources override this."""
        for key, address, fields, t_from in requests:
            for page in self.read(address, fields, t_from, t_to):
                yield key, page

