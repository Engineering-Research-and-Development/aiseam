---
title: "Web console"
description: "The AISEAM web console: pages, layout and the live wiring diagram."
---

The web console is served by AISEAM at `/`. It is plain HTML, CSS and JavaScript (`aiseam/web`), with no
build step, and it uses the same REST API as any other client.

It is a light, dense operator console. Petrol is the primary colour and orange the accent; strong colour is
kept for state: square indicator lamps (green answering, amber stale, red error, hatched not bound) and the
four alarm priorities. It is responsive: three columns on wide screens, one column on tablets and phones.

## Pages

| Page | What it shows |
|---|---|
| Overview | The plant's name and the live diagram *How it is wired now*: context providers, sources, aggregations, alarm rules and outputs, each clickable |
| Adapters | Context providers and sources: add, test, order, enable; presets; plug-in reload |
| Context | The plant tree, merged from the providers in use; *Alarm on this signal* |
| Binding | Binding health (one lamp per signal), the mapping, manual mapping, simulated faults |
| Aggregations | Definitions with their generated route and MCP tool, results, versions, dry run |
| Alarms | Alarms in force, history, rules and the rule editor with a preview, MQTT output |
| API | The REST routes, static and generated |
| MCP | Endpoint, client configuration, tools, resources and a playground |
| Jobs | Background jobs, such as history rebuilds |

![Overview of a running AISEAM instance](../../../../../../docs/screenshots/home.png)

![Aggregation page: definition, generated route and MCP tool, results](../../../../../../docs/screenshots/aggregation.png)

![Alarm rule editor with a preview of what the rule would say now](../../../../../../docs/screenshots/alarm_editor.png)

:::note[Validation]
The console has been tried by hand on the simulated plant. Browser tests and an accessibility audit are
planned in milestones [M1](../../roadmap/#milestone-m1) and [M4](../../roadmap/#milestone-m4).
:::
