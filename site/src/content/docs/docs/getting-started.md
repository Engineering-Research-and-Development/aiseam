---
title: "Quick start"
description: "Run AISEAM and a simulated plant on your machine, then connect an AI agent."
---

AISEAM ships with simulators of every system it supports, all serving one deterministic plant, so the whole
stack runs on a laptop without any real equipment.

You need **Python 3.12 or later** and, for the TimescaleDB simulator, **Node.js 18 or later**.

## Run it locally

```bash
git clone https://github.com/Engineering-Research-and-Development/aiseam.git
cd aiseam
pip install -r requirements.txt
python run_all.py            # simulated plant systems + AISEAM
python run_all.py --reset    # start AISEAM from scratch (deletes its database and saved adapters)
```

| URL | What |
|---|---|
| http://localhost:8000 | Web console |
| http://localhost:8000/docs | Swagger UI, with the static and the generated routes |
| http://localhost:8000/mcp | MCP endpoint (streamable HTTP) |
| http://localhost:8010/docs | Simulator control: add or remove an asset, simulated faults |

The alarms are published on the MQTT broker that `run_all.py` starts on port 1883:

```bash
mosquitto_sub -h localhost -t 'aiseam/alarms/#' -v
```

The TimescaleDB simulator runs on [PGlite](https://pglite.dev) (PostgreSQL compiled to WebAssembly); on
first start, `npm install` runs in `sims/pglite`. Without Node.js, set `SIM_PG_DSN` to a real PostgreSQL or
TimescaleDB, otherwise the TimescaleDB source is skipped.

## Run it with Docker

```bash
docker compose up --build
```

Docker Compose runs the simulators, AISEAM and a real `timescale/timescaledb` image instead of PGlite.

:::caution[Not verified yet]
The Docker Compose setup has not been verified end to end; `run_all.py` is the tested way to run AISEAM.
Verifying it is part of [milestone M1](../roadmap/#milestone-m1).
:::

## Connect an AI agent

Point any MCP client at the streamable HTTP endpoint:

```json
{
  "mcpServers": {
    "aiseam": { "type": "http", "url": "http://localhost:8000/mcp" }
  }
}
```

The *MCP* page of the web console shows the same configuration, the list of tools and a playground that
calls them through a real MCP client. See [MCP for AI agents](../interfaces/mcp/).

## The default setup

Out of the box, AISEAM reads the context from the UNS Knowledge Graph and the history from Clawdite, with
InfluxDB, TimescaleDB and CSV exports in an S3-compatible bucket next to it to show several time-series
sources at once. The graph says where each signal's history lives (`dataSource` on the leaf): the energy
meters bind to InfluxDB, the operators' wearable signals to TimescaleDB, the robot vibration signals to the
CSV files on S3 and the other machine signals to Clawdite.

Any other combination is set up in *Adapters* by adding, ordering and enabling context providers and
sources; `POST /api/v1/presets/{id}/apply` switches to one of the ready-made combinations.

## Next steps

- Open the *Overview* page: the diagram *How it is wired now* is live, and every box opens its details.
- Look at how the context is mapped onto the sources in *Binding › Mapping*, then break it on purpose with
  the *Simulated faults* panel. See [Binding and mapping](../concepts/binding/).
- Define a KPI in *Aggregations* and read it from Swagger UI or from an agent.
  See [Aggregations](../concepts/aggregations/).
