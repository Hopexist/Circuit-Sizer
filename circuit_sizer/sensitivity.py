"""What happens to each metric when one size grows by 10%, everything else held."""

from __future__ import annotations

import math
from collections.abc import Callable

from .topologies import Topology, snap

STEP = 1.1
METRICS = ("gain_db", "gbw_hz", "pm_deg", "slew_v_s", "noise_v", "power_w", "area_m2")
ABSOLUTE = {"gain_db", "pm_deg"}  # shown as a difference in dB or degrees, not a ratio


def sensitivity(topology: Topology, sizes: dict, simulate: Callable[[list[dict]], list]) -> list[dict]:
    """One row per design variable: {"name", "unit", "value", "effect": {metric: change}}.

    Central difference on a log scale. Lengths and widths snap to the grid, so the step is
    measured after snapping. `simulate` maps a list of sizes to a list of metrics.
    """
    rows, points = [], []
    for v in topology.variables:
        x = sizes[v.name]
        lo, hi = max(x / STEP, v.lo), min(x * STEP, v.hi)
        if v.unit == "m":
            lo, hi = snap(lo), snap(hi)
        rows.append((v, lo, hi))
        points += [{**sizes, v.name: lo}, {**sizes, v.name: hi}]
    results = simulate(points)
    out = []
    for i, (v, lo, hi) in enumerate(rows):
        low, high = results[2 * i], results[2 * i + 1]
        effect = None
        if low is not None and high is not None and hi > lo:
            per_step = math.log(STEP) / math.log(hi / lo)
            effect = {
                m: (high[m] - low[m]) * per_step if m in ABSOLUTE
                else math.expm1(math.log(high[m] / low[m]) * per_step)
                for m in METRICS
            }
        out.append({"name": v.name, "unit": v.unit, "value": sizes[v.name], "effect": effect})
    return out
