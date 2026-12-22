"""Simulated OPC UA server: address space (context) + Historical Access (data).

Address space under Objects, string NodeIds equal to the plant path in namespace "urn:demo:plant":
  demo/plant/assembly/line-1/cell-1/robot-1               Object (asset)
  .../robot-1/temperature                                    Variable (Double, EngineeringUnits)
  .../robot-1/vibration                                      Object  -> acc_x, acc_y, acc_z Variables
Every signal node has properties SignalKind (gauge|counter|state) and SignalType (measurement|state).
History is served by a custom HistoryStorage that reads the deterministic generator, so
HistoryRead (raw) works for any time range without storing anything.
"""
from __future__ import annotations

import asyncio
import logging
import os
from datetime import datetime, timezone

from asyncua import Server, ua
from asyncua.server.history import HistoryStorageInterface

from sims import plant

ENDPOINT = os.getenv("SIM_OPCUA_ENDPOINT", "opc.tcp://0.0.0.0:4840/aiseam/")
NS_URI = "urn:demo:plant"
logging.getLogger("asyncua").setLevel(logging.ERROR)


def to_dt(ms: int) -> datetime:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc)


def to_ms(dt: datetime | None) -> int | None:
    if dt is None or dt.year < 1700:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp() * 1000)


def parse_node(identifier: str):
    """'demo/.../robot-1/temperature' or '.../robot-1/vibration/acc_x' -> (asset, signal, field)."""
    parts = identifier.split("/")
    for i in range(len(parts)):
        if parts[i] in plant.ASSET_BY_NAME and i + 1 < len(parts):
            asset = plant.ASSET_BY_NAME[parts[i]]
            sig = plant.SIGNALS.get(parts[i + 1])
            if not sig:
                return None
            field = parts[i + 2] if i + 2 < len(parts) else sig.fields[0][0]
            return asset.name, sig.key, field
    return None


class GeneratorHistory(HistoryStorageInterface):
    async def init(self):
        pass

    async def new_historized_node(self, node_id, period, count=0):
        pass

    async def save_node_value(self, node_id, datavalue):
        pass

    async def read_node_history(self, node_id, start, end, nb_values):
        target = parse_node(str(node_id.Identifier))
        if not target:
            return [], None
        asset, signal, field = target
        now = plant.now_ms()
        t_from, t_to = to_ms(start), to_ms(end)
        reverse = False
        if t_from is None and t_to is None:
            t_from, t_to = now - 3_600_000, now
        elif t_from is None:
            t_from = t_to - 7 * 86_400_000
        elif t_to is None:
            t_to = now
        if t_from > t_to:  # inverse order requested
            t_from, t_to, reverse = t_to, t_from, True
        recs = [r for r in plant.series_samples(asset, signal, t_from, t_to) if field in r]
        if reverse:
            recs.reverse()
        limit = min(nb_values or self.max_history_data_response_size, self.max_history_data_response_size)
        cont = None
        if len(recs) > limit:
            cont = to_dt(recs[limit]["timestamp"])
            recs = recs[:limit]
        out = []
        for r in recs:
            v = r[field]
            variant = ua.Variant(v, ua.VariantType.String if isinstance(v, str) else
                                 ua.VariantType.Int32 if isinstance(v, int) and field == "fatigue" else ua.VariantType.Double)
            dv = ua.DataValue(variant, SourceTimestamp=to_dt(r["timestamp"]), ServerTimestamp=to_dt(r["timestamp"]))
            out.append(dv)
        return out, cont

    async def new_historized_event(self, source_id, evtypes, period, count=0):
        pass

    async def save_event(self, event):
        pass

    async def read_event_history(self, source_id, start, end, nb_values, evfilter):
        return [], None

    async def stop(self):
        pass


async def build_asset(server, idx, parent_nodes, a: plant.Asset, nodes: dict):
    parts = a.path.split("/")
    parent = server.nodes.objects
    for i in range(1, len(parts)):
        p = "/".join(parts[:i])
        if p not in nodes:
            nodes[p] = await parent.add_object(ua.NodeId(p, idx), ua.QualifiedName(parts[i - 1], idx))
            await nodes[p].add_property(ua.NodeId(p + "#Level", idx), ua.QualifiedName("Level", idx), plant.LEVELS[i - 1])
        parent = nodes[p]
    asset = await parent.add_object(ua.NodeId(a.path, idx), ua.QualifiedName(a.name, idx))
    await asset.add_property(ua.NodeId(a.path + "#Level", idx), ua.QualifiedName("Level", idx), "asset")
    await asset.add_property(ua.NodeId(a.path + "#Model", idx), ua.QualifiedName("Model", idx), plant.MODELS[a.model]["name"])
    nodes[a.path] = asset
    variables = []
    for s in a.signals:
        spath = f"{a.path}/{s.key}"
        if len(s.fields) == 1:
            holder = None
            targets = [(spath, s.fields[0])]
        else:
            holder = await asset.add_object(ua.NodeId(spath, idx), ua.QualifiedName(s.key, idx))
            targets = [(f"{spath}/{f}", (f, t)) for f, t in s.fields]
        sig_node = holder
        for nid, (fname, ftype) in targets:
            init = "" if ftype == "STRING" else 0.0
            vtype = ua.VariantType.String if ftype == "STRING" else (ua.VariantType.Int32 if fname == "fatigue" else ua.VariantType.Double)
            if fname == "fatigue":
                init = 0
            var = await (holder or asset).add_variable(ua.NodeId(nid, idx),
                                                       ua.QualifiedName(fname if holder else s.key, idx),
                                                       ua.Variant(init, vtype))
            await var.write_attribute(ua.AttributeIds.Historizing, ua.DataValue(ua.Variant(True, ua.VariantType.Boolean)))
            al = ua.AccessLevel.CurrentRead.mask | ua.AccessLevel.HistoryRead.mask
            await var.write_attribute(ua.AttributeIds.AccessLevel, ua.DataValue(ua.Variant(al, ua.VariantType.Byte)))
            await var.write_attribute(ua.AttributeIds.UserAccessLevel, ua.DataValue(ua.Variant(al, ua.VariantType.Byte)))
            if s.unit:
                eu = ua.EUInformation(NamespaceUri="http://www.opcfoundation.org/UA/units/un/cefact",
                                      UnitId=0, DisplayName=ua.LocalizedText(s.unit), Description=ua.LocalizedText(s.unit))
                await var.add_property(ua.NodeId(nid + "#EngineeringUnits", idx), ua.QualifiedName("EngineeringUnits", 0), eu)
            variables.append((var, a.name, s.key, fname, vtype))
            if holder is None:
                sig_node = var
        await sig_node.add_property(ua.NodeId(spath + "#SignalKind", idx), ua.QualifiedName("SignalKind", idx), s.semantics)
        await sig_node.add_property(ua.NodeId(spath + "#SignalType", idx), ua.QualifiedName("SignalType", idx), s.kind)
        if s.categories:
            await sig_node.add_property(ua.NodeId(spath + "#Categories", idx), ua.QualifiedName("Categories", idx),
                                        ",".join(s.categories))
    return variables


async def main():
    server = Server()
    await server.init()
    server.set_endpoint(ENDPOINT)
    server.set_server_name("AISEAM simulated plant (OPC UA)")
    server.set_security_policy([ua.SecurityPolicyType.NoSecurity])
    server.iserver.history_manager.set_storage(GeneratorHistory())
    idx = await server.register_namespace(NS_URI)
    nodes: dict = {}
    variables: dict[str, list] = {}
    spare_visible = False
    for a in plant.visible_assets():
        variables[a.name] = await build_asset(server, idx, None, a, nodes)
    async with server:
        while True:
            show = plant.sim_state().get("robot9", False)
            if show != spare_visible:
                a = plant.ASSET_BY_NAME["robot-9"]
                if show:
                    variables[a.name] = await build_asset(server, idx, None, a, nodes)
                else:
                    node = nodes.pop(a.path, None)
                    variables.pop(a.name, None)
                    if node:
                        await server.delete_nodes([node], recursive=True)
                spare_visible = show
            now = plant.now_ms()
            for lst in list(variables.values()):
                for var, asset, signal, fname, vtype in lst:
                    s = plant.last_sample(asset, signal, now, max_back_ms=plant.PERIOD_MS * 2)
                    if s and fname in s:
                        await var.write_value(ua.DataValue(ua.Variant(s[fname], vtype), SourceTimestamp=to_dt(s["timestamp"])))
            await asyncio.sleep(plant.PERIOD_MS / 1000)


if __name__ == "__main__":
    asyncio.run(main())
