"""Example plugin: new base functions without touching the core.

To add one: create a .py file in this folder with a FUNCTIONS list, then call
POST /api/v1/functions/reload (or "Reload plugins" in the GUI).
Available columns are those of the one-minute partials:
  numeric (p_num): n, s, ss, mn, mx, first_ts, first_v, last_ts, last_v, tw_area, tw_dur, inc
  state   (p_state): state, dur (ms), n (transitions)
"""
from aiseam.functions import AggFunction

FUNCTIONS = [
    AggFunction(
        name="spread",
        label="Range",
        description="Difference between maximum and minimum in the window.",
        source="num",
        expr="max(p.mx) - min(p.mn)",
    ),
    AggFunction(
        name="cv",
        label="Coefficient of variation",
        description="Standard deviation divided by the mean, as a percentage.",
        source="num",
        expr="100.0 * sqrt(greatest(sum(p.ss) / nullif(sum(p.n), 0) - power(sum(p.s) / nullif(sum(p.n), 0), 2), 0))"
             " / nullif(abs(sum(p.s) / nullif(sum(p.n), 0)), 0)",
        unit="percent",
    ),
    AggFunction(
        name="mtbf",
        label="MTBF (mean time between failures)",
        description="Seconds in RUNNING divided by the number of entries into FAULT.",
        source="state",
        expr="sum(CASE WHEN p.state = 'RUNNING' THEN p.dur ELSE 0 END) / 1000.0"
             " / nullif(sum(CASE WHEN p.state = 'FAULT' THEN p.n ELSE 0 END), 0)",
        unit="s",
    ),
]
