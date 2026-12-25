"""Monte Carlo mismatch: the same design built many times with random device differences.

Pelgrom's law: the difference between two neighbouring devices has a standard deviation of
A / sqrt(W L). The coefficients are typical of 180 nm processes, not fitted to one.
"""

from __future__ import annotations

import math
from concurrent.futures import Executor
from dataclasses import replace

import numpy as np

from .simulator import NOMINAL, simulate_circuits
from .spec import Problem
from .topologies import Circuit

A_VT = 4e-9  # threshold, V m (4 mV um)
A_MU = 0.01e-6  # mobility, m (1 % um)
SAMPLES = 200


def vary(circuit: Circuit, rng: np.random.Generator) -> Circuit:
    def one(d):
        # each device carries half the variance of a pair's difference
        scale = 1 / math.sqrt(2 * d.w * d.l)
        dvth, dmu = rng.standard_normal(2) * (A_VT * scale, A_MU * scale)
        return replace(d, dvth=float(dvth), dmu=float(dmu))

    return replace(circuit, devices=tuple(one(d) for d in circuit.devices))


def monte_carlo(problem: Problem, circuit: Circuit, window: float, seed: int, workers: int,
                pool: Executor, samples: int = SAMPLES) -> dict | None:
    """Offset, rejection and yield at the typical corner. None if every sample failed."""
    rng = np.random.default_rng(seed)
    jobs = [(vary(circuit, rng), NOMINAL, window) for _ in range(samples)]
    chunk = max(1, min(40, -(-samples // workers)))
    extras = tuple(dict.fromkeys((*problem.extras, "rejection")))
    parts = pool.map(lambda part: simulate_circuits(part, problem.cl, problem.vdd, extras),
                     [jobs[i:i + chunk] for i in range(0, samples, chunk)])
    results = [m for part in parts for m in part]
    good = [m for m in results if m is not None]
    if len(good) < 2:
        return None
    offsets = np.array([m["offset_v"] for m in good])
    return {
        "samples": samples,
        "failed": samples - len(good),  # did not bias up; these count against the yield
        "passed": sum(problem.feasible(m) for m in results),
        "offset_mean_v": float(offsets.mean()),
        "offset_sigma_v": float(offsets.std(ddof=1)),
        "offsets_v": [float(f"{v:.4g}") for v in offsets],
        "cmrr_p5_db": float(np.percentile([m["cmrr_db"] for m in good], 5)),
    }
