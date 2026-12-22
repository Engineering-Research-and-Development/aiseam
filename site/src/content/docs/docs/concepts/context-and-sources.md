---
title: "Context and sources"
description: "The two ports of AISEAM, context providers for structure and meaning and time-series sources for values, and how they are combined."
---

AISEAM has two ports, each with many adapters.

| Port | Gives AISEAM | Interface | Built-in adapters |
|---|---|---|---|
| **Context provider** | The structure and meaning of the plant: a tree of levels (site, line, cell, asset...) whose leaves are signals, with fields, units and semantics. | `snapshot(previous_version)` returns the nodes, the levels, the naming rule and a version. | `uns-kg`, `opcua`, `aas`, `ngsi-ld`, `yaml` |
| **Time-series source** | The values of the signals: history and latest value. | `bind(leaf, variables)`, `describe`, `read`, `last`, `read_many`, `probe` | `clawdite`, `influxdb`, `timescaledb`, `opcua-ha`, `kafka`, `ngsi-ld-temporal`, `csv` |

The interfaces are in `aiseam/adapters/base.py`. Every adapter is configured from the web console
(*Adapters*) or through the REST API (`/api/v1/adapters`), and can be tested before it is saved.

## The context tree

The context is a tree of paths such as `site/area/line-1/cell-a/robot-1/temperature`. Each level has a name
(the provider declares them: for example `line`, `cell`, `asset`), and the leaves are the signals:

- a **measurement** leaf holds numbers (one field, or several such as `acc-x`, `acc-y`, `acc-z`), with a unit;
- a **state** leaf holds states such as `RUNNING`, `IDLE` or `FAULT`.

Aggregations and alarm rules address leaves through **selectors** with wildcards: `+` matches one level and
`#` every level below. `line-1/+/+/temperature` selects the temperature of every asset of line 1.

## Several providers, one tree

Several context providers can be enabled at once. Their trees are merged into one; the console shows the
merged tree in *Context*, and `GET /api/v1/context/tree` returns it.

:::note
How overlapping or conflicting nodes from two providers are merged has not been validated yet: see
CTX-6 in the [roadmap](../../roadmap/).
:::

## Context changes

A provider reports a new version of the context when the plant changes: an asset added or removed, a signal
renamed. AISEAM picks the change up without restarting: it re-binds the new leaves, starts ingesting them,
and the generated REST routes and MCP tools follow. The UNS Knowledge Graph adapter uses ETags and a
change feed, so it only downloads what changed.

The simulated plant can show this live: the simulator control service adds or removes an asset
(`robot-9`) in every simulated system at once.

## Several sources, one plant

Several time-series sources can be enabled at once, in priority order. A leaf is bound to the first enabled
source that can serve it, unless:

- the context provider gives a **hint** (`source_hint`): the UNS Knowledge Graph adapter takes it from the
  graph, from the Clawdite descriptors or from an explicit `dataSource` on the leaf;
- the leaf has a **manual mapping**, which wins over hints and priority.

How each leaf is bound is described in [Binding and mapping](../binding/).
