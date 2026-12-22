"""Run the whole PoC locally, without Docker: the simulated plant systems + AISEAM.

    python run_all.py            # simulators (ports 4840, 5432, 8001-8004, 8010, 8086, 9092), MQTT broker :1883 + AISEAM on :8000
    python run_all.py --reset    # start AISEAM from scratch (deletes its database and saved adapters)

TimescaleDB is simulated with PGlite (PostgreSQL compiled to WebAssembly), which needs Node.js 18+.
Without Node.js, set SIM_PG_DSN to a real PostgreSQL/TimescaleDB, or the TimescaleDB source is skipped.
Ctrl+C stops everything.
"""
from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.abspath(__file__))
DB = os.getenv("AISEAM_DB", os.path.join(ROOT, "data", "aiseam.duckdb"))


def wait(url: str, timeout: float = 60) -> bool:
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            urllib.request.urlopen(url, timeout=2)
            return True
        except Exception:  # noqa: BLE001
            time.sleep(0.5)
    return False


def wait_pg(timeout: float = 120) -> bool:
    """The simulated TimescaleDB (PGlite) takes one connection at a time and is busy while the feeder loads
    its history: start AISEAM only once it answers, so the first binding does not fall back to other sources."""
    try:
        import psycopg
    except ImportError:
        return False
    dsn = os.getenv("SIM_PG_DSN") or "postgresql://postgres:postgres@127.0.0.1:5432/postgres"
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            with psycopg.connect(dsn, connect_timeout=3) as c:
                if c.execute("SELECT count(*) FROM signals").fetchone()[0] > 0:
                    return True
        except Exception:  # noqa: BLE001
            pass
        time.sleep(1)
    return False


def main():
    if "--reset" in sys.argv:
        for suffix in ("", ".wal"):
            if os.path.exists(DB + suffix):
                os.remove(DB + suffix)
        print("AISEAM database deleted.")
    env = {**os.environ, "PYTHONPATH": ROOT}
    print("Starting the simulated plant systems…")
    sims = subprocess.Popen([sys.executable, "-m", "sims.run_sims"], cwd=ROOT, env=env, start_new_session=True)
    if not wait("http://127.0.0.1:8010/health", 180):
        print("The simulator control service did not start: see data/logs/")
    wait_pg()
    time.sleep(2)
    print("Starting AISEAM…")
    aiseam = subprocess.Popen([sys.executable, "-m", "uvicorn", "aiseam.main:app", "--host", "0.0.0.0", "--port", "8000",
                              "--log-level", "warning"], cwd=ROOT, env={**env, "AISEAM_SELF_URL": "http://127.0.0.1:8000"})
    ok = wait("http://127.0.0.1:8000/api/v1/status")
    print(f"""
  {'✓' if ok else '✗'} AISEAM GUI         http://localhost:8000
    Swagger UI        http://localhost:8000/docs
    MCP endpoint      http://localhost:8000/mcp
    Simulators        http://localhost:8010/docs  (control: robot-9, simulated faults)

  Plug and play: open Adapters, apply a preset or add/remove adapters. Ctrl+C stops everything.
""")
    try:
        while sims.poll() is None and aiseam.poll() is None:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        aiseam.terminate()
        try:
            os.killpg(sims.pid, signal.SIGINT)
        except ProcessLookupError:
            pass
        for p in (aiseam, sims):
            try:
                p.wait(timeout=15)
            except subprocess.TimeoutExpired:
                p.kill()


if __name__ == "__main__":
    main()
