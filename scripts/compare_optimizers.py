"""Compare search methods on the same problem and simulation budget. Prints Markdown tables.

    python scripts/compare_optimizers.py [seeds] [topology ...]

Typical corner only, so that one evaluation is one simulated circuit.
"""

import sys
import time

import numpy as np
from scipy.linalg import cho_factor, cho_solve
from scipy.optimize import differential_evolution, minimize
from scipy.stats import norm

from circuit_sizer.cma import cma_es
from circuit_sizer.optimizer import WORST, Sizer
from circuit_sizer.simulator import NOMINAL
from circuit_sizer.spec import FAILED, Problem, Spec
from circuit_sizer.topologies import TOPOLOGIES

BUDGET = 1500
BAYES_BUDGET = 240  # its own arithmetic grows with the cube of this


class Track:
    """Counts circuits and remembers when targets were first met."""

    def __init__(self, key: str, seed: int):
        top = TOPOLOGIES[key]
        problem = Problem(key, tuple(Spec(k, v) for k, v in top.defaults.items()), cl=top.cl)
        self.sizer = Sizer(problem, robust=False, seed=seed)
        self.rng = np.random.default_rng(seed)
        self.hand = self.sizer.encode(top.clip(top.hand(problem)))
        self.dim = len(self.hand)

    def cost(self, points) -> np.ndarray:
        room = BUDGET - self.sizer.simulations
        if room <= 0:
            return np.full(len(points), FAILED)
        costs = self.sizer._evaluate(list(points[:room]), (NOMINAL,), "compare")
        return np.append(costs, np.full(len(points) - len(costs), FAILED))

    def near_hand(self, n, spread=0.12):
        pop = np.clip(self.hand + self.rng.normal(0, spread, (n, self.dim)), 0, 1)
        pop[0] = self.hand
        return pop


def random_search(t: Track):
    while t.sizer.simulations < BUDGET:
        t.cost(t.rng.random((50, t.dim)))


def nelder_mead(t: Track):
    minimize(lambda u: float(t.cost([u])[0]), t.hand, method="Nelder-Mead", bounds=[(0, 1)] * t.dim,
             options={"maxfev": BUDGET, "adaptive": True, "xatol": 1e-5, "fatol": 1e-6})


def evolution(t: Track, generations=None):
    pop = np.vstack([t.near_hand(20), t.rng.random((20, t.dim))])
    differential_evolution(lambda x: t.cost(x.T), [(0, 1)] * t.dim, init=pop, vectorized=True,
                           maxiter=generations or BUDGET // 40 - 1, updating="deferred", polish=False,
                           tol=0, mutation=(0.4, 0.9), recombination=0.8, rng=t.rng)


def cma(t: Track):
    cma_es(t.cost, t.hand, 0.15, BUDGET, 14, t.rng)


def hybrid(t: Track):
    evolution(t, 19)
    cma_es(t.cost, t.sizer.best[1], 0.06, BUDGET - t.sizer.simulations, 14, t.rng)


def bayesian(t: Track):
    """Gaussian process with a Matern 5/2 kernel and expected improvement, four points a round."""
    xs = np.vstack([t.near_hand(10), t.rng.random((30, t.dim))])
    ys = t.cost(xs)

    def kernel(a, b, length):
        r = np.sqrt(5 * np.maximum(((a[:, None] - b[None]) ** 2).sum(-1), 0)) / length
        return (1 + r + r * r / 3) * np.exp(-r)

    while t.sizer.simulations < BAYES_BUDGET:
        z = np.log1p(np.minimum(ys, 50) - ys.min())  # squash failures and far misses
        z = (z - z.mean()) / z.std()
        best_fit = None
        for length in (0.3, 0.6, 1.2, 2.4):
            factor = cho_factor(kernel(xs, xs, length) + 1e-3 * np.eye(len(xs)), lower=True)
            alpha = cho_solve(factor, z)
            evidence = -0.5 * z @ alpha - np.log(np.diag(factor[0])).sum()
            if best_fit is None or evidence > best_fit[0]:
                best_fit = evidence, length, factor, alpha
        _, length, factor, alpha = best_fit
        top = xs[np.argsort(ys)[:4]]
        pool = [t.rng.random((1000, t.dim))]
        pool += [np.clip(p + t.rng.normal(0, s, (300, t.dim)), 0, 1) for p in top for s in (0.02, 0.08)]
        pool = np.vstack(pool)
        cross = kernel(pool, xs, length)
        mean = cross @ alpha
        sd = np.sqrt(np.maximum(1 - (cross * cho_solve(factor, cross.T).T).sum(1), 1e-9))
        gain = (z.min() - mean) / sd
        improvement = sd * (gain * norm.cdf(gain) + norm.pdf(gain))
        picks = []
        for i in np.argsort(-improvement):  # spread the round out so points are not near-copies
            if all(np.abs(pool[i] - pool[j]).max() > 0.02 for j in picks):
                picks.append(i)
            if len(picks) == 4:
                break
        xs = np.vstack([xs, pool[picks]])
        ys = np.append(ys, t.cost(pool[picks]))


METHODS = {
    "Random": random_search, "Nelder-Mead from the hand calculation": nelder_mead,
    "Differential evolution": evolution, "CMA-ES from the hand calculation": cma,
    "Evolution, then CMA-ES (what we use)": hybrid, f"Bayesian, {BAYES_BUDGET} circuits": bayesian,
}


def run(key: str, method, seeds: int) -> str:
    first, power, clock = [], [], time.time()
    for seed in range(1, seeds + 1):
        t = Track(key, seed)
        assert t.sizer.best[0] == WORST
        method(t)
        t.sizer.pool.shutdown()
        met = [h for h in t.sizer.history if h["feasible"]]
        first.append(met[0]["simulations"] if met else np.inf)
        power.append(met[-1]["nominal"]["power_w"] * 1e6 if met else np.inf)
    ok = np.isfinite(power)
    seconds = (time.time() - clock) / seeds
    if not ok.any():
        return f"0 of {seeds} | – | – | – | {seconds:.0f} s"
    middle = f"{np.median(first):.0f}" if np.isfinite(np.median(first)) else "–"
    p = np.array(power)[ok]
    return f"{ok.sum()} of {seeds} | {middle} | {np.median(p):.1f} µW | {p.min():.1f} to {p.max():.1f} | {seconds:.0f} s"


def main() -> int:
    seeds = int(sys.argv[1]) if len(sys.argv) > 1 else 8
    keys = sys.argv[2:] or list(TOPOLOGIES)
    for key in keys:
        print(f"\n### {TOPOLOGIES[key].title}\n")
        print("| Method | Runs that met every target | Circuits until first pass (median) "
              "| Final power (median) | Range | Time per run |\n|---|---|---|---|---|---|")
        for name, method in METHODS.items():
            print(f"| {name} | {run(key, method, seeds)} |", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
