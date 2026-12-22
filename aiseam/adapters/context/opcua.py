"""OPC UA address space as context.

Browses Objects (optionally from a root browse path) in the configured namespace. Nodes at the
first len(levels) depths are structural levels; below them each Variable is a single-field
signal and each Object with Variables is a multi-field signal. Units come from the
EngineeringUnits property; SignalKind / SignalType / Categories properties are used if present.
"""
from __future__ import annotations

import hashlib
import json

from asyncua import ua

from aiseam.adapters.base import SIM_HOST, ConfigField, ContextNode, ContextProvider, ContextSnapshot, slug, timed
from aiseam.adapters.opcua_common import OpcUaConnection, components, dtype_of, properties


class OpcUaAddressSpace(ContextProvider):
    type_id = "opcua"
    label = "OPC UA address space"
    description = "Plant structure browsed from an OPC UA server's address space (objects, variables, units)."
    standard = "OPC UA (IEC 62541)"
    config_fields = [
        ConfigField("endpoint", "Endpoint", default=f"opc.tcp://{SIM_HOST}:4840/aiseam/", required=True),
        ConfigField("namespace_uri", "Namespace URI", default="urn:demo:plant", description="Only nodes in this namespace"),
        ConfigField("root_path", "Root browse path", default="", description="e.g. 2:Plant/2:demo; empty = Objects"),
        ConfigField("levels", "Levels (JSON)", "json", '["enterprise", "site", "area", "line", "cell", "asset"]'),
        ConfigField("username", "Username", default=""),
        ConfigField("password", "Password", "password", ""),
    ]

    def __init__(self, instance_id, config):
        super().__init__(instance_id, config)
        self.conn = OpcUaConnection(self.config["endpoint"], self.config.get("username", ""), self.config.get("password", ""))

    def close(self):
        self.conn.close()

    def test(self) -> dict:
        def go():
            def f(c):
                ns = c.get_namespace_index(self.config["namespace_uri"]) if self.config.get("namespace_uri") else None
                return f"connected · namespace index {ns}"
            return self.conn.call(f)
        return timed(go)

    def _browse(self, c) -> list[ContextNode]:
        levels = self.cfg_json("levels", [])
        ns = c.get_namespace_index(self.config["namespace_uri"]) if self.config.get("namespace_uri") else None
        root = c.nodes.objects
        if self.config.get("root_path"):
            root = root.get_child(self.config["root_path"].split("/"))
        nodes: list[ContextNode] = []

        def leaf(ref, path, asset):
            node = c.get_node(ref.NodeId)
            name = slug(ref.BrowseName.Name)
            props = properties(node)
            if ref.NodeClass == ua.NodeClass.Variable:
                fields = {ref.BrowseName.Name: dtype_of(node)}
                unit = props.get("EngineeringUnits")
            else:
                fields, unit = {}, None
                for ch in components(node):
                    if ch.NodeClass == ua.NodeClass.Variable:
                        cn = c.get_node(ch.NodeId)
                        fields[ch.BrowseName.Name] = dtype_of(cn)
                        unit = unit or properties(cn).get("EngineeringUnits")
                if not fields:
                    return
            cats = props.get("Categories")
            meta = {"fields": fields, "unit": unit, "semantics": props.get("SignalKind"),
                    "categories": cats.split(",") if isinstance(cats, str) and cats else None}
            kind = props.get("SignalType") or ("state" if all(t == "STRING" for t in fields.values()) else "measurement")
            nodes.append(ContextNode(f"{path}/{name}", name, kind,
                                     {"asset": asset, "signal": name, "opcua.nodeId": ref.NodeId.to_string()},
                                     {k: v for k, v in meta.items() if v}))

        def walk(node, path: list[str], depth: int):
            for ref in components(node):
                if ns is not None and ref.NodeId.NamespaceIndex != ns:
                    continue
                name = slug(ref.BrowseName.Name)
                if depth < len(levels):
                    if ref.NodeClass != ua.NodeClass.Object:
                        continue
                    p = path + [name]
                    nodes.append(ContextNode("/".join(p), name, levels[depth], {"opcua.nodeId": ref.NodeId.to_string()}))
                    walk(c.get_node(ref.NodeId), p, depth + 1)
                else:
                    leaf(ref, "/".join(path), path[-1] if path else "")

        walk(root, [], 0)
        return nodes

    def snapshot(self, previous_version: str | None = None) -> ContextSnapshot | None:
        nodes = self.conn.call(self._browse)
        version = hashlib.sha1(json.dumps([(n.path, n.kind, n.meta) for n in nodes], default=str).encode()).hexdigest()[:12]
        if previous_version == version:
            return None
        return ContextSnapshot(nodes=nodes, levels=self.cfg_json("levels", []), version=version,
                               info={"endpoint": self.config["endpoint"]})
