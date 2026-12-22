---
title: "Configuration and deployment"
description: "Environment variables, persistence, running with Docker, and what to do before exposing AISEAM to a network."
---

AISEAM is configured from the web console: adapters, aggregations, alarm rules, the MQTT output, the
ingestion and probe settings and the plant's name are stored in its database and kept across restarts.
These environment variables set the defaults.

| Variable | Default | Purpose |
|---|---|---|
| `AISEAM_DB` | `data/aiseam.duckdb` | DuckDB database file |
| `AISEAM_PLANT_NAME` | *(empty)* | Plant display name at first start |
| `AISEAM_SELF_URL` | `http://127.0.0.1:8000` | URL AISEAM uses to call itself (MCP playground) |
| `AISEAM_PUBLIC_URL` | `AISEAM_SELF_URL` | URL shown in the console and in MCP client configurations |
| `AISEAM_MCP_KPI_TOOLS` | `all` | Per-KPI MCP tools: `all`, `tagged` or `none` |
| `AISEAM_MQTT_HOST`, `AISEAM_MQTT_PORT` | `127.0.0.1`, `1883` | Default broker for the alarms |
| `AISEAM_SIM_HOST` | `127.0.0.1` | Host the default adapter addresses point at |
| `AISEAM_PG_HOST` | `AISEAM_SIM_HOST` | Host of the default TimescaleDB adapter |
| `AISEAM_CSV_DIR` | `data/csv` | Folder read by the CSV source |
| `AISEAM_PLUGINS` | `aiseam/plugins` | Folder of aggregation-function plug-ins |
| `AISEAM_ADAPTER_PLUGINS` | `plugins/adapters` | Folder of adapter plug-ins |
| `AISEAM_SIM_CONTROL_URL` | `http://127.0.0.1:8010` | Simulator control service |
| `SIM_PG_DSN` | *(PGlite)* | Simulators: use a real PostgreSQL or TimescaleDB |

The ingestion settings (interval, initial history, maximum gap) are changed with `PUT /api/v1/settings`, the
probe settings with `PUT /api/v1/binding/health/settings`, and the plant's name with
`PUT /api/v1/plant {"name": "..."}`.

## Running the service alone

Without the simulators, run the service with Uvicorn and add the plant's own adapters from the console:

```bash
uvicorn aiseam.main:app --host 0.0.0.0 --port 8000
```

`python run_all.py --reset` deletes the database and the saved adapters and starts from scratch.

## Docker

`docker compose up --build` runs the simulators, AISEAM and a `timescale/timescaledb` image. This setup has
not been verified end to end yet (see [milestone M1](../../roadmap/#milestone-m1)).

## Before exposing AISEAM

:::danger[No authentication yet]
The REST API, the MCP server, the web console and alarm acknowledgement have **no authentication** in this
release. Run AISEAM on a trusted network only, or behind a reverse proxy or an identity provider that
authenticates every request. Adapter credentials are stored in the database.
:::

Authentication and authorisation (OpenID Connect), TLS, secrets kept out of the database and an audit trail
are planned in [milestone M4](../../roadmap/#milestone-m4), together with TimescaleDB as a storage option for
larger deployments: the logical schema (mergeable one-minute partials) maps onto TimescaleDB continuous
aggregates.
