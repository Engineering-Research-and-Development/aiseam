---
title: "Simulated plant and tests"
description: "The deterministic plant served by the simulators, the systems they simulate, and the tests that use them."
---

## One deterministic plant

Every simulator serves the same plant (`sims/plant.py`): two lines with robots, presses and operators, where
every value is a pure function of asset, signal and time. Any combination of context provider and source
therefore yields the same KPIs, and the tests compare them with a recomputation straight from the generator.

`run_all.py` starts all of them, then AISEAM.

| System | Port | Protocol |
|---|---|---|
| UNS Knowledge Graph | 8001 | REST (ETag, change feed) |
| Clawdite (Orchestrator + HDM) | 8002 | Clawdite REST |
| AAS repository | 8003 | AAS API v3 (shells, submodels, IDTA Time Series) |
| NGSI-LD broker + temporal | 8004 | ETSI NGSI-LD |
| InfluxDB | 8086 | v1 `/query` (InfluxQL subset) |
| OPC UA server | 4840 | OPC UA with historical access |
| Kafka | 9092 | Kafka wire protocol (ApiVersions, Metadata, ListOffsets, Fetch) |
| TimescaleDB / PostgreSQL | 5432 | PostgreSQL wire protocol (PGlite, or a real server) |
| CSV files + S3 storage | 9000 | CSV exports in `data/csv`, served as an S3-compatible bucket (ListObjectsV2, GetObject with Range, PutObject, SigV4) |
| MQTT broker | 1883 | MQTT 3.1.1: receives AISEAM's alarms |
| Control | 8010 | Add or remove an asset (`robot-9`) in every system; simulated faults |

The simulators implement the subset of each protocol that AISEAM uses. They are a test bench, not a
replacement for the real products: validation against real products is
[milestone M2](../../roadmap/#milestone-m2).

## Tests

With `run_all.py` running:

```bash
pytest -q tests/test_e2e.py         # 15 end-to-end tests
pytest -q tests/test_csv_source.py  # 4 unit tests of the CSV source
pytest -q tests/test_matrix.py      # 40 context × source combinations (several minutes)
AISEAM_MATRIX=yaml,opcua pytest -q tests/test_matrix.py   # only some context providers
```

| Suite | What it checks |
|---|---|
| End to end | KPI maths against an independent reference, versioning, a context change, an MCP round trip, the plant name, binding health and the three simulated faults, manual mapping, alarms over REST, MCP and MQTT |
| CSV source | S3 request signing against botocore, growing files, the long layout, time zones |
| Matrix | Every context provider with every source (CSV twice: folder and S3): KPIs, binding health and points |

Which features these tests cover, and which are still checked by hand only, is in the
[roadmap](../../roadmap/). Running them in continuous integration is part of
[milestone M1](../../roadmap/#milestone-m1).
