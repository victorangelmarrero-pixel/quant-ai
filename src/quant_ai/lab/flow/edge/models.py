"""Plain linear models in numpy, fitted on the design days with purged folds. The heavier ones live in trees.py."""

from __future__ import annotations

import time

import numpy as np

from quant_ai.lab.flow.edge import trees

RIDGE = [1e-4, 1e-3, 1e-2, 1e-1, 1, 10]  # penalty per observation, on standardised inputs
LASSO = [1e-3, 3e-3, 1e-2, 3e-2, 1e-1]  # share of the largest input-target correlation


def _moments(z, y):
    return z @ z.T / len(y), z @ y / len(y)


def ridge(G, g, penalty):
    return np.linalg.solve(G + penalty * np.eye(len(G)), g)


def lasso(G, g, penalty, sweeps=300):
    w = np.zeros(len(g))
    diag = np.maximum(np.diag(G), 1e-12)
    for _ in range(sweeps):
        old = w.copy()
        for j in range(len(w)):
            r = g[j] - G[j] @ w + G[j, j] * w[j]
            w[j] = np.sign(r) * max(abs(r) - penalty, 0) / diag[j]
        if np.abs(w - old).max() < 1e-7:
            break
    return w


def logistic(z, up, penalty=1e-3, steps=25):
    """Newton steps on P(up). Returns weights and intercept; the score is the log-odds."""
    x = np.vstack([z, np.ones(z.shape[1], np.float32)]).astype(float)
    w, D = np.zeros(len(x)), penalty * np.eye(len(x))
    D[-1, -1] = 0
    for _ in range(steps):
        p = 1 / (1 + np.exp(-np.clip(w @ x, -30, 30)))
        step = np.linalg.solve((x * (p * (1 - p))) @ x.T / x.shape[1] + D + 1e-9 * np.eye(len(x)), x @ (up - p) / x.shape[1] - D @ w)
        w += step
        if np.abs(step).max() < 1e-7:
            break
    return w[:-1], float(w[-1])


def folds(n: int, purge: int, k=5):
    """Contiguous test blocks; training leaves out `purge` samples on both sides (longest signal window plus the horizon)."""
    for part in np.array_split(np.arange(n), k):
        keep = np.ones(n, bool)
        keep[max(part[0] - purge, 0) : part[-1] + purge + 1] = False
        yield keep, part


def fit(z: np.ndarray, y: np.ndarray, kind: str, purge: int) -> dict:
    """`z` standardised (inputs × times). The penalty is the one with the best purged error, never the test days."""
    ok = np.isfinite(y)
    if kind in trees.KINDS:
        return trees.fit(z, y, kind, purge)
    if kind == "logística":
        ok &= y != 0
        w, b = logistic(z[:, ok], (y[ok] > 0).astype(float))
        return {"w": w, "b": b, "penalty": 1e-3}
    base = float(y[ok].mean())
    target = np.where(ok, y - base, 0.0)
    if kind == "mínimos cuadrados":
        G, g = _moments(z[:, ok].astype(float), target[ok])
        return {"w": ridge(G, g, 1e-8), "b": base, "penalty": 0.0}
    grid, solve = (RIDGE, ridge) if kind == "ridge" else (LASSO, lasso)
    error = np.zeros(len(grid))
    for keep, part in folds(len(y), purge):
        G, g = _moments(z[:, keep & ok].astype(float), target[keep & ok])
        top = 1 if kind == "ridge" else np.abs(g).max()
        inside = part[ok[part]]
        for i, p in enumerate(grid):
            error[i] += ((target[inside] - solve(G, g, p * top) @ z[:, inside]) ** 2).sum()
    best = grid[int(error.argmin())]
    G, g = _moments(z[:, ok].astype(float), target[ok])
    return {"w": solve(G, g, best * (1 if kind == "ridge" else np.abs(g).max())), "b": base, "penalty": float(best)}


def score(m: dict, z) -> np.ndarray:
    if "predict" in m:
        return m["predict"](z).astype(float)
    return (m["w"] @ z + m["b"]).astype(float)


def inference_us(m: dict, n=2000) -> float:
    if "predict" in m:
        x, n = np.random.default_rng(0).normal(size=(m["inputs"], 1)).astype(np.float32), 100
        a = time.perf_counter_ns()
        for _ in range(n):
            m["predict"](x)
        return (time.perf_counter_ns() - a) / n / 1e3
    x = np.random.default_rng(0).normal(size=len(m["w"]))
    a = time.perf_counter_ns()
    for _ in range(n):
        float(m["w"] @ x + m["b"])
    return (time.perf_counter_ns() - a) / n / 1e3
