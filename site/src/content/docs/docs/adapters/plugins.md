---
title: "Plug-ins"
description: "Add adapters and aggregation functions to AISEAM without changing its code or restarting it."
---

AISEAM can be extended at three levels:

1. **A new aggregation** with the existing functions: data only, from the console, the REST API or MCP.
2. **A new formula** combining aggregations: a [derived aggregation](../../concepts/aggregations/#derived-aggregations).
3. **A new base function** or **a new adapter**: a plug-in, described below.

Both kinds of plug-ins are reloaded without restarting the service.

## Adapter plug-ins

Drop a Python file in `plugins/adapters/` and press *Reload adapter plugins* in *Adapters*, or call
`POST /api/v1/adapters/types/reload`. `AISEAM_ADAPTER_PLUGINS` sets another folder.
`plugins/adapters/csv_folder.py` is a minimal working example of a time-series source.

An adapter implements one of the two ports in `aiseam/adapters/base.py`: a context provider returns
`snapshot(previous_version)`; a time-series source implements `bind`, `describe`, `read`, `last`,
`read_many` and `probe`.

## Function plug-ins

A function plug-in is a `.py` file with a `FUNCTIONS` list, in the folder set by `AISEAM_PLUGINS`. It is
reloaded with `POST /api/v1/functions/reload`. Every function is an SQL expression over the one-minute
partials, so it works on one series or on a group, over any window.

`plugins/kpi_examples.py` is an example. Start AISEAM with `AISEAM_PLUGINS=plugins` to load it:

```bash
AISEAM_PLUGINS=plugins python run_all.py
```

:::note
The default plug-in folder, `aiseam/plugins/`, is not in the repository, so no function plug-in is loaded
unless `AISEAM_PLUGINS` is set. Loading the examples by default is part of
[milestone M1](../../roadmap/#milestone-m1).
:::
