"""Safe expression language for derived aggregations.

Example: availability = running / (running + idle + fault) * 100
Allowed: numbers, input names, + - * / ** %, parentheses, min, max, abs, round, if_null.
No attributes, indexing or arbitrary calls: the AST is evaluated by hand.
"""
from __future__ import annotations

import ast
import math
import operator

_BIN = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
        ast.Div: operator.truediv, ast.Pow: operator.pow, ast.Mod: operator.mod}
_UN = {ast.USub: operator.neg, ast.UAdd: operator.pos}
_FUN = {"min": min, "max": max, "abs": abs, "round": round,
        "if_null": lambda v, d: d if v is None else v}


def parse(expr: str) -> set[str]:
    """Validate the expression and return the names it uses."""
    tree = ast.parse(expr, mode="eval")
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            if node.id not in _FUN:
                names.add(node.id)
        elif isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.func.id not in _FUN:
                raise ValueError("allowed functions: " + ", ".join(_FUN))
        elif isinstance(node, (ast.Expression, ast.BinOp, ast.UnaryOp, ast.Constant, ast.Load,
                               *_BIN.keys(), *_UN.keys())):
            if isinstance(node, ast.Constant) and not isinstance(node.value, (int, float)):
                raise ValueError("only numeric constants are allowed")
        else:
            raise ValueError(f"construct not allowed: {type(node).__name__}")
    return names


def evaluate(expr: str, values: dict[str, float | None]) -> float | None:
    tree = ast.parse(expr, mode="eval")

    def ev(n):
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant):
            return n.value
        if isinstance(n, ast.Name):
            return values.get(n.id)
        if isinstance(n, ast.UnaryOp):
            v = ev(n.operand)
            return None if v is None else _UN[type(n.op)](v)
        if isinstance(n, ast.BinOp):
            a, b = ev(n.left), ev(n.right)
            if a is None or b is None:
                return None
            try:
                return _BIN[type(n.op)](a, b)
            except ZeroDivisionError:
                return None
        if isinstance(n, ast.Call):
            args = [ev(a) for a in n.args]
            if n.func.id != "if_null" and any(a is None for a in args):
                return None
            return _FUN[n.func.id](*args)
        raise ValueError(type(n).__name__)

    v = ev(tree)
    if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
        return None
    return v
