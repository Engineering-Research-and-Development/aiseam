"""Catalog: context tree + bound time series, built automatically.

1. Every enabled ContextProvider returns a snapshot (levels, naming rule, nodes, leaf metadata).
2. Every leaf is bound to the first enabled TimeSeriesSource (in priority order) that can render
   a native address for it from the leaf variables. A provider may hint a preferred source type.
3. The source describes the signal (fields, unit); context metadata wins where both exist.
4. One series per field: single-field signals keep the leaf path, multi-field signals get one
   extra segment per field, normalized with the context naming rule (acc_x -> acc-x).
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from dataclasses import asdict, dataclass, field

from aiseam.adapters.base import error_code, ContextNode, ContextSnapshot, address_key, slug
from aiseam.adapters.instances import Instances


@dataclass
class Series:
    key: str
    path: str
    node_id: str | None
    node_path: str
    context_id: str
    source_id: str
    source_type: str
    address: dict
    source: str                     # display name of the source instance
    stream_key: str
    field: str
    kind: str                       # measurement | state
    dtype: str                      # number | category
    unit: str | None = None
    semantics: str | None = None    # counter | gauge | state | None
    categories: list | None = None
    levels: list = field(default_factory=list)
    attributes: dict = field(default_factory=dict)
    point: dict = field(default_factory=dict)       # the bound point in the source's own terms
    manual: bool = False                             # bound by a manual mapping, not by the source's rule

    def public(self) -> dict:
        d = asdict(self)
        d.pop("key")
        d.pop("stream_key")
        return d


@dataclass
class Snapshot:
    version: int = 0
    schema: dict = field(default_factory=dict)
    nodes: list[dict] = field(default_factory=list)
    by_path: dict[str, dict] = field(default_factory=dict)
    children: dict[str, list[str]] = field(default_factory=dict)
    series: list[Series] = field(default_factory=list)
    series_by_path: dict[str, Series] = field(default_factory=dict)
    series_by_key: dict[str, Series] = field(default_factory=dict)
    unbound: list[dict] = field(default_factory=list)
    binding: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


def match_selector(selector: str, path: str) -> bool:
    """Wildcard match: '+' one segment, '#' all remaining segments."""
    sel = selector.strip("/").split("/")
    parts = path.split("/")
    for i, s in enumerate(sel):
        if s == "#":
            return True
        if i >= len(parts):
            return False
        if s != "+" and s != parts[i]:
            return False
    return len(sel) == len(parts)


def _pick(value, field: str, single: bool):
    """A metadata value may be global or per field ({"kwh": "counter"})."""
    if isinstance(value, dict):
        if field in value:
            return value[field]
        return next(iter(value.values())) if single and len(value) == 1 else None
    return value


def leaf_variables(node: ContextNode, levels: list[str]) -> dict:
    """Template variables available to sources when binding a leaf."""
    parts = node.path.split("/")
    v: dict = {"path": node.path, "name": node.name, "parent": "/".join(parts[:-1])}
    for i, lvl in enumerate(levels):
        if i < len(parts) - 1:
            v[f"level.{lvl}"] = parts[i]
    depth = min(len(levels), len(parts) - 1)
    v["asset_path"] = "/".join(parts[:depth]) if depth else v["parent"]
    v["asset"] = parts[depth - 1] if depth else parts[-2] if len(parts) > 1 else node.name
    v["signal"] = node.name
    v.update({k: val for k, val in node.attributes.items() if val not in (None, "")})
    return v


def _point(src, address: dict, desc: dict) -> dict:
    try:
        return src.point(address, desc)
    except Exception:  # noqa: BLE001 - a label must never break binding
        return {"label": json.dumps(address), "parts": [[k, str(v)] for k, v in address.items()]}


class Catalog:
    def __init__(self):
        self.snap = Snapshot()
        self._ctx: dict[str, ContextSnapshot] = {}
        self._ctx_names: dict[str, str] = {}
        self._inst_version = -1
        self._describe_cache: dict[tuple[str, str], dict | None] = {}
        self._lock = threading.Lock()
        self.errors: dict[str, str] = {}
        self._retry_at: float | None = None   # leaves left unbound by a source error are retried after a while
        # manual mappings, by leaf path: {"source_id", "source_type", "address" (or None: the source's own rule)}
        self.overrides: dict[str, dict] = {}

    def invalidate(self):
        """Re-bind everything on the next refresh (e.g. after a manual mapping changed)."""
        self._inst_version = -1

    # ------------------------------------------------------------------ refresh
    def refresh(self, instances: Instances, force: bool = False) -> dict | None:
        contexts = instances.enabled("context")
        sources = instances.enabled("source")
        changed = force or instances.version != self._inst_version
        if changed:
            self._describe_cache.clear()
        retry = not changed and self._retry_at is not None and time.time() >= self._retry_at
        snaps: dict[str, ContextSnapshot] = {}
        self.errors = {}
        for c in contexts:
            prev = None if changed or c.id not in self._ctx else self._ctx[c.id].version
            try:
                s = c.snapshot(prev)
            except Exception as e:  # noqa: BLE001
                self.errors[c.id] = f"{type(e).__name__}: {e}"
                s = None
                if c.id not in self._ctx:
                    continue
            if s is None:
                if c.id in self._ctx:
                    snaps[c.id] = self._ctx[c.id]
                continue
            snaps[c.id] = s
            changed = True
        if set(snaps) != set(self._ctx):
            changed = True
        if not changed and not retry:
            return None
        self._ctx = snaps
        self._ctx_names = {i["id"]: i["name"] for i in instances.list()}
        self._inst_version = instances.version
        return self._build(contexts, sources, retry_only=not changed)

    def _build(self, contexts, sources, retry_only: bool = False) -> dict | None:
        new = Snapshot(version=self.snap.version + 1)
        ctx_order = [c.id for c in contexts if c.id in self._ctx]
        levels_all: list[str] = []
        for cid in ctx_order:
            snap = self._ctx[cid]
            for lvl in snap.levels:
                if lvl not in levels_all:
                    levels_all.append(lvl)
            rule = re.compile(snap.naming_rule) if snap.naming_rule else None
            for n in snap.nodes:
                if n.path in new.by_path:
                    if new.by_path[n.path]["context"] != cid:
                        new.warnings.append(f"{n.path}: defined by several context providers, keeping the first")
                    continue
                if rule and not all(rule.match(p) for p in n.path.split("/")):
                    new.warnings.append(f"{n.path}: does not follow the naming rule of {self._ctx_names.get(cid, cid)}")
                new.by_path[n.path] = {"id": n.id, "path": n.path, "name": n.name, "kind": n.kind,
                                       "attributes": n.attributes, "meta": n.meta, "context": cid,
                                       "levels": snap.levels, "_node": n}
        # structural parents may be implicit (a provider may list only the leaves): create them
        for p in list(new.by_path):
            parts = p.split("/")
            for i in range(1, len(parts)):
                q = "/".join(parts[:i])
                if q not in new.by_path:
                    d = new.by_path[p]
                    lv = d["levels"]
                    new.by_path[q] = {"id": None, "path": q, "name": parts[i - 1],
                                      "kind": lv[i - 1] if i - 1 < len(lv) else "folder", "attributes": {}, "meta": {},
                                      "context": d["context"], "levels": lv,
                                      "_node": ContextNode(q, parts[i - 1], lv[i - 1] if i - 1 < len(lv) else "folder")}
        for p in new.by_path:
            if "/" in p:
                new.children.setdefault(p.rsplit("/", 1)[0], []).append(p)
        bound_count = {s.id: 0 for s in sources}
        hint_missed = 0       # leaves whose hinted source is enabled but did not take them (yet)
        for p, d in sorted(new.by_path.items()):
            n: ContextNode = d["_node"]
            if not n.is_leaf:
                continue
            variables = leaf_variables(n, d["levels"])
            hint = n.attributes.get("source_hint")
            ordered = sorted(sources, key=lambda s: 0 if hint and s.type_id == hint else 1)
            chosen, address, failure = None, None, None
            ov = self.overrides.get(p)
            if ov:
                # manual mapping: this source only (same id, else same type), and this address if one is given
                src = next((x for x in sources if x.id == ov.get("source_id")), None) \
                    or next((x for x in sources if x.type_id == ov.get("source_type")), None)
                if src is None:
                    new.unbound.append({"path": p, "context": d["context"], "source": None, "manual": True,
                                        "code": "manual: source off",
                                        "reason": f"the manual mapping points to a source that is not enabled ({ov.get('source_type')})"})
                    continue
                ordered = [src]
                if ov.get("address"):
                    chosen, address = src, dict(ov["address"])
            for src in ([] if chosen else ordered):
                try:
                    address = src.bind(n, variables)
                except Exception as e:  # noqa: BLE001
                    code, detail = error_code(e)
                    new.warnings.append(f"{p}: binding failed on {self._ctx_names.get(src.id, src.id)}: {code} {detail}")
                    failure = failure or {"source": src.id, "code": code, "reason": f"binding failed on {self._ctx_names.get(src.id, src.id)}: {detail}"}
                    address = None
                if address:
                    chosen = src
                    break
            if not ov and chosen and hint and chosen.type_id != hint and any(x.type_id == hint for x in sources):
                hint_missed += 1
                wanted = next((self._ctx_names.get(x.id, x.id) for x in sources if x.type_id == hint), hint)
                new.warnings.append(f"{p}: the context says its history is kept in {wanted}, which did not serve it now; "
                                    f"bound to {self._ctx_names.get(chosen.id, chosen.id)} instead")
            if not chosen:
                new.unbound.append({"path": p, "context": d["context"], **({"manual": True} if ov else {}), **(failure or {
                    "source": ordered[0].id if ov else None, "code": "no match" if sources else "no source",
                    "reason": "no enabled source has a signal for this leaf" if sources else "no source enabled"})})
                continue
            akey = address_key(address)
            ck = (chosen.id, akey)
            failure = None
            if ck not in self._describe_cache:
                try:
                    self._describe_cache[ck] = chosen.describe(address)
                except Exception as e:  # noqa: BLE001  (not cached: retried on the next build)
                    code, detail = error_code(e)
                    new.warnings.append(f"{p}: describe failed on {chosen.id}: {code} {detail}")
                    failure = {"code": code, "reason": f"{self._ctx_names.get(chosen.id, chosen.id)} does not know this signal: {detail}"}
            desc = self._describe_cache.get(ck) or {}
            meta = n.meta or {}
            point = _point(chosen, address, desc)
            fields = desc.get("fields") or meta.get("fields")
            if not fields:
                new.unbound.append({"path": p, "context": d["context"], "source": chosen.id, "address": address, "point": point,
                                    **({"manual": True} if ov else {}), **(failure or {"code": "no fields", "reason": f"{self._ctx_names.get(chosen.id, chosen.id)}: signal found but its fields are unknown"})})
                continue
            bound_count[chosen.id] += 1
            single = len(fields) == 1
            cats = meta.get("categories") or desc.get("categories")
            stream_key = f"{chosen.id}|{akey}"
            for fname, ftype in fields.items():
                spath = p if len(fields) == 1 else f"{p}/{slug(fname)}"
                # context first, then source; per-field dicts may use another field name than the source
                fsem = _pick(meta.get("semantics"), fname, single) or _pick(desc.get("semantics"), fname, single)
                unit = _pick(meta.get("unit"), fname, single) or _pick(desc.get("unit"), fname, single)
                dtype = "number" if str(ftype).upper() in ("NUMBER", "DOUBLE", "FLOAT", "INTEGER", "INT") else "category"
                s = Series(key=f"{stream_key}|{fname}", path=spath, node_id=d["id"], node_path=p, context_id=d["context"],
                           source_id=chosen.id, source_type=chosen.type_id, address=address,
                           source=self._ctx_names.get(chosen.id, chosen.id), stream_key=stream_key,
                           field=fname, kind=n.kind, dtype=dtype, unit=unit, semantics=fsem,
                           categories=list(cats) if cats else None, levels=d["levels"],
                           attributes={k: v for k, v in n.attributes.items() if k != "source_hint"}, point=point,
                           manual=bool(ov))
                new.series.append(s)
                new.series_by_path[s.path] = s
                new.series_by_key[s.key] = s
        # retry while a source failed, or a hinted source did not take its leaves (e.g. still starting up)
        failed = any(u.get("source") for u in new.unbound) or hint_missed > 0
        self._retry_at = (time.time() + (60 if any(u.get("source") for u in new.unbound) else 20)) if failed else None
        old = self.snap
        if retry_only and set(new.series_by_key) == set(old.series_by_key) \
                and [(u["path"], u.get("code")) for u in new.unbound] == [(u["path"], u.get("code")) for u in old.unbound]:
            return None   # retried, nothing changed
        for d in new.by_path.values():
            d.pop("_node", None)
        new.nodes = sorted(new.by_path.values(), key=lambda x: x["path"])
        first = self._ctx[ctx_order[0]] if ctx_order else None
        new.schema = {
            "levels": levels_all, "separator": "/", "namingRule": first.naming_rule if first else None,
            "wildcards": {"single": "+", "multi": "#"},
            "contexts": [{"id": cid, "name": self._ctx_names.get(cid, cid), "version": self._ctx[cid].version,
                          "levels": self._ctx[cid].levels, "nodes": len(self._ctx[cid].nodes),
                          "info": self._ctx[cid].info} for cid in ctx_order],
            "version": hashlib.sha1("|".join(f"{cid}:{self._ctx[cid].version}" for cid in ctx_order).encode()).hexdigest()[:8],
        }
        new.binding = {"leaves": sum(1 for d in new.nodes if d["kind"] in ("measurement", "state")),
                       "bound": sum(bound_count.values()), "per_source": bound_count, "unbound": len(new.unbound)}
        with self._lock:
            self.snap = new
        added, removed = set(new.series_by_key) - set(old.series_by_key), set(old.series_by_key) - set(new.series_by_key)
        return {"version": new.version, "added": sorted(added), "removed": sorted(removed),
                "changed_series": [new.series_by_key[k] for k in added] + [old.series_by_key[k] for k in removed],
                "nodes": len(new.nodes), "series": len(new.series), "warnings": new.warnings,
                "unbound": len(new.unbound), "errors": dict(self.errors)}

    # ------------------------------------------------------------------ queries
    @property
    def levels(self) -> list[str]:
        return self.snap.schema.get("levels", [])

    @staticmethod
    def matches(selector: str, x: Series) -> bool:
        selector = (selector or "").strip().strip("/")
        if not selector:
            return False
        if "+" in selector or "#" in selector:
            # a selector may point at the series or at its context node (multi-field nodes hold several series)
            return match_selector(selector, x.path) or match_selector(selector, x.node_path)
        return x.path == selector or x.path.startswith(selector + "/")

    def resolve(self, selector: str) -> list[Series]:
        s = self.snap
        sel = (selector or "").strip().strip("/")
        if sel in s.series_by_path:
            return [s.series_by_path[sel]]
        return [x for x in s.series if self.matches(sel, x)]

    def group_key(self, series: Series, group_by: str) -> str:
        if not group_by or group_by == "none":
            return "*"
        if group_by == "series":
            return series.path
        levels = series.levels or self.levels
        if group_by in levels:
            return "/".join(series.path.split("/")[:levels.index(group_by) + 1])
        if group_by in self.levels:
            return "/".join(series.path.split("/")[:self.levels.index(group_by) + 1])
        raise ValueError(f"unknown group_by: {group_by}")

    def browse(self, path: str = "", depth: int = 1) -> dict:
        s = self.snap
        path = path.strip("/")

        def series_under(p):
            return sum(1 for x in s.series if x.path == p or x.path.startswith(p + "/"))

        def build(p, d):
            n = s.by_path.get(p, {"path": p, "name": p.rsplit("/", 1)[-1], "kind": "?"})
            item = {k: n.get(k) for k in ("id", "path", "name", "kind", "attributes", "meta", "context")}
            item["series"] = series_under(p)
            if n.get("kind") in ("measurement", "state"):
                item["fields"] = [x.public() for x in s.series if x.node_path == p]
                ub = next((u for u in s.unbound if u["path"] == p), None)
                if ub:
                    item["unbound"] = ub["reason"]
            kids = sorted(s.children.get(p, []))
            item["childCount"] = len(kids)
            if d > 0:
                item["children"] = [build(c, d - 1) for c in kids]
            return item

        if not path:
            roots = sorted(p for p in s.by_path if "/" not in p)
            return {"path": "", "name": "(root)", "kind": "root", "series": len(s.series),
                    "childCount": len(roots), "children": [build(r, depth - 1) for r in roots]}
        if path not in s.by_path:
            raise KeyError(path)
        return build(path, depth)

    def search(self, q: str, kind: str | None = None, limit: int = 20) -> list[dict]:
        terms = [t for t in re.split(r"[\s/]+", (q or "").lower()) if t]
        out = []
        for x in self.snap.series:
            if kind and x.kind != kind:
                continue
            hay = f"{x.path} {x.unit or ''} {x.semantics or ''} {x.source_type}".lower()
            if terms and all(t in hay for t in terms):
                out.append(x)
        out.sort(key=lambda p: p.path)
        return [x.public() for x in out[:limit]]
