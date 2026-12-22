"""Simulated Kafka broker (wire protocol), read-only, backed by the deterministic generator.

It speaks the real Kafka protocol (ApiVersions, Metadata, ListOffsets, Fetch, FindCoordinator
answers "not available") using kafka-python's own message definitions, so standard clients
(kafka-python, aiokafka, librdkafka-based tools) can consume from it.

Topics: telemetry.<signal> (temperature, vibration, energy, status, heart-rate, fatigue), 1 partition.
Record key = asset name; value = JSON {"timestamp", "asset", "signal", "unit", "kind", <fields>};
record timestamp = sample time. The log is virtual: offset = slot_index * n_assets + asset_index
(gaps where an operator is off shift), retention SIM_KAFKA_RETENTION_H hours back from start.
"""
from __future__ import annotations

import asyncio
import json
import os
import struct

from kafka.protocol.consumer.fetch import FetchRequest, FetchResponse
from kafka.protocol.metadata.find_coordinator import FindCoordinatorRequest, FindCoordinatorResponse
from kafka.protocol.consumer.offsets import ListOffsetsRequest, ListOffsetsResponse
from kafka.protocol.metadata.api_versions import ApiVersionsRequest, ApiVersionsResponse
from kafka.protocol.metadata.metadata import MetadataRequest, MetadataResponse
from kafka.record.default_records import DefaultRecordBatchBuilder

from sims import plant

HOST = os.getenv("SIM_KAFKA_BIND", "0.0.0.0")
PORT = int(os.getenv("SIM_KAFKA_PORT", "9092"))
ADVERTISED = os.getenv("SIM_KAFKA_ADVERTISED_HOST", "127.0.0.1")
RETENTION_MS = int(float(os.getenv("SIM_KAFKA_RETENTION_H", "168")) * 3_600_000)
P = plant.PERIOD_MS
T0 = (plant.now_ms() - RETENTION_MS) // P * P
NODE_ID = 1

TOPICS = {f"telemetry.{k}": [a.name for a in plant.ASSETS if k in [s.key for s in a.signals]] for k in plant.SIGNALS}
SUPPORTED = {ApiVersionsRequest: (0, 3), MetadataRequest: (0, 8), ListOffsetsRequest: (1, 5), FetchRequest: (4, 11),
             FindCoordinatorRequest: (0, 2)}
BY_KEY = {cls.API_KEY: cls for cls in SUPPORTED}
RESPONSES = {ApiVersionsRequest.API_KEY: ApiVersionsResponse, MetadataRequest.API_KEY: MetadataResponse,
             ListOffsetsRequest.API_KEY: ListOffsetsResponse, FetchRequest.API_KEY: FetchResponse,
             FindCoordinatorRequest.API_KEY: FindCoordinatorResponse}


def _snake(name: str) -> str:
    import re
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()


def build(cls, data: dict, schema_fields: list | None = None):
    """Instantiate a message (or nested struct) from plain dicts, using the JSON schema of the message."""
    schema_fields = cls._json["fields"] if schema_fields is None else schema_fields
    fields = {_snake(f["name"]): f for f in schema_fields}
    kw = {}
    for k, v in data.items():
        f = fields.get(k)
        if f and isinstance(v, list) and v and isinstance(v[0], dict) and f["type"].startswith("[]"):
            sub = getattr(cls, f["type"][2:])
            kw[k] = [build(sub, x, f.get("fields", [])) for x in v]
        else:
            kw[k] = v
    return cls(**kw)


def high_watermark(topic: str) -> int:
    n = len(TOPICS[topic])
    return ((plant.now_ms() - T0) // P + 1) * n


def offset_for_time(topic: str, ts: int) -> int:
    n = len(TOPICS[topic])
    if ts <= T0:
        return 0
    k = -(-(ts - T0) // P)
    return min(k * n, high_watermark(topic))


def value_for(signal: str, asset: str, rec: dict) -> bytes:
    s = plant.SIGNALS[signal]
    return json.dumps({"asset": asset, "signal": signal, "unit": s.unit, "kind": s.semantics, **rec}).encode()


def fetch_records(topic: str, offset: int, max_bytes: int) -> bytes:
    assets = TOPICS[topic]
    signal = topic.split(".", 1)[1]
    n, hw = len(assets), high_watermark(topic)
    out = bytearray()
    k = offset // n
    first_i = offset % n
    while k * n < hw and len(out) < max_bytes:
        ts = T0 + k * P
        b = DefaultRecordBatchBuilder(magic=2, compression_type=0, is_transactional=False, producer_id=-1,
                                      producer_epoch=-1, base_sequence=-1, batch_size=1 << 20)
        count = 0
        for i in range(first_i, n):
            rec = plant.sample(assets[i], signal, ts)
            if rec is None:
                continue
            b.append(i, ts, assets[i].encode(), value_for(signal, assets[i], rec), [])
            count += 1
        first_i = 0
        if count:
            buf = b.build()
            struct.pack_into(">q", buf, 0, k * n)
            out += buf
        k += 1
        if len(out) == 0 and k * n >= hw:
            break
    return bytes(out)


def handle(api_key: int, version: int, req) -> dict:
    if api_key == ApiVersionsRequest.API_KEY:
        return {"error_code": 0, "throttle_time_ms": 0,
                "api_keys": [{"api_key": c.API_KEY, "min_version": lo, "max_version": hi} for c, (lo, hi) in SUPPORTED.items()]}
    if api_key == MetadataRequest.API_KEY:
        wanted = [t.name for t in (req.topics or [])] if req.topics else list(TOPICS)
        topics = []
        for t in wanted:
            if t in TOPICS:
                topics.append({"error_code": 0, "name": t, "is_internal": False,
                               "partitions": [{"error_code": 0, "partition_index": 0, "leader_id": NODE_ID,
                                               "leader_epoch": 0, "replica_nodes": [NODE_ID], "isr_nodes": [NODE_ID],
                                               "offline_replicas": []}]})
            else:
                topics.append({"error_code": 3, "name": t, "is_internal": False, "partitions": []})
        return {"throttle_time_ms": 0, "brokers": [{"node_id": NODE_ID, "host": ADVERTISED, "port": PORT, "rack": None}],
                "cluster_id": "aiseam-sim", "controller_id": NODE_ID, "topics": topics}
    if api_key == ListOffsetsRequest.API_KEY:
        topics = []
        for t in req.topics:
            parts = []
            for p in t.partitions:
                if t.name not in TOPICS or p.partition_index != 0:
                    parts.append({"partition_index": p.partition_index, "error_code": 3, "timestamp": -1, "offset": -1})
                    continue
                ts = p.timestamp
                if ts == -1:
                    off, rts = high_watermark(t.name), -1
                elif ts == -2:
                    off, rts = 0, -1
                else:
                    off = offset_for_time(t.name, ts)
                    rts = T0 + (off // len(TOPICS[t.name])) * P
                parts.append({"partition_index": 0, "error_code": 0, "timestamp": rts, "offset": off, "leader_epoch": 0})
            topics.append({"name": t.name, "partitions": parts})
        return {"throttle_time_ms": 0, "topics": topics}
    if api_key == FetchRequest.API_KEY:
        responses, budget = [], req.max_bytes or 50 << 20
        for t in req.topics:
            parts = []
            for p in t.partitions:
                if t.topic not in TOPICS:
                    parts.append({"partition_index": p.partition, "error_code": 3, "high_watermark": -1,
                                  "last_stable_offset": -1, "log_start_offset": -1, "aborted_transactions": [],
                                  "preferred_read_replica": -1, "records": b""})
                    continue
                hw = high_watermark(t.topic)
                recs = fetch_records(t.topic, p.fetch_offset, min(p.partition_max_bytes, budget)) if p.fetch_offset < hw else b""
                budget -= len(recs)
                parts.append({"partition_index": p.partition, "error_code": 0 if p.fetch_offset <= hw else 1,
                              "high_watermark": hw, "last_stable_offset": hw, "log_start_offset": 0,
                              "aborted_transactions": [], "preferred_read_replica": -1, "records": recs})
            responses.append({"topic": t.topic, "partitions": parts})
        return {"throttle_time_ms": 0, "error_code": 0, "session_id": 0, "responses": responses}
    if api_key == FindCoordinatorRequest.API_KEY:
        return {"throttle_time_ms": 0, "error_code": 15, "error_message": "groups not supported by the simulator",
                "node_id": -1, "host": "", "port": -1}
    raise ValueError(api_key)


async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
    try:
        while True:
            size = struct.unpack(">i", await reader.readexactly(4))[0]
            payload = await reader.readexactly(size)
            api_key, version, corr = struct.unpack(">hhi", payload[:8])
            if api_key not in BY_KEY or not (SUPPORTED[BY_KEY[api_key]][0] <= version <= SUPPORTED[BY_KEY[api_key]][1]):
                if api_key == ApiVersionsRequest.API_KEY:   # unsupported ApiVersions version: answer v0 with error 35
                    resp = build(ApiVersionsResponse[0], {"error_code": 35, "api_keys": handle(api_key, 0, None)["api_keys"]})
                    resp.with_header(correlation_id=corr)
                    writer.write(resp.encode(header=True, framed=True))
                    await writer.drain()
                    continue
                break
            req_cls = BY_KEY[api_key]
            req = req_cls.decode(payload, version=version, header=True)
            body = handle(api_key, version, req)
            resp = build(RESPONSES[api_key][version], body)
            resp.with_header(correlation_id=corr)
            writer.write(resp.encode(header=True, framed=True))
            await writer.drain()
    except (asyncio.IncompleteReadError, ConnectionError):
        pass
    finally:
        writer.close()


async def main():
    server = await asyncio.start_server(serve, HOST, PORT)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
