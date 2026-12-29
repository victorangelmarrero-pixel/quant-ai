"""Heavier models in plain numpy, only to check whether complexity adds anything over ridge: boosted trees, a forest and a small network.

All three stop where the last fifth of the design days says so, with a purged gap. The seed is fixed.
"""

from __future__ import annotations

import numpy as np

KINDS = ("árboles reforzados", "bosque aleatorio", "red pequeña")
BINS = 32


def _grow(bins, target, rows, depth, rng, *, columns=1.0, leaf=200, shrink=50.0):
    """One tree on binned inputs: per level, the feature and cut of each node. Every node of a level splits at once."""
    F, node = len(bins), np.zeros(len(rows), np.int64)
    y, levels = target[rows], []
    for level in range(depth):
        n = 2**level
        gain, cut, feature = np.zeros(n), np.full(n, BINS), np.zeros(n, np.int64)  # cut = BINS sends everything left
        for f in np.flatnonzero(rng.random(F) < columns) if columns < 1 else range(F):
            at = node * BINS + bins[f, rows]
            s = np.bincount(at, y, n * BINS).reshape(n, BINS).cumsum(1)
            c = np.bincount(at, minlength=n * BINS).reshape(n, BINS).cumsum(1)
            S, C = s[:, -1:], c[:, -1:]
            g = s**2 / (c + shrink) + (S - s) ** 2 / (C - c + shrink) - S**2 / (C + shrink)
            g[(c < leaf) | (C - c < leaf)] = 0
            k = g.argmax(1)
            v = g[np.arange(n), k]
            better = v > gain
            gain[better], cut[better], feature[better] = v[better], k[better], f
        levels.append((feature, cut))
        node = node * 2 + (bins[feature[node], rows] > cut[node])
    n = 2**depth
    return levels, np.bincount(node, y, n) / (np.bincount(node, minlength=n) + shrink)


def _apply(tree, bins):
    levels, values = tree
    node, every = np.zeros(bins.shape[1], np.int64), np.arange(bins.shape[1])
    for feature, cut in levels:
        node = node * 2 + (bins[feature[node], every] > cut[node])
    return values[node]


def _binned(z, edges):
    return np.stack([np.searchsorted(e, x, side="left") for e, x in zip(edges, z, strict=True)]).astype(np.int64)


def fit(z, y, kind, purge, seed=0) -> dict:
    rng, ok = np.random.default_rng(seed), np.isfinite(y)
    base, spread = float(y[ok].mean()), float(y[ok].std())
    last = int(len(y) * 0.8)
    train, check = np.flatnonzero(ok[: last - purge]), last + np.flatnonzero(ok[last:])
    target = np.where(ok, y - base, 0.0)
    if kind == "red pequeña":
        return _network(z, target / spread, train, check, rng, base, spread)
    edges = [np.unique(np.quantile(x[train], np.arange(1, BINS) / BINS)) for x in z]
    bins = _binned(z, edges)
    trees, total, best, keep = [], np.zeros(len(y)), np.inf, 0
    boosted = kind == "árboles reforzados"
    for i in range(150 if boosted else 60):
        if boosted:
            rows = rng.choice(train, len(train) // 3, replace=False)
            tree = _grow(bins, target - total, rows, 3, rng)
            tree = (tree[0], tree[1] * 0.05)
        else:
            # Whole five-minute stretches are drawn, so neighbours do not leak between trees.
            groups = np.array_split(train, max(len(train) // 3000, 2))
            tree = _grow(bins, target, np.concatenate([groups[k] for k in rng.integers(0, len(groups), len(groups) // 2 + 1)]), 6, rng, columns=0.3)
        trees.append(tree)
        total += _apply(tree, bins)
        guess = total[check] if boosted else total[check] / (i + 1)
        error = ((target[check] - guess) ** 2).mean()
        if error < best:
            best, keep = error, i + 1
        elif boosted and i + 1 - keep >= 25:
            break
    used = trees[: max(keep, 1)] if boosted else trees
    scale = 1.0 if boosted else 1 / len(used)

    def predict(x):
        b = _binned(x, edges)
        return base + scale * np.sum([_apply(t, b) for t in used], 0)

    return {"predict": predict, "inputs": len(z), "penalty": float(len(used))}


def _network(z, y, train, check, rng, base, spread, hidden=24, batch=512, rate=3e-3, epochs=20):
    """One hidden layer, Adam, weight decay."""
    w = [rng.normal(0, len(z) ** -0.5, (hidden, len(z))), np.zeros((hidden, 1)), np.zeros((1, hidden))]
    m, v, step, best, kept = [np.zeros_like(x) for x in w], [np.zeros_like(x) for x in w], 0, np.inf, None
    for _ in range(epochs):
        order = rng.permutation(train)
        for k in range(0, len(order), batch):
            pick = order[k : k + batch]
            x = z[:, pick]
            h = np.tanh(w[0] @ x + w[1])
            e = (w[2] @ h - y[pick]) / len(pick)
            back = (w[2].T @ e) * (1 - h**2)
            grads, step = [back @ x.T + 1e-4 * w[0], back.sum(1, keepdims=True), e @ h.T + 1e-4 * w[2]], step + 1
            for i, g in enumerate(grads):
                m[i], v[i] = 0.9 * m[i] + 0.1 * g, 0.999 * v[i] + 0.001 * g**2
                w[i] = w[i] - rate * (m[i] / (1 - 0.9**step)) / (np.sqrt(v[i] / (1 - 0.999**step)) + 1e-8)
        error = ((y[check] - (w[2] @ np.tanh(w[0] @ z[:, check] + w[1]))[0]) ** 2).mean()
        if error < best:
            best, kept = error, [x.copy() for x in w]
    a, b, c = kept
    return {"predict": lambda x: base + spread * (c @ np.tanh(a @ x + b))[0], "inputs": len(z), "penalty": 1e-4}
