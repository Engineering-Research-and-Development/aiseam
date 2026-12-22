"""YAML plant model: a hand-written context for small sites or for testing.

Format: levels (top to bottom), optional naming_rule, signal_types (kind, unit, semantics, fields,
categories) and a nested `tree`; a mapping with a `signals` list is an asset, its signals become
leaves. Content can be edited in the GUI or read from a file path (reloaded when it changes).
"""
from __future__ import annotations

import hashlib
import os

import yaml

from aiseam.adapters.base import ConfigField, ContextNode, ContextProvider, ContextSnapshot, slug, timed

EXAMPLE = open(os.path.join(os.path.dirname(__file__), "plant_example.yaml"), encoding="utf-8").read()


class YamlPlantModel(ContextProvider):
    type_id = "yaml"
    label = "YAML plant model"
    description = "A plant tree written by hand (or generated): levels, signal types and assets with their signals."
    standard = "YAML"
    config_fields = [
        ConfigField("content", "YAML content", "text", EXAMPLE, "Used when no file path is set"),
        ConfigField("path", "File path (optional)", default="", description="Read this file instead; reloaded on change"),
    ]

    def _text(self) -> str:
        p = (self.config.get("path") or "").strip()
        if p:
            with open(p, encoding="utf-8") as f:
                return f.read()
        return self.config.get("content") or ""

    def test(self) -> dict:
        def go():
            s = self.snapshot()
            leaves = sum(1 for n in s.nodes if n.is_leaf)
            return f"{len(s.nodes)} nodes · {leaves} signals · levels: {', '.join(s.levels)}"
        return timed(go)

    def snapshot(self, previous_version: str | None = None) -> ContextSnapshot | None:
        text = self._text()
        version = hashlib.sha1(text.encode()).hexdigest()[:12]
        if previous_version == version:
            return None
        doc = yaml.safe_load(text) or {}
        levels = doc.get("levels") or []
        types = doc.get("signal_types") or {}
        nodes: list[ContextNode] = []

        def walk(tree: dict, prefix: list[str]):
            for raw_name, body in (tree or {}).items():
                name = slug(raw_name)
                path = prefix + [name]
                p = "/".join(path)
                if isinstance(body, dict) and "signals" in body:
                    attrs = {k: v for k, v in body.items() if k not in ("signals",) and not isinstance(v, (dict, list))}
                    nodes.append(ContextNode(p, name, levels[len(path) - 1] if len(path) <= len(levels) else "asset", attrs))
                    for sig in body["signals"]:
                        t = types.get(sig, {})
                        meta = {k: t[k] for k in ("unit", "semantics", "fields", "categories") if k in t}
                        nodes.append(ContextNode(f"{p}/{slug(sig)}", slug(sig), t.get("kind", "measurement"),
                                                 {"asset": name, "signal": sig}, meta))
                else:
                    kind = levels[len(path) - 1] if len(path) <= len(levels) else "folder"
                    nodes.append(ContextNode(p, name, kind))
                    walk(body if isinstance(body, dict) else {}, path)

        walk(doc.get("tree") or {}, [])
        return ContextSnapshot(nodes=nodes, levels=levels, naming_rule=doc.get("naming_rule"), version=version,
                               info={"source": self.config.get("path") or "inline"})
