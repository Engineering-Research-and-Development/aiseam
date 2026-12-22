"""Start a local PostgreSQL for the TimescaleDB simulator when no server is available.

Order of preference:
1. SIM_PG_DSN points at an existing PostgreSQL/TimescaleDB (e.g. the docker-compose service): use it.
2. PGlite (PostgreSQL compiled to WASM, run by Node.js) exposed on the PostgreSQL wire protocol on
   127.0.0.1:SIM_PG_PORT. Needs Node.js + npm; dependencies are installed into sims/pglite on first use.
   Plain PostgreSQL: the TimescaleDB adapter only needs SQL; hypertables are used when the
   timescaledb extension exists.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import threading
import time

HERE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pglite")
PORT = int(os.getenv("SIM_PG_PORT", "5432"))
SERVER_JS = os.path.join(HERE, "node_modules", "@electric-sql", "pglite-socket", "dist", "scripts", "server.js")
_proc: subprocess.Popen | None = None


def ensure_pglite():
    if os.path.exists(SERVER_JS):
        return
    npm = shutil.which("npm")
    if not npm:
        raise RuntimeError("Node.js/npm not found: install it, or point SIM_PG_DSN at a PostgreSQL/TimescaleDB server")
    subprocess.run([npm, "install", "--silent", "--no-audit", "--no-fund"], cwd=HERE, check=True)


def start() -> str:
    """Start PGlite if needed and return a DSN."""
    global _proc
    if os.getenv("SIM_PG_DSN"):
        return os.environ["SIM_PG_DSN"]
    ensure_pglite()
    node = shutil.which("node")
    _proc = subprocess.Popen([node, SERVER_JS, "--db=memory://", f"--port={PORT}", "--host=127.0.0.1",
                              "--max-connections=16"], cwd=HERE, stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    deadline = time.time() + 90
    while time.time() < deadline:     # wait until the socket server is really listening
        line = _proc.stdout.readline()
        if not line:
            raise RuntimeError("PGlite server exited")
        if "listening" in line.lower():
            break
    threading.Thread(target=lambda: [None for _ in _proc.stdout], daemon=True).start()  # drain output
    dsn = f"postgresql://postgres:postgres@127.0.0.1:{PORT}/postgres"
    import psycopg
    for _ in range(60):
        try:
            with psycopg.connect(dsn, autocommit=True, connect_timeout=5) as c:
                c.execute("SELECT 1")
            return dsn
        except psycopg.OperationalError:
            if _proc.poll() is not None:
                raise RuntimeError("PGlite server exited")
            time.sleep(0.5)
    raise RuntimeError("PGlite did not start")


def stop():
    if _proc and _proc.poll() is None:
        _proc.terminate()


if __name__ == "__main__":
    print(start())
    _proc.wait()
