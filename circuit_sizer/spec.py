"""What the user wants: targets, an objective, and one number to minimize."""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from .process import PROCESSES

# Analyses beyond the bias point, open-loop response and step. They cost time, so the
# search runs only the ones a target needs; the final design always gets all of them.
EXTRAS = ("rejection", "noise", "range")

# key -> (label, direction, unit)
METRICS = {
    "gain_db": ("DC gain", "min", "dB"),
    "gbw_hz": ("Unity-gain bandwidth", "min", "Hz"),
    "pm_deg": ("Phase margin", "min", "deg"),
    "slew_v_s": ("Slew rate", "min", "V/s"),
    "cmrr_db": ("Common-mode rejection", "min", "dB"),
    "psrr_db": ("Supply rejection", "min", "dB"),
    "range_v": ("Input range", "min", "V"),
    "noise_v": ("Input noise", "max", "V"),
    "power_w": ("Power", "max", "W"),
    "area_m2": ("Active area", "max", "m2"),
}
# metric -> the extra analysis it comes from
NEEDS = {"cmrr_db": "rejection", "psrr_db": "rejection", "range_v": "range", "noise_v": "noise"}
OBJECTIVES = {
    "power_w": ("Lowest power", +1),
    "area_m2": ("Smallest area", +1),
    "gbw_hz": ("Highest bandwidth", -1),
    "gain_db": ("Highest gain", -1),
}

SAT_MARGIN = 0.05  # V each device must keep beyond Vdsat
FAILED = 1e3  # cost of a candidate that does not simulate
# Charge per unit of relative shortfall. Doubling bandwidth costs about one doubling of power,
# or 0.43 per unit in log10, so 4 keeps the optimum on the feasible side without a cliff.
PENALTY = 4.0
AREA_NUDGE = 0.03  # breaks ties so unused area does not grow for free


@dataclass(frozen=True)
class Spec:
    metric: str
    target: float

    def __post_init__(self):
        if self.metric not in METRICS:
            raise ValueError(f"unknown metric {self.metric!r}")
        if not (math.isfinite(self.target) and self.target > 0):
            raise ValueError(f"{self.metric} target must be a positive number")

    @property
    def direction(self) -> str:
        return METRICS[self.metric][1]

    def shortfall(self, value: float) -> float:
        """Relative miss; 0 when met."""
        miss = self.target - value if self.direction == "min" else value - self.target
        return max(0.0, miss / self.target)

    def met(self, value: float) -> bool:
        return self.shortfall(value) <= 0.0


@dataclass(frozen=True)
class Problem:
    topology: str
    specs: tuple[Spec, ...]
    cl: float = 2e-12
    vdd: float = 1.8
    objective: str = "power_w"
    process: str = "generic180"
    area_nudge: float = field(default=AREA_NUDGE)

    def __post_init__(self):
        if not 1e-14 <= self.cl <= 1e-9:
            raise ValueError("load capacitance must be between 10 fF and 1 nF")
        if not 1.2 <= self.vdd <= 2.0:
            raise ValueError("supply must be between 1.2 V and 2.0 V")
        if self.process not in PROCESSES:
            raise ValueError(f"unknown process {self.process!r}")
        if not PROCESSES[self.process].available():
            raise ValueError(f"{PROCESSES[self.process].title} models are not installed. Run: circuit-sizer get-sky130")
        if self.objective not in OBJECTIVES:
            raise ValueError(f"unknown objective {self.objective!r}")
        names = [s.metric for s in self.specs]
        if len(set(names)) != len(names):
            raise ValueError("each metric can have only one target")

    @property
    def extras(self) -> tuple[str, ...]:
        needed = {NEEDS.get(s.metric) for s in self.specs}
        return tuple(e for e in EXTRAS if e in needed)

    def target(self, metric: str, default: float) -> float:
        return next((s.target for s in self.specs if s.metric == metric), default)

    def violation(self, metrics: dict | None) -> float:
        if metrics is None:
            return math.inf
        total = sum(s.shortfall(metrics[s.metric]) for s in self.specs)
        return total + max(0.0, SAT_MARGIN - metrics["sat_margin_v"]) / 0.1

    def feasible(self, metrics: dict | None) -> bool:
        return self.violation(metrics) <= 0.0

    def cost(self, metrics: dict | None) -> float:
        if metrics is None:
            return FAILED
        sign = OBJECTIVES[self.objective][1]
        value = metrics[self.objective]
        # gain is already logarithmic; everything else spans decades
        goal = value / 20 if self.objective == "gain_db" else math.log10(max(value, 1e-30))
        goal = sign * goal + self.area_nudge * math.log10(metrics["area_m2"] / 1e-12)
        return goal + PENALTY * self.violation(metrics)

    def rank(self, metrics: dict | None) -> tuple[bool, float]:
        """For picking a winner: any design that meets every target beats any that does not."""
        return not self.feasible(metrics), self.cost(metrics)
