"""Search for sizes: a global search at the typical corner, then refinement over all corners."""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace

import numpy as np
from scipy.optimize import differential_evolution

from .cma import cma_es
from .mismatch import monte_carlo
from .process import PROCESSES
from .sensitivity import sensitivity
from .simulator import CORNERS, NOMINAL, netlist, simulate_many, step_window
from .spec import EXTRAS, METRICS, NEEDS, Problem, Spec
from .topologies import TOPOLOGIES

CORE = ("gain_db", "bw_hz", "gbw_hz", "pm_deg", "slew_v_s", "power_w", "area_m2", "sat_margin_v")
SCALARS = CORE + tuple(NEEDS) + ("range_lo_v", "range_hi_v", "offset_v")


class Cancelled(Exception):
    pass


@dataclass(frozen=True)
class Effort:
    population: int
    search_gens: int
    refine_evals: int


EFFORTS = {
    "quick": Effort(40, 25, 640),
    "normal": Effort(64, 60, 2300),
    "thorough": Effort(120, 150, 7000),
}
BATCH = 14  # candidates per CMA-ES generation
WORST = (True, np.inf)


def worst_case(results: list[dict | None]) -> dict | None:
    """The least favourable value of every metric across corners."""
    if any(r is None for r in results):
        return None
    merged = {"sat_margin_v": min(r["sat_margin_v"] for r in results)}
    for key, (_, direction, _) in METRICS.items():
        if key not in results[0]:
            continue  # its analysis was not needed
        merged[key] = (min if direction == "min" else max)(r[key] for r in results)
    return merged


def scalars(metrics: dict) -> dict:
    return {k: metrics[k] for k in SCALARS if k in metrics}


def summarize(metrics: dict | None) -> dict | None:
    """JSON-ready copy: scalars, bias point, and a thinned response curve."""
    if metrics is None:
        return None
    out = scalars(metrics)
    out["op"] = metrics["op"]
    step = slice(None, None, 4)
    out["bode"] = {
        "freq": [float(f"{v:.4g}") for v in metrics["freq"][step]],
        "mag_db": [round(float(v), 2) for v in metrics["mag_db"][step]],
        "phase_deg": [round(float(v), 2) for v in metrics["phase_deg"][step]],
    }
    if "cmrr_db" in metrics:
        out["rejection"] = {
            "freq": [float(f"{v:.4g}") for v in metrics["rejection_freq"][::2]],
            "cmrr_db": [round(float(v), 1) for v in metrics["cmrr_curve"][::2]],
            "psrr_db": [round(float(v), 1) for v in metrics["psrr_curve"][::2]],
        }
    if "noise_v" in metrics:
        out["noise"] = {
            "freq": [float(f"{v:.4g}") for v in metrics["noise_freq"][::2]],
            "density": [float(f"{v:.4g}") for v in metrics["noise_density"][::2]],
        }
    return out


class Sizer:
    """One optimization. Work happens in log-scaled [0, 1] coordinates."""

    def __init__(self, problem: Problem, *, robust: bool = True, effort: str = "normal",
                 seed: int = 1, workers: int | None = None,
                 progress: Callable[[dict], None] | None = None,
                 cancelled: Callable[[], bool] = lambda: False):
        self.problem = problem
        self.topology = TOPOLOGIES[problem.topology]
        self.robust = robust
        self.effort = EFFORTS[effort]
        self.effort_name = effort
        self.seed = seed
        self.progress = progress or (lambda entry: None)
        self.cancelled = cancelled
        self.workers = workers or os.cpu_count() or 2
        self.pool = ThreadPoolExecutor(self.workers)
        self.lo = np.log([v.lo for v in self.topology.variables])
        self.span = np.log([v.hi for v in self.topology.variables]) - self.lo
        self.simulations = 0
        self.stage = "search"  # search | refine | checks
        # An upper bound: both stages stop early once they have converged.
        self.planned = (self.effort.population * (self.effort.search_gens + 1)
                        + self.effort.refine_evals // BATCH * BATCH * (len(CORNERS) if robust else 1))
        self.history: list[dict] = []
        self.best: tuple[tuple[bool, float], np.ndarray] = (WORST, np.zeros(len(self.lo)))

    # coordinates ----------------------------------------------------------

    def decode(self, u: np.ndarray) -> dict:
        x = np.exp(self.lo + np.clip(u, 0, 1) * self.span)
        return {v.name: float(f"{val:.4g}") for v, val in zip(self.topology.variables, x)}

    def encode(self, sizes: dict) -> np.ndarray:
        x = np.log([sizes[v.name] for v in self.topology.variables])
        return np.clip((x - self.lo) / self.span, 0, 1)

    # evaluation -----------------------------------------------------------

    def _simulate(self, jobs: list[tuple[dict, object]], extras=None) -> list[dict | None]:
        """Metrics for each (sizes, corner), in order, spread over the worker pool."""
        chunk = max(1, min(40, -(-len(jobs) // self.workers)))
        parts = [jobs[i:i + chunk] for i in range(0, len(jobs), chunk)]
        p = self.problem
        extras = p.extras if extras is None else extras
        done = self.pool.map(lambda part: simulate_many(self.topology, part, p.cl, p.vdd, extras, p.process), parts)
        return [m for part in done for m in part]

    def _evaluate(self, points: list[np.ndarray], corners, stage: str) -> np.ndarray:
        """Costs for a batch. Best-so-far updates in batch order, so runs repeat exactly."""
        if self.cancelled():
            raise Cancelled
        self.stage = stage
        sizes = [self.decode(u) for u in points]
        jobs = [(s, c) for s in sizes for c in corners]
        flat = self._simulate(jobs)
        self.simulations += len(jobs)
        costs = np.empty(len(points))
        for i, (u, s) in enumerate(zip(points, sizes)):
            group = flat[i * len(corners):(i + 1) * len(corners)]
            judged = worst_case(group)
            costs[i] = self.problem.cost(judged)
            rank = self.problem.rank(judged)
            if rank < self.best[0] and judged is not None:
                self.best = (rank, np.array(u))
                self._record(stage, s, group[0], judged)
        return costs

    def _record(self, stage, sizes, nominal, judged):
        entry = {
            "stage": stage, "simulations": self.simulations, "sizes": sizes,
            "devices": device_list(self.topology.build(sizes)),
            "nominal": summarize(nominal),
            "feasible": self.problem.feasible(judged),
            "violation": self.problem.violation(judged),
        }
        self.history.append(entry)
        self.progress(entry)

    # stages ---------------------------------------------------------------

    def _global(self, corners, stage, init, gens):
        dim = len(self.lo)

        def batch(x):  # scipy passes (dim, candidates)
            return self._evaluate(list(np.atleast_2d(x.T)), corners, stage)

        differential_evolution(
            batch, [(0, 1)] * dim, init=init, maxiter=gens, vectorized=True,
            updating="deferred", polish=False, tol=1e-4, atol=1e-4,
            mutation=(0.4, 0.9), recombination=0.8, rng=self.seed,
        )

    def _refine(self, corners, evaluations, spread, rng):
        cma_es(lambda points: self._evaluate(points, corners, "refine"),
               self.best[1], spread, evaluations, BATCH, rng)

    def search(self, start: dict | None = None) -> dict:
        """Returns the best sizes. `start` warm-starts from a nearby solution."""
        rng = np.random.default_rng(self.seed)
        eff = self.effort
        corners = CORNERS if self.robust else (NOMINAL,)
        if start is None:
            hand = self.encode(self.topology.clip(self.topology.hand(self.problem)))
            pop = rng.random((eff.population, len(hand)))
            near = eff.population // 2
            pop[:near] = np.clip(hand + rng.normal(0, 0.12, (near, len(hand))), 0, 1)
            pop[0] = hand
            self._global((NOMINAL,), "search", pop, eff.search_gens)
        else:
            self.best = (WORST, self.encode(start))
        if self.robust:
            self.best = (WORST, self.best[1])  # judged over corners from here on
        self._refine(corners, eff.refine_evals, 0.06, rng)
        return self.decode(self.best[1])

    # full run -------------------------------------------------------------

    def run(self) -> dict:
        t0 = time.time()
        p, top = self.problem, self.topology
        try:
            hand = self.decode(self.encode(top.clip(top.hand(p))))
            sizes = self.search()
            self.stage = "checks"
            *corners, before = self._simulate([(sizes, c) for c in CORNERS] + [(hand, NOMINAL)], EXTRAS)
            spread = corners[0] and monte_carlo(p, top.build(sizes), step_window(top, sizes, p.cl),
                                                self.seed, self.workers, self.pool)
            effects = sensitivity(top, sizes, lambda points: self._simulate(
                [(s, NOMINAL) for s in points], ("noise",)))
        finally:
            self.pool.shutdown(wait=False, cancel_futures=True)
        nominal = corners[0]
        judged = worst_case(corners if self.robust else corners[:1])
        return {
            "version": 1,
            "problem": problem_dict(p),
            "robust": self.robust, "effort": self.effort_name, "seed": self.seed,
            "simulations": self.simulations, "seconds": round(time.time() - t0, 1),
            "feasible": p.feasible(judged),
            "sizes": sizes, "devices": device_list(top.build(sizes)),
            "nominal": summarize(nominal),
            "hand": {"sizes": hand, "devices": device_list(top.build(hand)),
                     "nominal": summarize(before), "feasible": p.feasible(before)},
            "corners": [
                {"name": c.name, "metrics": m and scalars(m),
                 "feasible": p.feasible(m)}
                for c, m in zip(CORNERS, corners)
            ],
            "mismatch": spread,
            "sensitivity": effects,
            "step": nominal and _thin_step(nominal["step"]),
            "history": self.history,
            "netlist": netlist(top.build(sizes), NOMINAL, p.vdd, p.cl, step_window(top, sizes, p.cl), EXTRAS,
                               process=p.process),
        }


def _thin_step(step: dict) -> dict:
    curves = {k: [float(f"{v:.5g}") for v in step[k]] for k in ("t", "vin", "vout")}
    return {**step, **curves}


def device_list(circuit) -> list[dict]:
    return [{"name": d.name, "kind": d.kind, "w": d.w, "l": d.l, "role": d.role}
            for d in circuit.devices]


def problem_dict(p: Problem) -> dict:
    return {
        "topology": p.topology, "title": TOPOLOGIES[p.topology].title,
        "specs": {s.metric: s.target for s in p.specs},
        "cl": p.cl, "vdd": p.vdd, "objective": p.objective,
        "process": p.process, "models": PROCESSES[p.process].note,
    }


def sweep(problem: Problem, start: dict, *, factors=(0.25, 0.5, 1, 2, 4), robust=True,
          effort="quick", seed=1, workers=None, on_point=lambda point: None,
          cancelled=lambda: False) -> list[dict]:
    """Lowest power at a range of bandwidth targets, everything else held."""
    base = problem.target("gbw_hz", 0)
    if not base:
        raise ValueError("a sweep needs a unity-gain bandwidth target")
    points = {}
    # Walk outward from the solved design so every point starts from its neighbour.
    ordered = [sorted(f for f in factors if f >= 1), sorted((f for f in factors if f < 1), reverse=True)]
    for branch in ordered:
        seedling = start
        for f in branch:
            specs = tuple(Spec("gbw_hz", base * f) if s.metric == "gbw_hz" else s
                          for s in problem.specs)
            p = replace(problem, specs=specs, objective="power_w")
            sizer = Sizer(p, robust=robust, effort=effort, seed=seed, workers=workers,
                          cancelled=cancelled)
            try:
                seedling = sizer.search(seedling)
                corners = CORNERS if robust else (NOMINAL,)
                results = sizer._simulate([(seedling, c) for c in corners])
            finally:
                sizer.pool.shutdown(wait=False, cancel_futures=True)
            nominal = results[0]
            points[f] = {
                "target_hz": base * f, "sizes": seedling,
                "feasible": p.feasible(worst_case(results)),
                "gbw_hz": nominal and nominal["gbw_hz"],
                "power_w": nominal and nominal["power_w"],
            }
            on_point(points[f])
    return [points[f] for f in sorted(points)]
