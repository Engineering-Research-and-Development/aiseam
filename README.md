<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/logo/aiseam-logo-dark.svg">
    <img alt="AISEAM: Agent-ready Industrial Semantic Engine for Aggregated Metrics" src="docs/logo/aiseam-logo.svg" width="560">
  </picture>
</p>

<p align="center">
  <b>Semantic aggregation of industrial time series, served to people over REST and to AI agents over MCP.</b>
</p>

<p align="center">
  <img alt="Python 3.12+" src="https://img.shields.io/badge/python-3.12%2B-0b3a4a?logo=python&logoColor=white">
  <img alt="FastAPI" src="https://img.shields.io/badge/REST-FastAPI-0b3a4a?logo=fastapi&logoColor=white">
  <img alt="MCP server" src="https://img.shields.io/badge/MCP-streamable%20HTTP-0b3a4a">
  <img alt="Alarms on MQTT" src="https://img.shields.io/badge/alarms-MQTT-0b3a4a?logo=mqtt&logoColor=white">
  <img alt="Status: proof of concept" src="https://img.shields.io/badge/status-proof%20of%20concept-e85d04">
  <a href="LICENSE"><img alt="License: AGPL v3" src="https://img.shields.io/badge/License-AGPL_v3-blue.svg"></a>
  <a href="https://engineering-research-and-development.github.io/aiseam/"><img alt="Website" src="https://img.shields.io/badge/Website-documentation-0b6e99.svg"></a>
</p>

---

**AISEAM** works out what each plant signal means from the plant's own model, then computes and serves
aggregates (KPIs) defined in those terms.

It binds **plant context** (a UNS knowledge graph, an AAS repository, an OPC UA address space, an NGSI-LD
broker or a YAML file) to **time series** (Clawdite, InfluxDB, TimescaleDB, OPC UA historical access,
Kafka, the NGSI-LD temporal API, CSV files in a folder or in an S3-compatible bucket). It materialises
**user-defined KPIs** and serves them through a **REST API and an MCP server that are generated at
runtime**: people and applications use the API, AI agents use MCP. **Alarm rules** on single signals or on
KPIs raise alarms that are served by the same API and MCP server and published on **MQTT topics**.

Every adapter is plug and play from the web console: change the context provider or the source and AISEAM
re-binds, re-ingests and recomputes the KPI histories by itself, without restarting.

![Overview of a running AISEAM instance](docs/screenshots/home.png)

## Highlights

- **Any context × any source.** Five context providers and seven time-series sources, combined freely:
  a leaf of the plant model is bound to a source through name templates, not hard-coded addresses.
- **KPIs as data.** Aggregations are versioned JSON definitions (fixed, calendar, shift or rolling
  windows, grouped by any plant level), computed from mergeable one-minute partials and kept up to date.
- **Agent-ready.** An MCP server with tools to find signals by meaning, read values, compute on the fly
  and define new KPIs (dry run first). Each KPI can also get its own tool.
- **Generated REST API.** Every aggregation gets its own route, documented in Swagger UI.
- **Alarms.** Rules on signals or on KPIs with delay, deadband and priorities, an ISA-18.2 life cycle, and
  delivery over REST, MCP and retained MQTT topics.
- **Binding health.** Every signal the context declares is probed on its source, so a mismatch between
  the plant model and the data shows up at once, with the source's own answer (`404`, `503`, SQL error...).
- **Batteries included.** A deterministic simulated plant served by simulators of every supported
  system, so the whole stack runs on a laptop and the tests can check every number.

## Quick start

### Locally

Requirements: Python 3.12+ and, for the TimescaleDB simulator, Node.js 18+.

```bash
git clone https://github.com/Engineering-Research-and-Development/aiseam.git
cd aiseam
pip install -r requirements.txt
python run_all.py            # simulated plant systems + AISEAM
python run_all.py --reset    # start AISEAM from scratch (deletes its database and saved adapters)
```

| What | Where |
|---|---|
| Web console | http://localhost:8000 |
| Swagger UI (static and generated routes) | http://localhost:8000/docs |
| MCP endpoint (streamable HTTP) | http://localhost:8000/mcp |
| Alarms on MQTT | `mosquitto_sub -h localhost -t 'aiseam/alarms/#' -v` |
| Simulator control (add/remove an asset, simulated faults) | http://localhost:8010/docs |

The TimescaleDB simulator runs on [PGlite](https://pglite.dev) (PostgreSQL compiled to WebAssembly);
on first start `npm install` runs in `sims/pglite`. Without Node.js, set `SIM_PG_DSN` to a real
PostgreSQL or TimescaleDB, otherwise the TimescaleDB source is skipped.

### With Docker

```bash
docker compose up --build
```

Docker Compose runs the simulators, AISEAM and a real `timescale/timescaledb` image instead of PGlite.

### Connect an AI agent

Point any MCP client at the streamable HTTP endpoint:

```json
{
  "mcpServers": {
    "aiseam": { "type": "http", "url": "http://localhost:8000/mcp" }
  }
}
```

The *MCP* page of the web console shows the same configuration, the list of tools and a playground that
calls them through a real MCP client.

### The default setup

Out of the box, AISEAM reads the context from the UNS Knowledge Graph and the history from Clawdite, with
InfluxDB, TimescaleDB and CSV exports in an S3-compatible bucket next to it to show several time-series
sources at once. The graph says where each signal's history lives (`dataSource` on the leaf): the 8 energy
meters bind to InfluxDB, the 8 operator wearable signals to TimescaleDB, the 4 robot vibration signals to
the CSV files on S3 and the other 16 machine signals to Clawdite.

Any other combination is set up in *Adapters* by adding, ordering and enabling context providers and
sources; `POST /api/v1/presets/{id}/apply` switches to one of the ready-made combinations. The alarms go
to the MQTT broker on port 1883 that `run_all.py` starts next to the simulators; in production, point
AISEAM at the broker the plant already runs.

## How it works

```mermaid
flowchart LR
    ctx["<b>Context providers</b><br/>UNS Knowledge Graph · OPC UA<br/>AAS · NGSI-LD · YAML file"]
    src["<b>Time-series sources</b><br/>Clawdite · InfluxDB · TimescaleDB<br/>OPC UA HA · Kafka · NGSI-LD temporal<br/>CSV files (folder or S3)"]
    core["<b>AISEAM</b><br/>binding by template<br/>↓<br/>one-minute mergeable partials<br/>↓<br/>aggregations (KPIs)<br/>↓<br/>alarm rules"]
    rest["<b>REST API</b><br/>people and applications"]
    mcp["<b>MCP server</b><br/>AI agents"]
    mqtt["<b>MQTT topics</b><br/>alarms"]
    ctx -->|structure and meaning| core
    src -->|values| core
    core --> rest
    core --> mcp
    core --> mqtt
    classDef aiseam fill:#0b3a4a,stroke:#0b3a4a,color:#ffffff
    classDef output stroke:#e85d04,stroke-width:2px
    class core aiseam
    class rest,mcp,mqtt output
```

### Adapters

Two ports, many adapters (`aiseam/adapters/base.py`):

| Port | Interface | Built-in adapters |
|---|---|---|
| Context provider | `snapshot(previous_version)` returns the nodes, levels, naming rule and a version | `uns-kg`, `opcua`, `aas`, `ngsi-ld`, `yaml` |
| Time-series source | `bind(leaf, variables)`, `describe`, `read`, `last`, `read_many`, `probe` | `clawdite`, `influxdb`, `timescaledb`, `opcua-ha`, `kafka`, `ngsi-ld-temporal`, `csv` |

### Binding by template

Each source turns a context leaf into its native address with templates over the leaf variables:
`{path}`, `{name}`, `{parent}`, `{asset}`, `{signal}`, `{level.line}`, and provider attributes such as
`{clawdite.entityId}`. Because templates only need names, any context provider works with any source. A
leaf is bound to the first enabled source, in priority order, that can serve it. A provider can suggest
one with the `source_hint` attribute (the UNS KG adapter takes it from the graph: Clawdite descriptors,
or an explicit `dataSource`).

### Computation

Raw points become one-minute mergeable partials: n, sum, sum of squares, min, max, first/last,
time-weighted area (LOCF), counter increase with resets, and time per state. Aggregations are versioned
JSON definitions with fixed, calendar, shift (across midnight, DST-aware) or rolling windows, grouped by
any context level. Derived aggregations combine others through a safe formula. New base functions can be
added as plug-ins (see [Plug-ins](#plug-ins)).

### MCP for AI agents

13 general tools cover every KPI: find signals by meaning (`context_search`, `context_browse`), read raw
or current values, compute on the fly (`query_aggregate`), read stored results (`get_aggregation`) and
define new KPIs with a dry run first (`define_aggregation`). Five more tools cover the alarms. Each KPI can
also get its own `agg__<name>` tool. Long tool lists make agents pick the wrong tool more often, so
`AISEAM_MCP_KPI_TOOLS` limits them: `all` (default), `tagged` (only KPIs tagged `mcp-tool`) or `none`.

The MCP tool `context_schema` also returns the plant's display name, so an agent knows which plant it is
talking about. The name is set from the Overview, with `PUT /api/v1/plant {"name": "..."}`, or with
`AISEAM_PLANT_NAME` at first start.

### Alarms

A rule watches either the signals a path or selector matches (one alarm per signal) or the groups of an
aggregation, on the window in progress or the last complete one (one alarm per group).

- **Conditions:** greater/less than (or equal), equal or different (numbers or states such as `FAULT`),
  and *no new value for N seconds*.
- **Delay** makes the condition hold before the alarm fires; **deadband** keeps it active until the value
  is back past the limit by that much, so it does not chatter.
- **Priorities:** critical, high, medium, low, shown by colour and letter.
- **Life cycle (ISA-18.2):** an alarm is *active, not acknowledged*, then *active, acknowledged* or *back
  to normal, not acknowledged*, and it leaves the list once it is both back to normal and acknowledged.

Rules are evaluated after every ingestion cycle on the latest values, with no extra reads from the
sources. *Alarm on this signal* (Context page) and *Alarm on this aggregation* (aggregation page) open the
rule editor pre-filled, with a preview of what the rule would say right now.

| Output | How |
|---|---|
| REST | `GET /api/v1/alarms` (filters: severity, rule, subject, unacked), `GET /alarms/history`, `POST /alarms/ack`, rules under `/alarms/rules` with `POST /alarms/rules/preview` as a dry run |
| MCP | `get_active_alarms`, `get_alarm_history`, `list_alarm_rules`, `define_alarm_rule` (dry run first), `acknowledge_alarm`; resource `aiseam://alarms/active` |
| MQTT | `aiseam/alarms/active/{rule}/{subject}` retained, one per alarm, emptied when it ends (subscribe to `aiseam/alarms/active/#` to get every alarm in force at once); `aiseam/alarms/events` every transition; `aiseam/alarms/summary` counts; `aiseam/alarms/status` online/offline (last will). Broker, prefix, QoS and credentials are set in *Alarms › API, MCP and MQTT* or with `PUT /api/v1/alarms/mqtt` |

### Mapping

*Binding › Mapping* shows how the context is mapped onto the sources. Each source has its rule (its
templates: e.g. measurement `{signal}` and tag `asset` = `{asset}` for InfluxDB) and the list of leaves
bound to it, each with the **point** in the source's own terms: `energy WHERE asset='press-2'`,
`entity a7d5188c… · descriptor Vibration`, `ns=2;s=…`, `topic telemetry.energy · key press-2`. Selecting a
leaf shows the whole chain: the context variables used, why this source was chosen (context hint or
priority order), each template rendered for that leaf, the point, the series made from each field, and
the source's last answer with the request it was given. `GET /api/v1/binding/map` and
`/binding/map/leaf?path=` return the same data.

**Manual mapping.** Any leaf, bound or not, can be mapped by hand (*Edit mapping*): pick the source, then
either keep that source's rule or type the point in the source's own address fields. *Fill from the rule*
proposes the point the rule would find; *Test* asks the source for that point without saving anything;
*Save as manual mapping* re-binds at once; *Revert to automatic* hands the leaf back to the rules. Manual
mappings are kept across restarts and win over context hints and priority order. API:
`GET/PUT/DELETE /api/v1/binding/overrides` and `POST /api/v1/binding/map/test`.

![Manual mapping of one leaf](docs/screenshots/mapping_manual.png)

### Binding health

Every leaf the context declares is probed on its bound source (one `last` value per leaf, in parallel;
every 60 s and at once when the context or the adapters change). The probe records the source's own
answer: the HTTP status for REST sources (`200 OK`, `404 Not Found`, `503 Service Unavailable`), the OPC UA
status code, the SQL error, `timeout` or `unreachable`.

| State | Meaning |
|---|---|
| *answering* | the source returns recent values |
| *stale* | the source answers, but the last value is older than the threshold |
| *no values* | the source answers, but has nothing for that leaf |
| *error* | the call failed |
| *not bound* | no source has the signal (the bind or describe failure is kept) |

The *Binding health* page shows one window per asset and one lamp per signal, the leaves table with
request, latency and last value, a per-leaf history, per-source latency and the probe settings. The MCP
tool `data_sources` returns the same summary to agents. If a source fails at query time, REST answers
`502` with the source's code instead of `500`.

To see misalignment without breaking anything, the *Simulated faults* panel can make the context declare
a signal no source has (*not bound*), re-create an asset in the source under a new id (*error*, `404` on
its leaves), or take a source down (*error*, `503` everywhere). *Clear all faults* restores the plant.
The first fault is played by the UNS Knowledge Graph simulator and the other two by the Clawdite simulator,
so the panel offers each one only while an adapter of that type is in use.

![Binding health with two simulated faults](docs/screenshots/binding_faults.png)

### CSV files and S3

The `csv` source reads CSV files from a folder or from an S3-compatible bucket (AWS S3, MinIO, Ceph,
Wasabi...: ListObjectsV2 and GetObject signed with AWS Signature V4, or anonymous; read-only access is
enough). The file template is rendered for each leaf and may end in a wildcard, so daily files work:
`{asset}/{signal}/*.csv` binds `robot-1/vibration` to every `robot-1/vibration/2026-12-21.csv`.

- **Layouts:** *wide* (a timestamp column and one column per field, the unit in brackets in the header,
  `acc_x [m/s²]`) and *long* (a row per value, with a tag column matched by a key template such as
  `{asset}.{signal}`, and an optional field column).
- **Timestamps** in Unix ms, Unix s or ISO 8601 are detected; naive times are read in the configured time zone.
- **Incremental reads:** files named by date are skipped outside the requested range, parsed files are
  cached, and a file that only grew is read from where the last read stopped (a `Range` request on S3).

In the simulated plant, the CSV exports are written to `data/csv` (today's files grow every 15 s) and the
same folder is served as bucket `plant-data` on port 9000 (demo credentials: access key `aiseam`, secret
`aiseam-secret`). Files can also be uploaded there with any S3 client:
`aws --endpoint-url http://localhost:9000 s3 cp export.csv s3://plant-data/...`.

### Plug-ins

- **Adapters:** drop a file in `plugins/adapters/` and press *Reload adapter plugins* (or set
  `AISEAM_ADAPTER_PLUGINS` to another folder). `plugins/adapters/csv_folder.py` is a minimal working example.
- **Aggregation functions:** a `.py` file with a `FUNCTIONS` list in the folder set by `AISEAM_PLUGINS`
  (default `aiseam/plugins/`), reloaded with `POST /api/v1/functions/reload`. `plugins/kpi_examples.py` is
  an example: start AISEAM with `AISEAM_PLUGINS=plugins` to load it.

## Web console

A light, dense operator console with no build step (plain HTML, CSS and JavaScript in `aiseam/web`). Petrol
`#0b3a4a` is the primary colour and orange `#e85d04` the accent; strong colour is kept for state only:
square indicator lamps (green answering, amber stale, red error, hatched not bound) and the alarm
priorities. All colours are tokens at the top of `aiseam/web/styles.css`. It is responsive: three columns
on wide screens, one column on tablets and phones.

The Overview diagram *How it is wired now* is live and clickable: context providers open the context,
each source opens the binding health of its signals, aggregations and alarm rules open their details, and
the outputs open the REST, MCP and MQTT pages.

| | |
|---|---|
| ![Context](docs/screenshots/context.png) **Context:** the plant tree, merged from the providers in use | ![Binding health](docs/screenshots/binding.png) **Binding health:** one lamp per signal |
| ![Aggregation](docs/screenshots/aggregation.png) **Aggregation:** definition, generated route and MCP tool, results | ![Alarms](docs/screenshots/alarms.png) **Alarms in force,** most severe first |
| ![Adapters](docs/screenshots/adapters.png) **Adapters:** plug and play context providers and sources | ![MCP](docs/screenshots/mcp.png) **MCP:** endpoint, client configuration, tools and playground |

## Configuration

AISEAM is configured from the web console; these environment variables set the defaults.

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

## Simulated plant

Every simulator serves the same deterministic plant (`sims/plant.py`): two lines with robots, presses and
operators, where every value is a pure function of asset, signal and time. Any context × source
combination therefore yields the same KPIs, and the tests compare them with a recomputation straight from
the generator.

| System | Port | Protocol |
|---|---|---|
| UNS Knowledge Graph | 8001 | REST (ETag, change feed) |
| Clawdite (Orchestrator + HDM) | 8002 | Clawdite v0.4 REST |
| AAS repository | 8003 | AAS API v3 (shells, submodels, IDTA Time Series) |
| NGSI-LD broker + temporal | 8004 | ETSI NGSI-LD |
| InfluxDB | 8086 | v1 `/query` (InfluxQL subset) |
| OPC UA server | 4840 | OPC UA with historical access (asyncua) |
| Kafka | 9092 | Kafka wire protocol (ApiVersions, Metadata, ListOffsets, Fetch) |
| TimescaleDB / PostgreSQL | 5432 | PostgreSQL wire protocol (PGlite, or a real server) |
| CSV files + S3 storage | 9000 | CSV exports in `data/csv`, served as an S3-compatible bucket (ListObjectsV2, GetObject with Range, PutObject, SigV4) |
| MQTT broker | 1883 | MQTT 3.1.1 (amqtt): receives AISEAM's alarms |
| Control | 8010 | add/remove an asset (robot-9) in every system, simulated faults |

## Tests

With `run_all.py` running:

```bash
pytest -q tests/test_e2e.py         # 15 tests: KPI maths vs an independent reference, versioning,
                                    # context change, MCP round trip, plant name, binding health and
                                    # the three simulated faults, manual mapping, alarms over REST, MCP and MQTT
pytest -q tests/test_csv_source.py  # 4 unit tests of the CSV source (S3 signing vs botocore,
                                    # growing files, long layout, time zones)
pytest -q tests/test_matrix.py      # 40 context × source combinations (CSV twice: folder and S3),
                                    # KPIs, binding health and points (several minutes)
AISEAM_MATRIX=yaml,opcua pytest -q tests/test_matrix.py   # only some context providers
```

## Repository layout

```
aiseam/            the service: FastAPI app, catalog, ingestion, aggregations, alarms, MCP server
  adapters/        context providers and time-series sources
  web/             the web console (HTML, CSS, JavaScript; IBM Plex fonts)
sims/              simulators of every supported system, all serving one deterministic plant
plugins/           example plug-ins (an adapter, aggregation functions)
tests/             end-to-end, unit and matrix tests
scripts/           adapter smoke test, roadmap and OpenAPI generators
docs/              logo, screenshots and the roadmap (roadmap.yml)
site/              website and documentation (Astro + Starlight, GitHub Pages)
run_all.py         starts the simulators and AISEAM locally
```

## Project website

The website and documentation are at <https://engineering-research-and-development.github.io/aiseam/>. They live in `site/` (Astro + Starlight) and are
published on the repository's GitHub Pages site by the `.github/workflows/pages.yml` workflow, on every push to `main` that touches `site/`,
`docs/` or this README. The repository setting *Pages → Build and deployment → Source* must be set to
**GitHub Actions**. The site needs **Node.js 22.23 or later**.

```bash
cd site
npm install
npm run dev        # http://localhost:4321/
npm run build      # static output in site/dist
```

The roadmap on the website and the [Roadmap](#roadmap) section below are both built from `docs/roadmap.yml`:
after editing it, run `python scripts/build_roadmap.py` to update this README (the workflow fails if it is
out of date). The REST API reference on the website is generated from `site/public/openapi/aiseam-api.json`;
regenerate it whenever the static API changes, and commit the result:

```bash
python scripts/export_openapi.py   # needs the Python dependencies; no simulator or database needed
```

To serve the site from a custom domain, set `SITE_URL` (for example `https://aiseam.example.org`) and
`SITE_BASE=/` in the workflow's build step. Content guidelines are in `site/README.md`.

## Status and limitations

AISEAM is a proof of concept. Known limits:

- Outputs are the REST API, the MCP server and the alarms on MQTT; writing KPIs back into other systems
  (UNS, Clawdite, a context broker) is not implemented.
- The mapping between context and sources comes from templates, hints given by the context provider or
  manual mappings: AISEAM does not yet discover the series a source holds and propose the mapping by itself.
- Alarms: no shelving, suppression by state or escalation yet.
- **No authentication** on REST, MCP or alarm acknowledgement: put AISEAM behind a reverse proxy or an
  identity provider before exposing it.
- Storage is embedded DuckDB. The logical schema (mergeable one-minute partials) maps onto TimescaleDB with
  continuous aggregates for larger deployments.
- Kafka was tested against the wire-protocol simulator, not a real broker; TimescaleDB on PGlite (plain
  PostgreSQL SQL; hypertables are used when the extension exists).
- The Docker Compose setup has not been verified end to end yet; `run_all.py` is the tested way to run it.

All of these, and the validation of every feature, are covered by the [roadmap](#roadmap).

## Towards data products

AISEAM can be a tool for building data products. The BDVA paper
[*AI-ready Data Products*](https://bdva.eu/blog/ai-ready-data-products/) (v1.0, December 2025) looks at how
data can be packaged as products ready to be used by AI. AISEAM already covers part of this: KPIs defined in
the plant's own terms, kept up to date, each with its definition, unit and version, served to applications
over REST and to AI agents over MCP. Other aspects are still missing: standard machine-readable metadata,
licence and usage terms, provenance, ownership, quality indicators and publication in catalogues and data
spaces. They are planned in milestone M5 of the roadmap.

## Roadmap

<!-- roadmap:start -->
<!-- Generated from docs/roadmap.yml by scripts/build_roadmap.py: edit that file, then run the script. -->

AISEAM is at its first public release (v0.2). Its features are implemented, but so far they have only been checked against the bundled simulators: nothing has been validated against real products or on a real plant yet. Every feature has to be validated before version 1.0. The roadmap below says how, in which order, and what is developed along the way.

**Where it stands:** 62 features: 37 at V1 · Simulated, 20 at V0 · Implemented, 4 not verified, 1 planned. None is validated against real products or on a real plant yet.

| Status | Meaning |
|---|---|
| **V3** Field-validated | Validated on an operating plant, with its own data and its own users. |
| **V2** Lab-validated | Validated against real products and services in a reproducible lab setup. |
| **V1** Simulated | Automated tests check it against the bundled simulators and an independent reference. |
| **V0** Implemented | The feature exists and has been tried by hand against the bundled simulators. |
| **Not verified** | The feature exists but has not been checked at all yet. |
| **Planned** | Not developed yet. |

### Milestones

| Milestone | Version | Goal |
|---|---|---|
| **M0** First public release *(current)* | v0.2 | All features are implemented and run against the bundled simulated plant. |
| **M1** Validation baseline | v0.3 | Every existing feature is covered by automated tests (V1) that run on every change. |
| **M2** Real systems | v0.4 | Every adapter and output is validated against real products in a reproducible lab (V2). |
| **M3** Automatic mapping and agents | v0.5 | AISEAM proposes the mapping between the context and the data sources by itself; the MCP server is validated with real clients, and how well agents use it is measured. |
| **M4** Production readiness | v0.6 | AISEAM is safe and robust enough to run next to a real plant. |
| **M5** Data products | v0.7 | KPIs can be packaged and published as AI-ready data products. |
| **M6** Field validation | v1.0 | AISEAM is validated on an operating plant (V3). |

<details>
<summary><b>What each milestone contains</b></summary>

#### M0 · v0.2 · First public release (current)

All features are implemented and run against the bundled simulated plant.

- Five context providers and seven time-series sources, plug and play from the console.
- KPIs as versioned definitions, alarm rules, REST API and MCP server generated at runtime, alarms on MQTT.
- Web console, simulators of every supported system, end-to-end, unit and context × source matrix tests.

**Exit criteria:** Done. Validation so far covers the simulators only.

#### M1 · v0.3 · Validation baseline

Every existing feature is covered by automated tests (V1) that run on every change.

- Continuous integration on GitHub Actions running the unit, end-to-end and matrix tests on every pull request.
- Tests for the features still at V0 (calendar, shift and rolling windows with daylight saving time, the remaining functions, derived aggregations, counter resets and gaps, history downsampling, error mapping, jobs, MCP resources and tool modes, every alarm condition, delay and deadband, persistence across restarts, plug-ins).
- Browser tests of the main flows and layouts of the web console.
- Docker Compose verified end to end; versioned container images.
- run_all.py starts and stops cleanly on Linux, macOS and Windows.
- The example function plug-ins are loaded by default.

**Exit criteria:** Every implemented feature at V1 or above; CI green.

#### M2 · v0.4 · Real systems

Every adapter and output is validated against real products in a reproducible lab (V2).

- A containerised lab with real InfluxDB, TimescaleDB and PostgreSQL, Kafka, S3-compatible storage, MQTT brokers, NGSI-LD brokers, AAS repositories and OPC UA servers.
- Validation against a real Clawdite instance and a UNS knowledge-graph service.
- Adapter contracts published (the UNS knowledge-graph contract as OpenAPI) and a compatibility matrix with the tested versions.
- Reference data sets with known results, to cross-check the KPIs computed by AISEAM with an independent tool.

**Exit criteria:** Every adapter and output at V2, with tested versions and known deviations documented.

#### M3 · v0.5 · Automatic mapping and agents

AISEAM proposes the mapping between the context and the data sources by itself; the MCP server is validated with real clients, and how well agents use it is measured.

- Source discovery: each source lists the series it holds (measurements and tags, tables and columns, topics, OPC UA variables, NGSI-LD attributes, CSV columns, AAS time-series segments).
- Automatic mapping between context and sources: context nodes and series matched by name, path, unit, data type, metadata and value statistics, optionally with the help of a language model; every proposal has a confidence and the reasons behind it.
- Proposals reviewed in the Mapping view and through MCP tools (accept, reject, edit); accepted proposals become templates or manual mappings, and nothing is bound without confirmation.
- Mapping accuracy (precision and recall) measured on lab plants whose mapping is known.
- Interoperability tests with several MCP clients and agent frameworks over streamable HTTP.
- An evaluation suite of plant questions with expected answers, measuring tool choice and answer correctness, with and without per-KPI tools.
- Tool descriptions and outputs reviewed for safe use by agents (size limits, text that comes from the plant).
- KPIs and alarm rules defined by agents checked through the dry run.

**Exit criteria:** Automatic mapping at V2 with published accuracy; MCP features at V2; evaluation results published.

#### M4 · v0.6 · Production readiness

AISEAM is safe and robust enough to run next to a real plant.

- Authentication and authorisation for the REST API, the MCP server and the console (OpenID Connect); TLS; secrets kept out of the database.
- Audit trail of acknowledgements and definition changes.
- Alarm shelving, suppression by state and escalation.
- TimescaleDB as a storage option, with continuous aggregates and retention policies.
- Performance and scale tests with published limits; soak tests lasting several weeks.
- Metrics and structured logs for monitoring.
- Accessibility audit of the web console (WCAG 2.1 AA).

**Exit criteria:** Security review passed, limits published, no open critical issues.

#### M5 · v0.7 · Data products

KPIs can be packaged and published as AI-ready data products.

- Machine-readable metadata for each KPI in standard vocabularies (DCAT-AP, ML-DCAT-AP, Croissant).
- Provenance from the source signals to the KPI results (W3C PROV-O).
- Licence, usage terms (ODRL) and ownership for each KPI.
- Quality indicators served with every result (coverage, gaps, number of samples).
- Publication in catalogues and data spaces; KPIs written back to other systems (UNS over MQTT, context brokers).

**Exit criteria:** A KPI can be discovered, understood and consumed as a data product by a client that knows nothing about AISEAM.

#### M6 · v1.0 · Field validation

AISEAM is validated on an operating plant (V3).

- Deployment on at least one operating plant, with its own context providers and sources.
- KPIs cross-checked with the plant's existing reports; alarms reviewed with the operators.
- Feedback from operators, process engineers and agent users; usability study of the console.
- Operation over several months, measuring uptime, data completeness and alarm behaviour.

**Exit criteria:** Every feature at V3, or explicitly out of scope for 1.0.

</details>

### Features and their validation

Each feature, its status today, the milestone in which it moves up, and what its validation must show. The website shows the same list with filters ([Roadmap and validation](https://engineering-research-and-development.github.io/aiseam/docs/roadmap/)).

<details>
<summary><b>CTX · Context providers</b>: 7 features (6 at V1 · Simulated, 1 at V0 · Implemented)</summary>

| ID | Feature | Status | Next | Validation must show |
|---|---|---|---|---|
| CTX-1 | UNS Knowledge Graph provider (REST, ETag, change feed) | V1 · Simulated | M2 | A knowledge-graph service implementing the published contract; real updates through the change feed. |
| CTX-2 | OPC UA address space provider | V1 · Simulated | M2 | Open-source and commercial OPC UA servers, security modes, large address spaces. |
| CTX-3 | AAS repository provider (AAS API v3, IDTA Time Series) | V1 · Simulated | M2 | Eclipse BaSyx and Eclipse FA³ST repositories with real submodels. |
| CTX-4 | NGSI-LD broker provider | V1 · Simulated | M2 | Orion-LD, Scorpio and Stellio; @context handling and pagination. |
| CTX-5 | YAML file provider | V1 · Simulated | M2 | Plant models written by users, not by the tests; clear errors on invalid files. |
| CTX-6 | Several providers merged into one tree | V0 · Implemented | M1 | Overlapping and conflicting nodes from two providers merge deterministically. |
| CTX-7 | Context changes picked up without restarting | V1 · Simulated | M2 | Changes made in real providers while ingesting: no lost or duplicated series. |

</details>

<details>
<summary><b>SRC · Time-series sources</b>: 9 features (9 at V1 · Simulated)</summary>

| ID | Feature | Status | Next | Validation must show |
|---|---|---|---|---|
| SRC-1 | Clawdite (Orchestrator + HDM) | V1 · Simulated | M2 | A real Clawdite instance: paths, pagination, 31-day chunks, API keys. |
| SRC-2 | InfluxDB (v1 query API, InfluxQL) | V1 · Simulated | M2 | InfluxDB 1.x, and 2.x and 3.x through their v1-compatible API; tokens. |
| SRC-3 | TimescaleDB / PostgreSQL | V1 · Simulated | M2 | Real TimescaleDB and PostgreSQL servers (tested so far on PGlite only); hypertables; large tables. |
| SRC-4 | OPC UA Historical Access | V1 · Simulated | M2 | Servers with historical access; continuation points; server-side limits. |
| SRC-5 | Kafka | V1 · Simulated | M2 | Apache Kafka (tested so far on a wire-protocol simulator); partitions, retention, offsets by time. |
| SRC-6 | NGSI-LD temporal API | V1 · Simulated | M2 | Temporal APIs of real brokers; paging of long ranges. |
| SRC-7 | CSV files in a folder | V1 · Simulated | M2 | Exports from real systems: encodings, separators, large and growing files. |
| SRC-8 | CSV files on S3-compatible storage | V1 · Simulated | M2 | AWS S3 and MinIO; signed and anonymous access; Range reads. |
| SRC-9 | Source priority, context hints and dataSource | V1 · Simulated | M2 | Several real sources serving one plant at the same time. |

</details>

<details>
<summary><b>BND · Binding</b>: 6 features (5 at V1 · Simulated, 1 planned)</summary>

| ID | Feature | Status | Next | Validation must show |
|---|---|---|---|---|
| BND-1 | Binding by template | V1 · Simulated | M2 | Naming conventions of real plants; missing variables reported. |
| BND-2 | Mapping view (rule, point, series, last answer) | V1 · Simulated | M2 | The points shown match the requests each real source receives. |
| BND-3 | Manual mapping (edit, test, save, revert) | V1 · Simulated | M2 | Overrides on real sources, kept across restarts. |
| BND-4 | Binding health probe and states | V1 · Simulated | M2 | Codes reported by real sources; probe load on large plants. |
| BND-5 | Misalignment detection (missing signal, renamed asset, source down) | V1 · Simulated | M2 | Real outages and renames in lab systems (tested so far with simulated faults). |
| BND-6 | Automatic mapping between context and sources (discovery, proposals with confidence, review) | Planned | M3 | Precision and recall against plants mapped by hand; no binding applied without confirmation. |

</details>

<details>
<summary><b>CMP · Ingestion and computation</b>: 14 features (7 at V1 · Simulated, 7 at V0 · Implemented)</summary>

| ID | Feature | Status | Next | Validation must show |
|---|---|---|---|---|
| CMP-1 | Incremental ingestion with watermarks and initial history | V1 · Simulated | M2 | Late, out-of-order and duplicated points from real sources; restarts in the middle of a cycle. |
| CMP-2 | One-minute mergeable partials (numeric and state) | V1 · Simulated | M2 | Roll-ups equal a recomputation from raw data on real data sets. |
| CMP-3 | Functions avg, twa, delta, ratio_in, max | V1 · Simulated | M2 | Results cross-checked with an independent tool on real data. |
| CMP-4 | Functions count, sum, min, stddev, first, last, duration_in, transitions | V0 · Implemented | M1 | Tests against the reference generator, like the functions above. |
| CMP-5 | Fixed windows | V1 · Simulated | M2 | Long histories on real data. |
| CMP-6 | Calendar windows (day, week, month, time zones) | V0 · Implemented | M1 | Week and month boundaries in several time zones. |
| CMP-7 | Shift windows (across midnight, DST-aware) | V0 · Implemented | M1 | Shifts across midnight and on both daylight saving time changes. |
| CMP-8 | Rolling windows | V0 · Implemented | M1 | Size and step combinations against the reference. |
| CMP-9 | Grouping by context level; multi-field signals | V1 · Simulated | M2 | Real hierarchies with uneven depth. |
| CMP-10 | Derived aggregations (safe formulas) | V0 · Implemented | M1 | Formulas over several KPIs; division by zero and nulls; unsafe expressions rejected. |
| CMP-11 | Counter resets, gaps and maximum gap | V0 · Implemented | M1 | Resets, rollovers and long gaps give the documented results. |
| CMP-12 | Dry run: semantic validation and cost estimate | V1 · Simulated | M2 | Estimates compared with the actual cost on large plants. |
| CMP-13 | Versioned definitions, history rebuild, recomputation | V1 · Simulated | M2 | Rebuilds over long histories; jobs that survive restarts. |
| CMP-14 | Aggregation-function plug-ins (hot reload) | V0 · Implemented | M1 | Example plug-ins loaded by default; a broken plug-in does not affect the others. |

</details>

<details>
<summary><b>API · REST API</b>: 5 features (2 at V1 · Simulated, 3 at V0 · Implemented)</summary>

| ID | Feature | Status | Next | Validation must show |
|---|---|---|---|---|
| API-1 | Static REST API and Swagger UI | V1 · Simulated | M4 | Behind authentication and under load. |
| API-2 | Routes generated for every series and aggregation | V1 · Simulated | M4 | The route set stays consistent through context and definition changes under load. |
| API-3 | Raw history with LTTB downsampling | V0 · Implemented | M1 | max_points honoured, signal shape kept, states returned as segments. |
| API-4 | Source failures returned as 502 with the source's code | V0 · Implemented | M1 | Every source type, for every failure the probe knows. |
| API-5 | Background jobs and event log | V0 · Implemented | M1 | Progress, failures and cancellation of long jobs. |

</details>

<details>
<summary><b>MCP · MCP server</b>: 5 features (3 at V1 · Simulated, 2 at V0 · Implemented)</summary>

| ID | Feature | Status | Next | Validation must show |
|---|---|---|---|---|
| MCP-1 | General tools (find, read, compute, define) | V1 · Simulated | M3 | Used by real MCP clients and agents; answers checked by the evaluation suite. |
| MCP-2 | Per-KPI tools generated at runtime (list_changed) | V1 · Simulated | M3 | Clients refresh their tool lists when KPIs change. |
| MCP-3 | Resources (schema, functions, aggregations, alarms) | V0 · Implemented | M1 | Read and template resources through a real client. |
| MCP-4 | Per-KPI tool modes (all, tagged, none) | V0 · Implemented | M1 | Each mode exposes the documented tools; effect on accuracy measured in M3. |
| MCP-5 | KPIs and alarm rules defined by agents, with a dry run | V1 · Simulated | M3 | Agents propose valid definitions; the dry run stops the wrong ones. |

</details>

<details>
<summary><b>ALM · Alarms</b>: 7 features (5 at V1 · Simulated, 2 at V0 · Implemented)</summary>

| ID | Feature | Status | Next | Validation must show |
|---|---|---|---|---|
| ALM-1 | Rules on signals and on aggregations | V1 · Simulated | M2 | Real signals: one alarm per signal or per group. |
| ALM-2 | Condition: greater than | V1 · Simulated | M2 | Real signals near the limit. |
| ALM-3 | Other conditions (less than, or equal, equal, different, states, no new value) | V0 · Implemented | M1 | Each condition, on numbers and on states. |
| ALM-4 | Delay and deadband | V0 · Implemented | M1 | Chattering signals; delay and deadband in both directions. |
| ALM-5 | ISA-18.2 life cycle and acknowledgement (REST, MCP) | V1 · Simulated | M4 | Acknowledgement by authenticated users, with an audit trail. |
| ALM-6 | Delivery on retained MQTT topics | V1 · Simulated | M2 | Mosquitto, EMQX and HiveMQ; TLS and credentials; last will. |
| ALM-7 | Rule editor and preview (dry run) | V1 · Simulated | M2 | Previews match the alarms raised on real data. |

</details>

<details>
<summary><b>GUI · Web console</b>: 3 features (2 at V0 · Implemented, 1 not verified)</summary>

| ID | Feature | Status | Next | Validation must show |
|---|---|---|---|---|
| GUI-1 | Every page and action of the console | V0 · Implemented | M1 | Browser tests of the main flows. |
| GUI-2 | Responsive layout (desktop, tablet, phone) | V0 · Implemented | M1 | Main browsers and screen sizes. |
| GUI-3 | Accessibility | Not verified | M4 | WCAG 2.1 AA audit. |

</details>

<details>
<summary><b>OPS · Operations</b>: 6 features (3 at V0 · Implemented, 3 not verified)</summary>

| ID | Feature | Status | Next | Validation must show |
|---|---|---|---|---|
| OPS-1 | Local run with the simulators (run_all.py) | V0 · Implemented | M1 | Clean start and stop on Linux, macOS and Windows. |
| OPS-2 | Docker Compose | Not verified | M1 | Brought up from scratch in CI; console, REST, MCP and MQTT reachable. |
| OPS-3 | Persistence across restarts (database, adapters, mappings, rules) | V0 · Implemented | M1 | Nothing lost or duplicated after a restart, including during a job. |
| OPS-4 | Adapter plug-ins (hot reload) | V0 · Implemented | M1 | The example plug-in and a broken one, reloaded without restarting. |
| OPS-5 | Performance and scale | Not verified | M4 | Published limits: signals, sampling rates, history length, number of KPIs. |
| OPS-6 | Long-running stability | Not verified | M4 | Soak tests lasting several weeks: memory, database growth, retention. |

</details>
<!-- roadmap:end -->

## Third-party assets

- The web console bundles the [IBM Plex](https://github.com/IBM/plex) Sans Condensed and Mono fonts under
  the SIL Open Font License 1.1 (`aiseam/web/fonts/OFL.txt`); the logo wordmark is drawn from IBM Plex Sans
  Condensed.
- The website uses IBM Plex through the [Fontsource](https://fontsource.org) packages (SIL Open Font License
  1.1) and icons from [Lucide](https://lucide.dev) (ISC License).

## License

Copyright (C) 2026 Engineering - Ingegneria Informatica S.p.A.

This program is free software: you can redistribute it and/or modify it under the terms of the GNU Affero
General Public License as published by the Free Software Foundation, either version 3 of the License, or (at
your option) any later version.

This program is distributed in the hope that it will be useful, but WITHOUT ANY WARRANTY; without even the
implied warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the GNU Affero General Public
License for more details.

You should have received a copy of the GNU Affero General Public License along with this program. If not, see
<https://www.gnu.org/licenses/>. The full text is in [LICENSE](LICENSE).
