"""Simulator control panel: shared state of the simulated plant (robot-9 on/off in every system,
misalignment faults) and the list of simulated systems."""
from __future__ import annotations

import os
import socket

from fastapi import Body, FastAPI

from sims import plant

app = FastAPI(title="Simulator control", version="0.2")
HOST = os.getenv("SIM_PUBLIC_HOST", "127.0.0.1")

SYSTEMS = [
    {"id": "uns-kg", "label": "UNS Knowledge Graph", "url": f"http://{HOST}:8001/uns/v1", "port": 8001, "kind": "context"},
    {"id": "clawdite", "label": "Clawdite (Orchestrator + HDM)", "url": f"http://{HOST}:8002", "port": 8002, "kind": "source"},
    {"id": "aas", "label": "AAS repository", "url": f"http://{HOST}:8003", "port": 8003, "kind": "context"},
    {"id": "ngsi-ld", "label": "NGSI-LD broker (+ temporal)", "url": f"http://{HOST}:8004/ngsi-ld/v1", "port": 8004, "kind": "context + source"},
    {"id": "influxdb", "label": "InfluxDB (v1 query API)", "url": f"http://{HOST}:8086", "port": 8086, "kind": "source"},
    {"id": "opcua", "label": "OPC UA server (+ HA)", "url": f"opc.tcp://{HOST}:4840/aiseam/", "port": 4840, "kind": "context + source"},
    {"id": "kafka", "label": "Kafka broker", "url": f"{HOST}:9092", "port": 9092, "kind": "source"},
    {"id": "timescaledb", "label": "TimescaleDB / PostgreSQL", "url": os.getenv("SIM_PG_PUBLIC", f"postgresql://{HOST}:5432"),
     "port": 5432, "kind": "source"},
    {"id": "csv", "label": "CSV files (folder + S3 API)", "url": f"http://{HOST}:9000/plant-data", "port": 9000, "kind": "source"},
    {"id": "mqtt", "label": "MQTT broker (alarms out)", "url": f"mqtt://{HOST}:1883", "port": 1883, "kind": "output"},
]


def _up(port: int) -> bool:
    host = "127.0.0.1"
    if port == 5432 and os.getenv("SIM_PG_DSN"):          # external TimescaleDB (docker compose)
        from urllib.parse import urlparse
        u = urlparse(os.environ["SIM_PG_DSN"])
        host, port = u.hostname or host, u.port or 5432
    try:
        with socket.create_connection((host, port), timeout=0.3):
            return True
    except OSError:
        return False


@app.get("/state")
def get_state():
    return plant.sim_state()


@app.post("/state")
def set_state(body: dict = Body(...)):
    return plant.set_sim_state(**{k: bool(v) for k, v in body.items()
                                  if k in ("robot9", "fault_drift", "fault_rename", "fault_outage")})


@app.get("/systems")
def systems():
    return [dict(s, up=_up(s["port"])) for s in SYSTEMS]


@app.get("/health")
def health():
    return {"status": "ok", "service": "sim-control"}
