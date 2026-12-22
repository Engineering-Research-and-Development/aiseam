---
title: "MCP for AI agents"
description: "The Model Context Protocol server of AISEAM: endpoint, tools, resources and per-KPI tools."
---

AISEAM serves an MCP endpoint at `/mcp` over **streamable HTTP**, stateless. Any MCP client can use it:

```json
{
  "mcpServers": {
    "aiseam": { "type": "http", "url": "http://localhost:8000/mcp" }
  }
}
```

`AISEAM_PUBLIC_URL` sets the address shown in the console and in the client configuration it proposes.

## General tools

They cover every KPI, whatever the plant.

| Tool | What it does |
|---|---|
| `context_schema` | Which plant this is (its display name) and the path convention: levels, naming rule, wildcards, number of series |
| `context_browse` | Children of a context node; leaves show fields, unit and semantics |
| `context_search` | Series found by words: name, path, unit, semantics (`temperature line-2`, `energy kWh`) |
| `get_history` | Raw history of one series, with statistics and downsampled points |
| `get_current` | Latest value of a series |
| `data_sources` | Which context providers and sources feed AISEAM, and the binding health |
| `list_functions` | Aggregation functions available now, with their parameters |
| `query_aggregate` | Compute an aggregation on the fly, without saving it |
| `list_aggregations` | The defined aggregations |
| `get_aggregation` | Stored results of an aggregation |
| `define_aggregation` | Create an aggregation; always with `dry_run=true` first, and a high cost must be confirmed |
| `delete_aggregation` | Delete an aggregation created by an agent |
| `job_status` | Status of a background job, such as a history rebuild |

The server's instructions tell agents to find paths with `context_search` or `context_browse` and never
guess them.

## Alarm tools

| Tool | What it does |
|---|---|
| `get_active_alarms` | Alarms in force, most severe first, with value, threshold, since when and who acknowledged them |
| `get_alarm_history` | Alarm transitions, newest first |
| `list_alarm_rules` | Rules: what each watches, its condition and severity, how many alarms it has in force |
| `define_alarm_rule` | Create a rule; always with `dry_run=true` first |
| `acknowledge_alarm` | Acknowledge alarms by id, only when the user asks for it |

## Per-KPI tools

Each aggregation can also get its own tool, `agg__<name>`, described with the aggregation's title,
description and definition. The list changes at runtime, and clients are told (`list_changed`).

Long tool lists make agents pick the wrong tool more often, so `AISEAM_MCP_KPI_TOOLS` limits them:

| Value | Per-KPI tools |
|---|---|
| `all` (default) | one per aggregation |
| `tagged` | only for the aggregations tagged `mcp-tool` |
| `none` | none: agents use `get_aggregation` |

## Resources

| Resource | Content |
|---|---|
| `aiseam://context/schema` | Context schema |
| `aiseam://functions` | Aggregation functions |
| `aiseam://aggregations` | Aggregation definitions |
| `aiseam://aggregations/{name}` | One aggregation |
| `aiseam://alarms/active` | Alarms in force |

## What agents can change

Agents can create aggregations and alarm rules, always after a dry run, and acknowledge alarms. Aggregations
created by agents expire after a time to live (7 days by default) and are the only ones agents can delete;
the ones created by people are managed in the console.

## Try it in the console

The *MCP* page of the web console shows the endpoint, the client configuration, the tools and resources as a
real MCP client lists them, and a playground that calls any tool through the MCP server.

:::note[Validation]
The MCP server is tested end to end against the simulated plant. Interoperability with several MCP clients
and an evaluation of how well agents use the tools are planned in
[milestone M3](../../roadmap/#milestone-m3).
:::
