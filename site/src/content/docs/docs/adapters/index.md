---
title: "Built-in adapters"
description: "The context providers and time-series sources that come with AISEAM, and how each one is configured."
---

Every adapter is added, tested, ordered and enabled from the web console (*Adapters*) or through
`/api/v1/adapters`. `GET /api/v1/adapters/types` lists the adapter types available, plug-ins included, with
their configuration fields; `POST /api/v1/adapters/test-config` tries a configuration before it is saved.

## Context providers

| Type | Reads | Standard or protocol |
|---|---|---|
| `uns-kg` | A UNS knowledge graph: a semantic catalogue that maps the plant into a Unified Namespace. It can say where each signal's history lives (`dataSource`, or Clawdite descriptors). | REST, ETag, change feed |
| `opcua` | The objects of an OPC UA address space (optionally from a root browse path): objects become levels, variables become signals, with their engineering units. | OPC UA (IEC 62541) |
| `aas` | Shells and submodels of an Asset Administration Shell repository, including the IDTA Time Series submodel. | AAS API v3 (IEC 63278) |
| `ngsi-ld` | Entities and their attributes from an NGSI-LD context broker. | ETSI NGSI-LD |
| `yaml` | A plant model written by hand in a YAML file. | YAML |

## Time-series sources

| Type | Reads | Standard or protocol |
|---|---|---|
| `clawdite` | Factory entities with their measurement and state descriptors, from the Clawdite Orchestrator and HDM. | Clawdite REST |
| `influxdb` | Measurements, tags and fields. | InfluxDB v1 query API (InfluxQL) |
| `timescaledb` | Tables of a TimescaleDB or PostgreSQL database; hypertables are used when the extension is there. | PostgreSQL |
| `opcua-ha` | The history of OPC UA variables. | OPC UA Historical Access |
| `kafka` | Topics and keys; history read from offsets by time. | Kafka protocol |
| `ngsi-ld-temporal` | Attribute history from the temporal API of an NGSI-LD broker. | ETSI NGSI-LD temporal API |
| `csv` | CSV files in a folder or in an S3-compatible bucket. See [CSV files and S3](csv/). | CSV, S3 (AWS Signature V4) |

Each source has a **rule**: templates that turn a context leaf into a point on that source. See
[Binding and mapping](../concepts/binding/) for the template variables and the mapping view.

## Presets

`GET /api/v1/presets` lists ready-made combinations of context providers and sources, and
`POST /api/v1/presets/{id}/apply` replaces the current ones with a preset. The `default` preset reads the
context from the UNS Knowledge Graph and the history from Clawdite, InfluxDB, TimescaleDB and CSV files on
S3.

:::note[Validation]
Every adapter is tested against a simulator of its system, in a matrix of every context provider with every
source. Kafka has been tested against a wire-protocol simulator only, and TimescaleDB on PGlite. Validation
against real products is [milestone M2](../roadmap/#milestone-m2).
:::

Clawdite is listed in the AI-on-demand platform catalogue as
[Human Digital Twin Core Infrastructure](https://www.ai4europe.eu/research/ai-catalog/human-digital-twin-core-infrastructure-hdt).
