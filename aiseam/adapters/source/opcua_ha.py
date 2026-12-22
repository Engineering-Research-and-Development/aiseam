"""OPC UA Historical Access (HistoryRead, raw values).

Binding: the leaf's own NodeId when the context is OPC UA, otherwise a NodeId template rendered
from the leaf variables (default ns=<index of namespace_uri>;s={path}). A Variable is a
single-field signal; an Object with Variables is a multi-field signal (one HistoryRead per field).
"""
from __future__ import annotations

import threading
from datetime import datetime, timezone
from typing import Iterator

from asyncua import ua

from aiseam.adapters.base import SIM_HOST, ConfigField, ContextNode, MissingVariable, TimeSeriesSource, render, timed
from aiseam.adapters.opcua_common import OpcUaConnection, components, dtype_of, properties


def _dt(ms: int) -> datetime:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc)


def _ms(dt: datetime) -> int:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp() * 1000)


class OpcUaHistoricalAccess(TimeSeriesSource):
    type_id = "opcua-ha"
    label = "OPC UA Historical Access"
    description = "Raw history through OPC UA HistoryRead; works with any HA-capable server or historian gateway."
    standard = "OPC UA Part 11 (Historical Access)"
    ok_code = "Good"
    config_fields = [
        ConfigField("endpoint", "Endpoint", default=f"opc.tcp://{SIM_HOST}:4840/aiseam/", required=True),
        ConfigField("namespace_uri", "Namespace URI", default="urn:demo:plant", description="Resolves {ns} in the template"),
        ConfigField("nodeid_template", "NodeId template", default="ns={ns};s={path}",
                    description="Used when the leaf has no opcua.nodeId; variables: {path}, {asset}, {signal}, {level.line}…"),
        ConfigField("max_values", "Values per HistoryRead call", "integer", 10000),
        ConfigField("username", "Username", default=""),
        ConfigField("password", "Password", "password", ""),
    ]

    def __init__(self, instance_id, config):
        super().__init__(instance_id, config)
        self.conn = OpcUaConnection(self.config["endpoint"], self.config.get("username", ""), self.config.get("password", ""))
        self._ns: int | None = None
        self._fields: dict[str, dict[str, str]] = {}   # nodeId -> {field: field nodeId}
        self._lock = threading.Lock()

    def close(self):
        self.conn.close()

    def test(self) -> dict:
        return timed(lambda: self.conn.call(lambda c: f"connected · {len(c.get_namespace_array())} namespaces"))

    def _ns_index(self, c) -> int:
        if self._ns is None:
            self._ns = c.get_namespace_index(self.config["namespace_uri"]) if self.config.get("namespace_uri") else 2
        return self._ns

    def point(self, address: dict, desc: dict | None = None) -> dict:
        return {"label": address["nodeId"], "parts": [["NodeId", address["nodeId"]], ["endpoint", self.config["endpoint"]]]}

    ADDRESS = [("nodeId", "NodeId")]

    def rule(self) -> list[dict]:
        return [{"label": "NodeId", "template": self.config["nodeid_template"],
                 "note": "or {opcua.nodeId} when the context gives it; {ns} = index of " + self.config["namespace_uri"]}]

    def bind(self, leaf: ContextNode, variables: dict) -> dict | None:
        def f(c):
            nid = variables.get("opcua.nodeId")
            if not nid:
                try:
                    nid = render(self.config["nodeid_template"], {**variables, "ns": self._ns_index(c)})
                except MissingVariable:
                    return None
            try:
                cls = c.get_node(nid).read_node_class()
            except Exception:  # noqa: BLE001 - BadNodeIdUnknown and friends: not served here
                return None
            return {"nodeId": nid} if cls in (ua.NodeClass.Variable, ua.NodeClass.Object) else None
        return self.conn.call(f)

    def _field_nodes(self, c, nid: str) -> dict[str, str]:
        with self._lock:
            if nid in self._fields:
                return self._fields[nid]
        node = c.get_node(nid)
        if node.read_node_class() == ua.NodeClass.Variable:
            m = {node.read_browse_name().Name: nid}
        else:
            m = {r.BrowseName.Name: r.NodeId.to_string() for r in components(node) if r.NodeClass == ua.NodeClass.Variable}
        with self._lock:
            self._fields[nid] = m
        return m

    def describe(self, address: dict) -> dict | None:
        def f(c):
            fields = self._field_nodes(c, address["nodeId"])
            if not fields:
                return None
            first = c.get_node(next(iter(fields.values())))
            sig_props = properties(c.get_node(address["nodeId"]))
            out = {"fields": {k: dtype_of(c.get_node(v)) for k, v in fields.items()},
                   "unit": properties(first).get("EngineeringUnits"), "semantics": sig_props.get("SignalKind")}
            if sig_props.get("Categories"):
                out["categories"] = str(sig_props["Categories"]).split(",")
            return out
        return self.conn.call(f)

    def read(self, address: dict, fields: list[str], t_from: int, t_to: int) -> Iterator[list[dict]]:
        def f(c):
            fmap = self._field_nodes(c, address["nodeId"])
            merged: dict[int, dict] = {}
            for field in fields:
                nid = fmap.get(field)
                if not nid:
                    continue
                for dv in c.get_node(nid).read_raw_history(_dt(t_from), _dt(t_to), 0, return_bounds=False):
                    if dv.SourceTimestamp is None or dv.Value is None:
                        continue
                    t = _ms(dv.SourceTimestamp)
                    if t_from <= t <= t_to:
                        merged.setdefault(t, {"timestamp": t})[field] = dv.Value.Value
            return [merged[t] for t in sorted(merged)]
        rows = self.conn.call(f)
        for i in range(0, len(rows), 20000):
            yield rows[i:i + 20000]
