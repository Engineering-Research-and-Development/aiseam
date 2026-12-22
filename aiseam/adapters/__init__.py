"""Adapter registry: built-in adapters plus drop-in plugins.

Built-ins live in aiseam/adapters/{context,source}/. Third-party adapters can be
dropped as .py files in the folder named by AISEAM_ADAPTER_PLUGINS (default: ./plugins/adapters)
and loaded with "Reload adapters" in the GUI, without restarting the service.
"""
from __future__ import annotations

import importlib
import importlib.util
import inspect
import os
import pkgutil
import threading
import traceback

from aiseam.adapters.base import Adapter, ContextProvider, TimeSeriesSource

PLUGIN_DIR = os.getenv("AISEAM_ADAPTER_PLUGINS",
                       os.path.join(os.path.dirname(__file__), "..", "..", "plugins", "adapters"))
BASES = {"context": ContextProvider, "source": TimeSeriesSource}


class Registry:
    def __init__(self):
        self._lock = threading.Lock()
        self.types: dict[tuple[str, str], type[Adapter]] = {}
        self.errors: list[str] = []
        self.load()

    def _collect(self, module, plugin: str | None = None):
        for _, obj in inspect.getmembers(module, inspect.isclass):
            if issubclass(obj, Adapter) and obj.type_id and obj.kind in BASES and obj.__module__ == module.__name__:
                obj.plugin = plugin
                self.types[(obj.kind, obj.type_id)] = obj

    def load(self) -> dict:
        with self._lock:
            self.types, self.errors = {}, []
            for kind in BASES:
                pkg = importlib.import_module(f"aiseam.adapters.{kind}")
                for m in pkgutil.iter_modules(pkg.__path__):
                    try:
                        self._collect(importlib.import_module(f"aiseam.adapters.{kind}.{m.name}"))
                    except Exception as e:  # noqa: BLE001 - an optional dependency may be missing
                        self.errors.append(f"{kind}/{m.name}: {e}")
            if os.path.isdir(PLUGIN_DIR):
                for fname in sorted(os.listdir(PLUGIN_DIR)):
                    if fname.endswith(".py") and not fname.startswith("_"):
                        try:
                            spec = importlib.util.spec_from_file_location(f"aiseam_adapter_plugin_{fname[:-3]}",
                                                                          os.path.join(PLUGIN_DIR, fname))
                            mod = importlib.util.module_from_spec(spec)
                            spec.loader.exec_module(mod)
                            self._collect(mod, plugin=fname)
                        except Exception as e:  # noqa: BLE001
                            self.errors.append(f"plugin {fname}: {e}")
                            traceback.print_exc()
            return {"types": len(self.types), "errors": self.errors}

    def get(self, kind: str, type_id: str) -> type[Adapter]:
        try:
            return self.types[(kind, type_id)]
        except KeyError:
            raise KeyError(f"unknown {kind} adapter type '{type_id}'") from None

    def list(self) -> list[dict]:
        out = []
        for (kind, _), cls in sorted(self.types.items()):
            d = cls.describe_type()
            d["plugin"] = getattr(cls, "plugin", None)
            out.append(d)
        return out


registry = Registry()
