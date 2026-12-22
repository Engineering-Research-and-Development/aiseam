"""Start every simulated external system (one process each).

    python -m sims.run_sims

Ports: control 8010, UNS KG 8001, Clawdite 8002, AAS 8003, NGSI-LD 8004, InfluxDB 8086,
OPC UA 4840, Kafka 9092, PostgreSQL 5432 (PGlite via Node.js unless SIM_PG_DSN is set),
CSV files in data/csv, also served as S3 bucket plant-data on 9000, MQTT broker 1883
(where AISEAM publishes its alarms).
"""
from __future__ import annotations

import os
import shutil
import signal
import socket
import subprocess
import sys
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
PY = sys.executable
BIND = os.getenv("SIM_BIND", "127.0.0.1")


def uv(app, port):
    return [PY, "-m", "uvicorn", app, "--host", BIND, "--port", str(port), "--log-level", "warning"]


SERVICES = [
    ("sim control", uv("sims.control:app", 8010), 8010),
    ("UNS Knowledge Graph", uv("sims.uns_kg:app", 8001), 8001),
    ("Clawdite", uv("sims.clawdite:app", 8002), 8002),
    ("AAS repository", uv("sims.aas:app", 8003), 8003),
    ("NGSI-LD broker", uv("sims.ngsild:app", 8004), 8004),
    ("InfluxDB", uv("sims.influxdb:app", 8086), 8086),
    ("OPC UA server", [PY, "-m", "sims.opcua_server"], 4840),
    ("Kafka broker", [PY, "-m", "sims.kafka_broker"], 9092),
    ("TimescaleDB / PostgreSQL", [PY, "-m", "sims.timescale_feeder"], 5432),
    ("CSV files + S3 storage", uv("sims.csv_storage:app", 9000), 9000),
    ("MQTT broker (alarms)", [PY, "-m", "sims.mqtt_broker"], 1883),
]


def port_open(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.3):
            return True
    except OSError:
        return False


def wait_port(port: int, timeout: float) -> bool:
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                return True
        except OSError:
            time.sleep(0.3)
    return False


def start_all(log_dir: str | None = None) -> list[subprocess.Popen]:
    log_dir = log_dir or os.path.join(ROOT, "data", "logs")
    os.makedirs(log_dir, exist_ok=True)
    env = {**os.environ, "SIM_KAFKA_BIND": BIND,
           "SIM_OPCUA_ENDPOINT": os.getenv("SIM_OPCUA_ENDPOINT", f"opc.tcp://{BIND}:4840/aiseam/"),
           "PYTHONPATH": ROOT + os.pathsep + os.getenv("PYTHONPATH", "")}
    procs = []
    for name, cmd, port in SERVICES:
        if port == 5432 and not os.getenv("SIM_PG_DSN") and not shutil.which("npm"):
            print(f"  - {name:<26} skipped: needs Node.js/npm (PGlite) or SIM_PG_DSN")
            continue
        if port == 5432 and os.getenv("SIM_PG_DSN"):
            name += " (external)"
        if port_open(port):
            print(f"  ! {name:<26} port {port} already in use: assuming it is already running")
            continue
        log = open(os.path.join(log_dir, f"sim-{port}.log"), "w")
        p = subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        procs.append(p)
        ok = wait_port(port, 120 if port == 5432 else 30) if not (port == 5432 and os.getenv("SIM_PG_DSN")) else True
        print(f"  {'✓' if ok else '✗'} {name:<26} port {port}")
    return procs


def stop_all(procs):
    for p in procs:
        if p.poll() is None:
            try:
                os.killpg(p.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
    for p in procs:
        try:
            p.wait(timeout=8)
        except subprocess.TimeoutExpired:
            os.killpg(p.pid, signal.SIGKILL)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    ps = start_all()
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        stop_all(ps)
