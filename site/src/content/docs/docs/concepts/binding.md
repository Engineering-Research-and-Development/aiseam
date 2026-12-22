---
title: "Binding and mapping"
description: "How AISEAM binds each signal of the context to a point in a time-series source, how to see and change the mapping, and how binding health is checked."
---

## Binding by template

Each source turns a context leaf into its native address with **templates** over the leaf's variables:

| Variable | Value for `site/area/line-1/cell-a/press-2/energy` |
|---|---|
| `{path}` | `site/area/line-1/cell-a/press-2/energy` |
| `{name}`, `{signal}` | `energy` |
| `{parent}`, `{asset}` | `press-2` |
| `{level.line}` | `line-1` (any level, by its name) |
| `{clawdite.entityId}`... | attributes given by the provider |

For example, the InfluxDB source can use measurement `{signal}` and tag `asset` = `{asset}`, which gives the
point `energy WHERE asset='press-2'`. Because templates only need names, any context provider works with any
source. A template that uses a variable the leaf does not have is reported as a missing variable.

## The mapping view

*Binding › Mapping* shows how the context is mapped onto the sources. Each source has its rule (its
templates) and the list of leaves bound to it, each with the **point** in the source's own terms:
`energy WHERE asset='press-2'`, `entity a7d5188c… · descriptor Vibration`, `ns=2;s=…`,
`topic telemetry.energy · key press-2`.

Selecting a leaf shows the whole chain: the context variables used, why this source was chosen (context hint
or priority order), each template rendered for that leaf, the point, the series made from each field, and
the source's last answer with the request it was given. `GET /api/v1/binding/map` and
`GET /api/v1/binding/map/leaf?path=` return the same data.

## Manual mapping

Any leaf, bound or not, can be mapped by hand (*Edit mapping*): pick the source, then either keep that
source's rule or type the point in the source's own address fields.

- *Fill from the rule* proposes the point the rule would find.
- *Test* asks the source for that point without saving anything.
- *Save as manual mapping* re-binds at once.
- *Revert to automatic* hands the leaf back to the rules.

Manual mappings are kept across restarts and win over context hints and priority order. API:
`GET`, `PUT` and `DELETE /api/v1/binding/overrides`, and `POST /api/v1/binding/map/test`.

![Manual mapping of one leaf](../../../../../../docs/screenshots/mapping_manual.png)

:::note[Automatic mapping is planned]
Today the mapping comes from templates written by people, from hints given by the context provider, or from
manual mappings. AISEAM does not yet discover the series a source holds and propose the mapping by itself.
This is planned in [milestone M3](../../roadmap/#milestone-m3): source discovery, matching by name, unit,
metadata and values, and proposals with a confidence that are reviewed before anything is bound.
:::

## Binding health

Every leaf the context declares is probed on its bound source: one `last` value per leaf, in parallel, every
60 seconds and at once when the context or the adapters change. The probe records the source's own answer:
the HTTP status for REST sources (`200 OK`, `404 Not Found`, `503 Service Unavailable`), the OPC UA status
code, the SQL error, `timeout` or `unreachable`.

| State | Meaning |
|---|---|
| *answering* | the source returns recent values |
| *stale* | the source answers, but the last value is older than the threshold |
| *no values* | the source answers, but has nothing for that leaf |
| *error* | the call failed |
| *not bound* | no source has the signal (the bind or describe failure is kept) |

The *Binding health* page shows one window per asset and one lamp per signal, the leaves table with request,
latency and last value, a per-leaf history, the latency of each source and the probe settings. The MCP tool
`data_sources` gives agents the same summary. If a source fails at query time, the REST API answers `502`
with the source's code instead of `500`.

### Simulated faults

To see misalignment without breaking anything, the *Simulated faults* panel can:

- make the context declare a signal no source has (*not bound*);
- re-create an asset in the source under a new id (*error*, `404` on its leaves);
- take a source down (*error*, `503` everywhere).

*Clear all faults* restores the plant. The first fault is played by the UNS Knowledge Graph simulator and the
other two by the Clawdite simulator, so the panel offers each one only while an adapter of that type is in
use.

![Binding health with two simulated faults](../../../../../../docs/screenshots/binding_faults.png)
