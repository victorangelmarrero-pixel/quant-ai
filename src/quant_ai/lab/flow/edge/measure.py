"""Does a signal explain, does it predict, and for how long. Uncertainty comes from five-minute blocks, not from single samples."""

from __future__ import annotations

from math import erfc, sqrt

import numpy as np

from quant_ai.lab.flow.edge.features import STEP, Day

MS = 1_000_000
TIMES = [10, 50, 100, 250, 500, 1000, 2000, 5000, 10_000, 30_000, 60_000, 300_000, 600_000, 900_000, 1_800_000]  # ms
JUMPS = [1, 2, 5, 10]
DELAYS = [0, 1, 5, 10, 25, 50, 100, 250, 500, 1000, 2000, 5000]  # ms
BLOCK = 300  # seconds
NEEDED = 100  # non-overlapping stretches in one test day


def horizons(day_seconds: float, precision_ms=1.0):
    """Every horizon with whether this data can answer it."""
    out = [{"key": f"{h}ms", "ms": h, "jumps": None, "enough": day_seconds * 1000 / h >= NEEDED and h >= 2 * precision_ms} for h in TIMES]
    return out + [{"key": f"{j}c", "ms": None, "jumps": j, "enough": True} for j in JUMPS]


def future(d: Day, t: np.ndarray, h: dict, delay=0) -> np.ndarray:
    """Mid-price move in ticks from t+delay. NaN when the day ends first."""
    begin = t + delay
    now = d.mid[np.maximum(d.at(begin), 0)]
    if h["jumps"]:
        k = np.searchsorted(d.jump_ts, begin, side="right") + h["jumps"] - 1
        ok = k < len(d.jump_ts)
        return np.where(ok, d.jump_mid[np.minimum(k, len(d.jump_ts) - 1)] - now, np.nan)
    when = begin + h["ms"] * MS
    return np.where(when <= d.end, d.mid[np.maximum(d.at(when), 0)] - now, np.nan)


def ranks(x: np.ndarray) -> np.ndarray:
    """Average ranks scaled to mean 0 and deviation 1 along the last axis; ties share their rank, NaN becomes 0."""
    x = np.atleast_2d(x)
    out = np.zeros(x.shape, np.float32)
    for i, v in enumerate(x):
        ok = np.isfinite(v)
        if not ok.any():
            continue
        _, inverse, n = np.unique(v[ok], return_inverse=True, return_counts=True)
        r = (np.cumsum(n) - (n - 1) / 2)[inverse]
        s = r.std()
        if s > 0:
            out[i, ok] = (r - r.mean()) / s
    return out


def blocks(n: int, step=STEP) -> int:
    return n // (BLOCK * 10**9 // step)


def by_block(X: np.ndarray, y: np.ndarray, step=STEP) -> np.ndarray:
    """Contribution of each block to the rank correlation: (signals × blocks). Inputs already standardised."""
    size = BLOCK * 10**9 // step
    b = blocks(len(y), step)
    return np.stack([X[:, i * size : (i + 1) * size] @ y[i * size : (i + 1) * size] / size for i in range(b)], 1)


def t_of(c: np.ndarray) -> np.ndarray:
    s = c.std(-1, ddof=1)
    return np.where(s > 0, c.mean(-1) / np.where(s > 0, s, 1) * sqrt(c.shape[-1]), 0.0)


def p_of(t) -> np.ndarray:
    return np.vectorize(lambda v: erfc(abs(v) / sqrt(2)), otypes=[float])(t)


def benjamini_hochberg(p: np.ndarray) -> np.ndarray:
    """Adjusted p-values (q) over everything given."""
    flat = p.ravel()
    order = np.argsort(flat)
    q = np.minimum.accumulate((flat[order] * len(flat) / np.arange(1, len(flat) + 1))[::-1])[::-1]
    out = np.empty(len(flat))
    out[order] = np.minimum(q, 1)
    return out.reshape(p.shape)


def bootstrap(c: np.ndarray, replications=2000, block=3.0, seed=0) -> tuple[float, float]:
    """95% interval of the mean of block values, resampled in runs."""
    from quant_ai.lab.overfit import stationary_weights

    w = stationary_weights(len(c), replications, block, np.random.default_rng(seed))
    return tuple(float(v) for v in np.quantile(c @ w / len(c), [0.025, 0.975]))


def shifted_max(X, Y, step=STEP) -> np.ndarray:
    """Control with real signals at the wrong time: for every whole-block rotation, the largest |t| over signals and horizons."""
    size = BLOCK * 10**9 // step
    b = blocks(X.shape[1], step)
    x = X[:, : b * size].reshape(len(X), b, size).transpose(1, 0, 2)
    y = Y[:, : b * size].reshape(len(Y), b, size).transpose(1, 2, 0)
    out = []
    for k in range(2, b - 1):
        c = np.stack([x[(i + k) % b] @ y[i] / size for i in range(b)])  # blocks × signals × horizons
        out.append(np.abs(t_of(np.moveaxis(c, 0, -1))))
    return np.stack(out)


class Scale:
    """Centre, spread and limits learned on the design day and applied unchanged later."""

    def __init__(self, X):
        self.low, self.high = np.nanquantile(X, 0.001, axis=1)[:, None], np.nanquantile(X, 0.999, axis=1)[:, None]
        z = np.clip(X, self.low, self.high)
        self.mean, self.std = np.nanmean(z, 1)[:, None], np.nanstd(z, 1)[:, None]

    def __call__(self, X):
        z = (np.clip(X, self.low, self.high) - self.mean) / np.where(self.std > 0, self.std, 1)
        return np.nan_to_num(z).astype(np.float32)


def fit_line(z, y):
    """Slope and intercept per signal for one target."""
    ok = np.isfinite(y)
    z, y = z[:, ok].astype(float), y[ok]
    zc = z - z.mean(1, keepdims=True)
    slope = zc @ (y - y.mean()) / np.maximum((zc**2).sum(1), 1e-12)
    return slope, y.mean() - slope * z.mean(1)


def r2(prediction, y, base) -> float:
    ok = np.isfinite(y)
    return float(1 - ((y[ok] - prediction[ok]) ** 2).sum() / max(((y[ok] - base) ** 2).sum(), 1e-12))


def mutual_information(x, y, edges, shifts=12) -> float:
    """Bits between signal decile and up/flat/down, minus what the same signal shows at the wrong time."""
    a, b = np.searchsorted(edges, x), np.sign(y).astype(int) + 1

    def bits(a):
        n = np.bincount(a * 3 + b, minlength=3 * (len(edges) + 1)).reshape(-1, 3) / len(b)
        e = n.sum(1, keepdims=True) * n.sum(0, keepdims=True)
        return float((n[n > 0] * np.log2(n[n > 0] / e[n > 0])).sum())

    n = len(a)
    return bits(a) - float(np.mean([bits(np.roll(a, (k + 1) * n // (shifts + 2))) for k in range(shifts)]))


def autocorrelation(x, lags) -> list[float]:
    x = x - x.mean()
    v = float(x @ x)
    return [float(x[k:] @ x[: len(x) - k] / v) if v > 0 else 0.0 for k in lags]


def change_point(c: np.ndarray, replications=1000, seed=0) -> dict:
    """Largest CUSUM of block values against random orders. A small p says the strength changed inside the sample."""
    z = c - c.mean()
    s = c.std()
    if s == 0:
        return {"p": 1.0, "at": None}
    path = np.abs(np.cumsum(z))
    rng = np.random.default_rng(seed)
    null = [np.abs(np.cumsum(rng.permutation(z))).max() for _ in range(replications)]
    return {"p": float((1 + (np.array(null) >= path.max()).sum()) / (replications + 1)), "at": int(path.argmax())}


def half_life(delays, remaining) -> float | None:
    """First delay at which half of the move is gone, interpolated. None when it never happens in the range."""
    r = np.asarray(remaining, float)
    if not r[0] > 0:
        return None
    below = np.flatnonzero(r <= r[0] / 2)
    if not len(below):
        return None
    k = below[0]
    x0, x1, y0, y1 = delays[k - 1], delays[k], r[k - 1], r[k]
    return float(x0 + (x1 - x0) * (y0 - r[0] / 2) / max(y0 - y1, 1e-12))
