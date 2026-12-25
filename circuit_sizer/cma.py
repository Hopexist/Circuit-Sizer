"""Covariance matrix adaptation (CMA-ES), after Hansen's tutorial, arXiv:1604.00772.

Learns which sizes have to move together, uses only the ranking of candidates (so the
jump in cost at the edge of the feasible region is harmless), and evaluates in batches.
"""

from __future__ import annotations

from collections.abc import Callable

import numpy as np


def cma_es(cost: Callable[[list[np.ndarray]], np.ndarray], start: np.ndarray, sigma: float,
           evaluations: int, batch: int, rng: np.random.Generator, stop_sigma: float = 2e-4) -> None:
    """Minimize over the unit box. `cost` takes a list of points and keeps track of the best."""
    n = len(start)
    parents = batch // 2
    w = np.log(parents + 0.5) - np.log(np.arange(1, parents + 1))
    w /= w.sum()
    mu = 1 / (w**2).sum()
    c_sigma = (mu + 2) / (n + mu + 5)
    damping = 1 + 2 * max(0.0, np.sqrt((mu - 1) / (n + 1)) - 1) + c_sigma
    c_c = (4 + mu / n) / (n + 4 + 2 * mu / n)
    c_1 = 2 / ((n + 1.3) ** 2 + mu)
    c_mu = min(1 - c_1, 2 * (mu - 2 + 1 / mu) / ((n + 2) ** 2 + mu))
    expected = np.sqrt(n) * (1 - 1 / (4 * n) + 1 / (21 * n**2))

    mean, cov = np.array(start, float), np.eye(n)
    path_sigma, path_c = np.zeros(n), np.zeros(n)
    for generation in range(1, evaluations // batch + 1):
        scale, basis = np.linalg.eigh(cov)
        scale = np.sqrt(np.maximum(scale, 1e-20))
        steps = (rng.standard_normal((batch, n)) * scale) @ basis.T
        points = mean + sigma * steps
        inside = np.clip(points, 0, 1)
        # Out-of-box samples are judged at the nearest wall, plus a charge for the distance.
        costs = np.asarray(cost(list(inside))) + 10 * ((points - inside) ** 2).sum(axis=1)
        best = steps[np.argsort(costs, kind="stable")[:parents]]
        move = w @ best
        mean = mean + sigma * move

        whitened = basis @ ((basis.T @ move) / scale)
        path_sigma = (1 - c_sigma) * path_sigma + np.sqrt(c_sigma * (2 - c_sigma) * mu) * whitened
        length = np.linalg.norm(path_sigma)
        steady = length / np.sqrt(1 - (1 - c_sigma) ** (2 * generation)) < (1.4 + 2 / (n + 1)) * expected
        path_c = (1 - c_c) * path_c + steady * np.sqrt(c_c * (2 - c_c) * mu) * move
        cov = (
            (1 - c_1 - c_mu + (not steady) * c_1 * c_c * (2 - c_c)) * cov
            + c_1 * np.outer(path_c, path_c)
            + c_mu * (best.T * w) @ best
        )
        cov = (cov + cov.T) / 2
        sigma *= float(np.exp((c_sigma / damping) * (length / expected - 1)))
        if sigma * scale.max() < stop_sigma:
            return
