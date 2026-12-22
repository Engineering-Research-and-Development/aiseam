---
title: "Alarms"
description: "Alarm rules on signals and on aggregations, the ISA-18.2 life cycle, and delivery over REST, MCP and MQTT."
---

A **rule** watches either the signals that a path or selector matches (one alarm per signal) or the groups of
an aggregation, on the window in progress or on the last complete one (one alarm per group).

## Rules

| Field | Meaning |
|---|---|
| `target` | `signal` or `aggregation` |
| `select`, `field` | Signal rules: a path or selector, and one field when the leaves have several |
| `aggregation`, `window` | Aggregation rules: the aggregation, and `current` or `last_complete` window |
| `condition` | `gt`, `ge`, `lt`, `le`, `eq`, `ne` (numbers, or states such as `FAULT` with `eq` and `ne`), or `stale`: no new value for `stale_s` seconds |
| `threshold` | The limit: a number, or a state |
| `delay_s` | The condition must hold this long before the alarm fires |
| `deadband` | To clear, the value must be back past the limit by this much, so the alarm does not chatter |
| `severity` | `critical`, `high`, `medium`, `low`, shown by colour and letter |
| `message` | Text for operators; `{subject}`, `{value}`, `{unit}` and `{threshold}` are replaced |

```json
{
  "name": "press_temperature_high",
  "title": "Press temperature high",
  "target": "signal",
  "select": "site/area/+/+/+/temperature",
  "condition": "gt",
  "threshold": 70,
  "delay_s": 30,
  "deadband": 2,
  "severity": "high",
  "message": "{subject} at {value} {unit}"
}
```

Rules are evaluated after every ingestion cycle on the latest values, with no extra reads from the sources.
*Alarm on this signal* (Context page) and *Alarm on this aggregation* (aggregation page) open the rule editor
pre-filled, with a **preview** of what the rule would say right now (`POST /api/v1/alarms/rules/preview`).

## Life cycle (ISA-18.2)

An alarm is *active, not acknowledged*; then either *active, acknowledged* or *back to normal, not
acknowledged*. It leaves the list of alarms in force once it is both back to normal and acknowledged. Every
transition is kept in the alarm history.

## Delivery

| Output | How |
|---|---|
| REST | `GET /api/v1/alarms` (filters: severity, rule, subject, unacknowledged), `GET /api/v1/alarms/history`, `POST /api/v1/alarms/ack`; rules under `/api/v1/alarms/rules` |
| MCP | `get_active_alarms`, `get_alarm_history`, `list_alarm_rules`, `define_alarm_rule` (dry run first), `acknowledge_alarm`; resource `aiseam://alarms/active` |
| MQTT | See below |

### MQTT topics

| Topic | Content |
|---|---|
| `aiseam/alarms/active/{rule}/{subject}` | One retained message per alarm in force, emptied when it ends. Subscribe to `aiseam/alarms/active/#` to get every alarm in force at once. |
| `aiseam/alarms/events` | Every transition |
| `aiseam/alarms/summary` | Counts |
| `aiseam/alarms/status` | `online` / `offline` (last will) |

The broker, the topic prefix, the QoS and the credentials are set in *Alarms › API, MCP and MQTT* or with
`PUT /api/v1/alarms/mqtt`. With `run_all.py`, the alarms go to the broker it starts on port 1883; in
production, point AISEAM at the broker the plant already runs.

:::note[Not there yet]
Shelving, suppression by state and escalation are planned in
[milestone M4](../../roadmap/#milestone-m4). Acknowledgement is not authenticated yet.
:::
