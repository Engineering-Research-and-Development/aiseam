---
title: "Aggregations"
description: "How AISEAM ingests values into one-minute partials and computes KPIs as versioned definitions over windows and plant levels."
---

An **aggregation** is a KPI defined in the plant's terms: which signals (a selector over the context), which
function, over which windows, grouped by which level. AISEAM keeps its results up to date and serves them
over REST and MCP.

## From raw points to partials

Every ingestion cycle (every 10 seconds by default) reads the new points of each bound series from its
source, from a per-series watermark, and turns them into **one-minute mergeable partials**: count, sum, sum
of squares, minimum, maximum, first and last value, time-weighted area (last observation carried forward),
counter increase with resets, and time spent in each state. On first start, and for a new series, AISEAM reads
an initial history (24 hours by default).

Every function is computed from these partials, so the same function works on one series or on a group of
series, over any window, without reading the sources again.

## Functions

| Function | For | Result |
|---|---|---|
| `count` | numbers | Number of samples received |
| `sum` | numbers | Sum of the sampled values |
| `avg` | numbers | Arithmetic mean of the samples |
| `min`, `max` | numbers | Minimum, maximum value |
| `stddev` | numbers | Standard deviation (population) |
| `twa` | numbers | Time-weighted average |
| `first`, `last` | numbers | First, last value in the window |
| `delta` | counters | Counter increase, aware of resets |
| `duration_in` | states | Seconds spent in the given state |
| `ratio_in` | states | Percentage of time spent in the given state |
| `transitions` | states | Number of state changes (into the given state, if any) |

`GET /api/v1/functions` and the MCP tool `list_functions` list the functions available now, plug-ins
included. New functions can be added as [plug-ins](../../adapters/plugins/).

## Windows

| Window | Definition | Example |
|---|---|---|
| Fixed | `{"type": "fixed", "size": "15m"}` | every 15 minutes |
| Calendar | `{"type": "calendar", "unit": "day"}` (`day`, `week`, `month`) | per day, in the plant's time zone |
| Shift | `{"type": "shift"}`, optionally with `shifts` | morning 06:00–14:00, afternoon 14:00–22:00, night 22:00–06:00 |
| Rolling | `{"type": "rolling", "size": "15m", "step": "5m"}` | the last 15 minutes, every 5 minutes |

Calendar and shift windows take a time zone (`tz`). Shifts can cross midnight, and are aware of daylight
saving time.

## A definition

```json
{
  "name": "line_energy_per_shift",
  "title": "Energy used per shift and line",
  "select": "site/area/+/+/+/energy",
  "function": "delta",
  "window": { "type": "shift" },
  "group_by": "line",
  "backfill": "1d",
  "refresh_s": 60
}
```

| Field | Meaning |
|---|---|
| `name` | Identifier: lowercase letters, digits, underscore. It names the REST route and the MCP tool. |
| `select` | Context selector (`+` one level, `#` every level below). |
| `field` | One field, when the leaves have several (for example `acc-x`). |
| `function`, `params` | The function, and its parameters (`{"state": "RUNNING"}` for the state functions). |
| `window` | One of the windows above. |
| `group_by` | `none`, `series`, or a level of the context (`line`, `asset`...). |
| `backfill` | How much history to compute when the aggregation is created or changed. |
| `refresh_s` | How often the results are brought up to date (10 s to 1 day). |
| `unit`, `tags` | Unit of the result; tags (the tag `mcp-tool` gives the KPI its own MCP tool in `tagged` mode). |

## Derived aggregations

A **derived** aggregation combines other aggregations through a safe formula:

```json
{
  "name": "kwh_per_running_hour",
  "type": "derived",
  "title": "kWh per machine-hour in production",
  "expression": "energy / (running / 3600)",
  "inputs": { "energy": "line_energy_per_shift", "running": "line_running_per_shift" },
  "unit": "kWh/h"
}
```

Formulas allow numbers, the input names, `+ - * / ** %`, parentheses, and the functions `min`, `max`,
`abs`, `round` and `if_null`. There are no attributes, no indexing and no other calls: the formula is
evaluated by AISEAM, never executed as code.

## Dry run, versions and recomputation

- **Dry run** (`POST /api/v1/aggregations/plan`, or `dry_run=true` in MCP): checks the definition against the
  context (for example, that the function suits the kind of signals selected) and estimates its cost
  before anything is saved. `POST /api/v1/aggregations/preview` computes it on the fly.
- **Versions:** every change creates a new version of the definition; the history is rebuilt in a
  background job (`GET /api/v1/jobs`).
- **Recomputation:** `POST /api/v1/aggregations/{name}/recompute` rebuilds the results.

Aggregations created by agents through MCP expire after a time to live (`ttl_hours`, 7 days by default).
