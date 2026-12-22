"""Shared OPC UA client handling (asyncua sync API) for the context and history adapters."""
from __future__ import annotations

import logging
import threading

from asyncua import ua
from asyncua.sync import Client

logging.getLogger("asyncua").setLevel(logging.ERROR)
PROPERTY_TYPE = ua.NodeId(ua.ObjectIds.PropertyType)


class OpcUaConnection:
    def __init__(self, endpoint: str, username: str = "", password: str = "", timeout: float = 10):
        self.endpoint = endpoint
        self.username, self.password, self.timeout = username, password, timeout
        self._client: Client | None = None
        self.lock = threading.RLock()

    def client(self) -> Client:
        with self.lock:
            if self._client is None:
                c = Client(self.endpoint, timeout=self.timeout)
                if self.username:
                    c.set_user(self.username)
                    c.set_password(self.password)
                c.connect()
                self._client = c
            return self._client

    def call(self, fn):
        """Run fn(client), reconnecting once if the session dropped."""
        with self.lock:
            try:
                return fn(self.client())
            except (ConnectionError, OSError, TimeoutError, ua.UaError):
                self.close()
                return fn(self.client())

    def close(self):
        with self.lock:
            if self._client is not None:
                try:
                    self._client.disconnect()
                except Exception:  # noqa: BLE001
                    pass
                self._client = None


def dtype_of(node) -> str:
    try:
        vt = node.read_data_type_as_variant_type()
    except Exception:  # noqa: BLE001
        return "NUMBER"
    return "STRING" if vt in (ua.VariantType.String, ua.VariantType.LocalizedText, ua.VariantType.ByteString) else "NUMBER"


def properties(node) -> dict:
    """Property values of a node, by browse name (EngineeringUnits -> display text)."""
    out = {}
    for r in node.get_children_descriptions(refs=ua.ObjectIds.HasProperty):
        try:
            v = node.get_child([f"{r.BrowseName.NamespaceIndex}:{r.BrowseName.Name}"]).read_value()
        except Exception:  # noqa: BLE001
            continue
        if isinstance(v, ua.EUInformation):
            v = v.DisplayName.Text
        out[r.BrowseName.Name] = v
    return out


def components(node) -> list:
    """Non-property hierarchical children (objects and variables)."""
    return [r for r in node.get_children_descriptions(refs=ua.ObjectIds.HierarchicalReferences)
            if r.TypeDefinition != PROPERTY_TYPE and r.ReferenceTypeId != ua.NodeId(ua.ObjectIds.HasProperty)]
