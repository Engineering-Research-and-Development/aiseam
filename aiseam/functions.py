"""Catalogue of aggregation functions (extensible at runtime).

Three extension levels:
1. a new aggregation using existing functions -> data only, no deploy;
2. a new formula combining aggregations       -> "derived" aggregation (expressions.py);
3. a new base function                        -> plugin in aiseam/plugins/*.py,
   reloaded with POST /api/v1/functions/reload without restarting the service.

Every function is an SQL expression over the one-minute partials (alias `p`), so it works
the same way on one series or on a group of series, over any window.
"""
from __future__ import annotations

import importlib.util
import os
import re
import threading
from dataclasses import asdict, dataclass, field

PLUGIN_DIR = os.getenv("AISEAM_PLUGINS", os.path.join(os.path.dirname(__file__), "plugins"))


@dataclass
class AggFunction:
    name: str
    label: str
    description: str
    source: str                      # "num" (numeric partials) | "state" (state partials)
    expr: str                        # SQL over columns of p; parameters are written {name}
    params: dict = field(default_factory=dict)   # {name: {"type": "string", "description": ..., "required": bool}}
    requires_semantics: str | None = None        # e.g. "counter"
    unit: str = "same"               # same | none | count | percent | s
    plugin: str | None = None

    def public(self) -> dict:
        d = asdict(self)
        d["kind"] = "plugin" if self.plugin else "builtin"
        return d


BUILTINS = [
    AggFunction("count", "Sample count", "Number of samples received.", "num", "sum(p.n)", unit="count"),
    AggFunction("sum", "Sum", "Sum of the sampled values.", "num", "sum(p.s)"),
    AggFunction("avg", "Average", "Arithmetic mean of the samples.", "num", "sum(p.s) / nullif(sum(p.n), 0)"),
    AggFunction("min", "Minimum", "Minimum value.", "num", "min(p.mn)"),
    AggFunction("max", "Maximum", "Maximum value.", "num", "max(p.mx)"),
    AggFunction("stddev", "Standard deviation", "Standard deviation (population).", "num",
                "sqrt(greatest(sum(p.ss) / nullif(sum(p.n), 0) - power(sum(p.s) / nullif(sum(p.n), 0), 2), 0))"),
    AggFunction("twa", "Time-weighted average",
                "Average that weighs each value by how long it lasted (robust to irregular sampling).",
                "num", "sum(p.tw_area) / nullif(sum(p.tw_dur), 0)"),
    AggFunction("first", "First value", "First value in the window.", "num", "arg_min(p.first_v, p.first_ts)"),
    AggFunction("last", "Last value", "Last value in the window.", "num", "arg_max(p.last_v, p.last_ts)"),
    AggFunction("delta", "Counter increase",
                "How much a cumulative counter grew (handles resets). Needs 'counter' semantics in the context.",
                "num", "sum(p.inc)", requires_semantics="counter"),
    AggFunction("duration_in", "Time in state", "Seconds spent in the given state.", "state",
                "sum(CASE WHEN p.state = {state} THEN p.dur ELSE 0 END) / 1000.0",
                params={"state": {"type": "string", "description": "State to measure", "required": True}}, unit="s"),
    AggFunction("ratio_in", "Share in state", "Percentage of time spent in the given state.", "state",
                "100.0 * sum(CASE WHEN p.state = {state} THEN p.dur ELSE 0 END) / nullif(sum(p.dur), 0)",
                params={"state": {"type": "string", "description": "State to measure", "required": True}},
                unit="percent"),
    AggFunction("transitions", "Transitions", "Number of state changes (into the given state, if any).",
                "state", "sum(CASE WHEN {state} IS NULL OR p.state = {state} THEN p.n ELSE 0 END)",
                params={"state": {"type": "string", "description": "Target state (optional)", "required": False}},
                unit="count"),
]


class FunctionRegistry:
    def __init__(self):
        self._lock = threading.Lock()
        self._fns: dict[str, AggFunction] = {f.name: f for f in BUILTINS}
        self.errors: list[str] = []
        self.load_plugins()

    def register(self, fn: AggFunction):
        if not re.match(r"^[a-z][a-z0-9_]{1,30}$", fn.name):
            raise ValueError(f"invalid function name: {fn.name}")
        with self._lock:
            self._fns[fn.name] = fn

    def load_plugins(self) -> dict:
        """(Re)load all plugins: new functions show up at once in the API, GUI and MCP."""
        with self._lock:
            self._fns = {k: v for k, v in self._fns.items() if not v.plugin}
        self.errors = []
        loaded = []
        if os.path.isdir(PLUGIN_DIR):
            for fname in sorted(os.listdir(PLUGIN_DIR)):
                if not fname.endswith(".py") or fname.startswith("_"):
                    continue
                path = os.path.join(PLUGIN_DIR, fname)
                try:
                    spec = importlib.util.spec_from_file_location(f"aiseam_plugin_{fname[:-3]}", path)
                    mod = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(mod)
                    for fn in getattr(mod, "FUNCTIONS", []):
                        fn.plugin = fname
                        self.register(fn)
                        loaded.append(fn.name)
                except Exception as e:  # noqa: BLE001
                    self.errors.append(f"{fname}: {e}")
        return {"loaded": loaded, "errors": self.errors}

    def get(self, name: str) -> AggFunction:
        with self._lock:
            if name not in self._fns:
                raise KeyError(f"unknown function: {name}. Available: {', '.join(sorted(self._fns))}")
            return self._fns[name]

    def list(self) -> list[AggFunction]:
        with self._lock:
            return sorted(self._fns.values(), key=lambda f: (f.plugin is not None, f.source, f.name))


def sql_literal(v) -> str:
    if v is None:
        return "NULL"
    if isinstance(v, (int, float)):
        return repr(v)
    return "'" + str(v).replace("'", "''") + "'"


def render_expr(fn: AggFunction, params: dict) -> str:
    expr = fn.expr
    for pname, spec in fn.params.items():
        val = (params or {}).get(pname)
        if val is None and spec.get("required"):
            raise ValueError(f"function {fn.name} needs the parameter '{pname}'")
        expr = expr.replace("{" + pname + "}", sql_literal(val))
    return expr


registry = FunctionRegistry()
