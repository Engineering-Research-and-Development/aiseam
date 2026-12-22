---
title: "REST API"
description: "The static REST API of AISEAM and the routes it generates at runtime for every series and every aggregation."
---

AISEAM serves a REST API under `/api/v1`, documented in Swagger UI at `/docs` of a running instance. It has
two parts.

## Static routes

Always present, grouped by tag. The [REST API reference](../../api/) on this site lists them, generated from
the OpenAPI document of the service.

| Tag | What it covers |
|---|---|
| Status | Health, events, background jobs, ingestion settings, the plant's display name, the list of all routes |
| Adapters | Adapter types (built-in and plug-ins), instances, priority, tests, presets |
| Context | Schema, tree, search, selector resolution, how leaves are bound |
| Binding health | Mapping, manual mappings, mapping tests, health probe and its settings |
| Series | Raw history and latest value of a series, read live from its source |
| Functions | The function catalogue, plug-in reload |
| Aggregations | Definitions, dry run, preview, results, recomputation |
| Alarms | Alarms in force, history, acknowledgement, rules, rule preview, MQTT output |
| MCP | Tools and resources as listed by a real MCP client; a tool call through the MCP server |
| Simulators | The simulated plant only: systems, asset added or removed, simulated faults |

## Generated routes

These routes change at runtime: they appear and disappear when the context tree, the adapters or the
aggregations change, and Swagger UI shows them as they are.

| Route | Content |
|---|---|
| `GET /api/v1/data/{path}` | History of one series |
| `GET /api/v1/data/{path}/current` | Latest value of one series |
| `GET /api/v1/agg/{name}` | Results of one aggregation, with its definition in the description |

`GET /api/v1/routes` lists every route, static and generated.

## Behaviour

- **History** is downsampled with LTTB to the number of points asked for (`max_points`), so a chart keeps its
  shape; states are returned as segments.
- **Source failures** at query time are answered with `502` and the source's own code (`404`, `503`, an SQL
  error...) instead of `500`.
- **Long operations** (rebuilding the history of an aggregation) run as background jobs:
  `GET /api/v1/jobs/{job_id}`; `GET /api/v1/events` returns the event log.

:::caution
The REST API has no authentication yet. Put AISEAM behind a reverse proxy or an identity provider before
exposing it: see [Configuration and deployment](../../architecture/configuration/).
:::
