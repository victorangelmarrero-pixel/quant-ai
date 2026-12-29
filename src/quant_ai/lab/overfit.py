"""Tests against luck: PBO by CSCV, White's Reality Check and the Deflated Sharpe Ratio.

References: Bailey, Borwein, López de Prado and Zhu (PBO); White (2000), Econometrica 68; Politis and Romano (1994)
stationary bootstrap; Bailey and López de Prado (2014) DSR. All take the full family, losing strategies included.
"""

from __future__ import annotations

from itertools import combinations
from math import comb, e, erf, exp, log, sqrt
from statistics import NormalDist

import numpy as np

_N = NormalDist()
EULER = 0.5772156649015329


# ---------------------------------------------------------------- PBO
def block_stats(rows, blocks=16):
    """Sums per strategy and chronological block. `rows` yields matrices (strategies × days)."""
    first, second, counts = [], [], None
    for x in rows:
        x = np.asarray(x, float)
        edges = np.linspace(0, x.shape[1], blocks + 1).round().astype(int)
        counts = np.diff(edges)
        first.append(np.add.reduceat(x, edges[:-1], axis=1))
        second.append(np.add.reduceat(x * x, edges[:-1], axis=1))
    return np.concatenate(first), np.concatenate(second), counts


def pbo(first, second, counts, *, metric="sharpe", batch=48, tick=lambda done, total: None) -> dict:
    """Probability of Backtest Overfitting over every way to choose half of the blocks.

    The in-sample winner is the highest metric; ties go to the lowest ID. Its out-of-sample relative rank is
    (average rank) / (N + 1), ties sharing their average, and the logit is ln(w / (1 - w)). PBO is the share of
    logits <= 0. A strategy with no variation in a half has Sharpe 0 there, the same as not trading.
    """
    blocks, n = len(counts), len(first)
    if blocks % 2 or blocks < 4 or n < 2 or min(counts) < 2:
        raise ValueError("PBO needs an even number of blocks with days in each, and at least two strategies")
    total = comb(blocks, blocks // 2)
    chosen = np.zeros((blocks, total), np.float64)
    for j, pick in enumerate(combinations(range(blocks), blocks // 2)):
        chosen[list(pick), j] = 1
    logits, inside, outside = np.empty(total), np.empty(total), np.empty(total)
    winners = np.empty(total, int)
    all1, all2, days = first.sum(1), second.sum(1), counts.sum()

    def score(s1, s2, d):
        if metric == "net":
            return s1
        var = (s2 - s1 * s1 / d) / (d - 1)
        good = var > 1e-12
        out = np.zeros_like(s1)
        np.divide(s1 / d, np.sqrt(var, where=good, out=np.ones_like(var)), out=out, where=good)
        return out

    for start in range(0, total, batch):
        c = chosen[:, start : start + batch]
        d_in = counts @ c
        in1, in2 = first @ c, second @ c
        a = score(in1, in2, d_in)
        b = score(all1[:, None] - in1, all2[:, None] - in2, days - d_in)
        cols = np.arange(c.shape[1])
        win = a.argmax(0)
        at = slice(start, start + c.shape[1])
        winners[at], inside[at], outside[at] = win, a[win, cols], b[win, cols]
        less, equal = (b < outside[at]).sum(0), (b == outside[at]).sum(0)
        w = (less + (equal + 1) / 2) / (n + 1)
        logits[at] = np.log(w / (1 - w))
        tick(min(start + batch, total), total)
    slope, intercept = np.polyfit(inside, outside, 1) if np.ptp(inside) > 1e-12 else (np.nan, np.nan)
    scale = sqrt(252) if metric == "sharpe" else 1
    hist, edges = np.histogram(logits, bins=40)
    names, times = np.unique(winners, return_counts=True)
    top = np.argsort(-times, kind="stable")[:10]
    sample = np.linspace(0, total - 1, min(total, 1500)).astype(int)
    return {
        "pbo": float((logits <= 0).mean()), "combinations": total, "blocks": blocks, "strategies": n,
        "metric": metric, "median_logit": float(np.median(logits)),
        "median_oos_rank": float(np.median(1 / (1 + np.exp(-logits)))),
        "probability_of_loss": float((outside < 0).mean()),
        "in_sample_median": float(np.median(inside) * scale), "out_of_sample_median": float(np.median(outside) * scale),
        "degradation_slope": _num(slope), "degradation_intercept": _num(intercept * scale),
        "distinct_winners": int(len(names)),
        "top_winners": [{"config": int(names[i]), "times": int(times[i])} for i in top],
        "logit_hist": {"counts": hist.tolist(), "edges": edges.round(4).tolist()},
        "scatter": {"in": (inside[sample] * scale).round(4).tolist(), "out": (outside[sample] * scale).round(4).tolist()},
    }  # fmt: skip


# ---------------------------------------------------------------- White's Reality Check
def stationary_weights(days: int, replications: int, block: float, rng) -> np.ndarray:
    """How often each day appears in each stationary-bootstrap sample: (days × replications), float32.

    Each step starts a new random block with probability 1/block, otherwise takes the next day, wrapping around.
    The same weights apply to every strategy, which keeps their correlation.
    """
    out = np.empty((days, replications), np.float32)
    for r in range(replications):
        new = rng.random(days) < 1 / block
        new[0] = True
        starts = rng.integers(0, days, days)
        group = np.maximum.accumulate(np.where(new, np.arange(days), 0))
        out[:, r] = np.bincount((starts[group] + np.arange(days) - group) % days, minlength=days)
    return out


def reality_check(
    rows, days, *, replications=1000, block=10.0, seed=0, benchmark=None, tick=lambda d: None
) -> dict:
    """H0: no strategy beats the benchmark (default: not trading). `rows()` yields (strategies × days) chunks.

    V = max_k √T·mean_k against V* = max_k √T·(mean*_k - mean_k). Also reports the studentised maximum, which
    keeps high-variance strategies from setting the bar on their own.
    """
    rng = np.random.default_rng(seed)
    weights = stationary_weights(days, replications, block, rng)
    best, best_t, winner = -np.inf, -np.inf, -1
    null, null_t = np.full(replications, -np.inf), np.full(replications, -np.inf)
    offset = 0
    for x in rows():
        x = np.asarray(x, np.float32)
        if benchmark is not None:
            x = x - np.asarray(benchmark, np.float32)
        mean, std = x.mean(1, dtype=float), x.std(1, dtype=float)
        live = std > 1e-9
        if (~live).any():  # a constant zero series contributes exactly zero, as in the null
            null, null_t = np.maximum(null, 0), np.maximum(null_t, 0)
            best, best_t = max(best, float(mean[~live].max()) * sqrt(days)), max(best_t, 0.0)
        if live.any():
            y = (x[live] - mean[live, None]).astype(np.float32)
            for start in range(0, replications, 1000):
                boot = (y @ weights[:, start : start + 1000]) / sqrt(days)
                at = slice(start, start + 1000)
                null[at] = np.maximum(null[at], boot.max(0))
                null_t[at] = np.maximum(null_t[at], (boot / std[live, None]).max(0))
            here = mean * sqrt(days)
            if here.max() > best:
                best, winner = float(here.max()), offset + int(here.argmax())
            best_t = max(best_t, float((mean[live] / std[live]).max() * sqrt(days)))
        offset += len(x)
        tick(offset)
    p = (1 + int((null >= best).sum())) / (replications + 1)
    p_t = (1 + int((null_t >= best_t).sum())) / (replications + 1)
    hist, edges = np.histogram(null, bins=40)
    error = sqrt(p * (1 - p) / replications)
    return {
        "p_value": p, "p_value_studentised": p_t, "p_interval": [max(0, p - 1.96 * error), min(1, p + 1.96 * error)],
        "observed_max_mean_daily": best / sqrt(days), "observed_total": best * sqrt(days), "winner": winner,
        "null_mean_total": float(null.mean() * sqrt(days)),
        "null_p95_total": float(np.quantile(null, 0.95) * sqrt(days)),
        "null_interval_total": [float(q * sqrt(days)) for q in np.quantile(null, [0.025, 0.975])],
        "replications": replications, "block": block, "seed": seed, "strategies": offset, "days": days,
        "benchmark": "no operar (cero)" if benchmark is None else "serie indicada",
        "null_hist": {"counts": hist.tolist(), "edges": (edges * sqrt(days)).round(3).tolist()},
    }  # fmt: skip


# ---------------------------------------------------------------- Deflated Sharpe Ratio
def moments(x) -> tuple[float, float, float]:
    """Per-day Sharpe, skewness and (non-excess) kurtosis."""
    x = np.asarray(x, float)
    z = x - x.mean()
    s = z.std()
    if s < 1e-12:
        raise ValueError("la serie no varía: el Sharpe no está definido")
    return float(x.mean() / x.std(ddof=1)), float((z**3).mean() / s**3), float((z**4).mean() / s**4)


def _spread(sr, skew, kurt):
    return max(1 - skew * sr + (kurt - 1) / 4 * sr * sr, 1e-12)


def psr(sr, threshold, days, skew=0.0, kurt=3.0) -> float:
    """Probability that the true Sharpe is above `threshold`. Same frequency (daily) for every input."""
    return _N.cdf((sr - threshold) * sqrt(days - 1) / sqrt(_spread(sr, skew, kurt)))


def expected_max_sharpe(variance, trials) -> float:
    """Largest Sharpe expected from `trials` independent strategies with no skill."""
    trials = max(float(trials), 1.0)
    if trials <= 1:
        return 0.0
    q = lambda p: _N.inv_cdf(min(max(p, 1e-15), 1 - 1e-15))  # noqa: E731
    return sqrt(variance) * ((1 - EULER) * q(1 - 1 / trials) + EULER * q(1 - 1 / (trials * e)))


def min_track_record(sr, threshold, skew, kurt, confidence=0.95) -> float | None:
    if sr <= threshold:
        return None
    return 1 + _spread(sr, skew, kurt) * (_N.inv_cdf(confidence) / (sr - threshold)) ** 2


def dependence(rows, days) -> dict:
    """Effective number of independent trials without ever building a strategies × strategies matrix.

    With standardised rows Z, the sum of all correlations is |Σ z|²/T and the sum of their squares is |ZᵀZ/T|²,
    which only needs a days × days matrix.
    - correlacion_media: N = r + (1 - r)·M with r the average correlation (Bailey and López de Prado, appendix).
    - participacion: (Σ eigenvalues)² / Σ eigenvalues², the number of comparable independent directions.
    """
    gram, total = np.zeros((days, days)), np.zeros(days)
    count, sharpes = 0, []
    for x in rows:
        x = np.asarray(x, float)
        std = x.std(1)
        live = std > 1e-9
        z = ((x[live] - x[live].mean(1, keepdims=True)) / std[live, None]).astype(np.float32)
        gram += z.T @ z
        total += z.sum(0, dtype=float)
        count += int(live.sum())
        sharpes.append(x[live].mean(1) / x[live].std(1, ddof=1))
    if count < 2:
        raise ValueError("hacen falta al menos dos estrategias con operaciones")
    s = np.concatenate(sharpes)
    everything = float(total @ total) / days
    mean_corr = (everything - count) / (count * (count - 1))
    squares = float((gram / days * (gram / days)).sum()) * days * days / days**2
    r = min(max(mean_corr, 0), 1)
    return {
        "trials": count, "sharpe_variance": float(s.var(ddof=1)), "mean_correlation": mean_corr,
        "correlacion_media": r + (1 - r) * count, "participacion": count**2 / squares,
        "max_sharpe": float(s.max()),
    }  # fmt: skip


def deflated_sharpe(x, dep: dict, *, primary="correlacion_media", prior_trials=0) -> dict:
    """DSR of the selected series with a sensitivity table for the number of independent trials."""
    sr, skew, kurt = moments(x)
    days = len(x)
    table = {}
    counts = {k: dep[k] for k in ("correlacion_media", "participacion")} | {"todas": dep["trials"]}
    for name, n in counts.items():
        bar = expected_max_sharpe(dep["sharpe_variance"], n + prior_trials)
        table[name] = {"trials": n + prior_trials, "threshold": bar * sqrt(252), "dsr": psr(sr, bar, days, skew, kurt),
                       "min_track_record_days": _num(min_track_record(sr, bar, skew, kurt))}  # fmt: skip
    return {
        "sharpe": sr * sqrt(252), "sharpe_daily": sr, "skew": skew, "kurtosis": kurt, "days": days,
        "psr_zero": psr(sr, 0, days, skew, kurt), "primary": primary, **table[primary], "sensitivity": table,
        "mean_correlation": dep["mean_correlation"], "sharpe_std_across_trials": sqrt(dep["sharpe_variance"] * 252),
        "prior_trials": prior_trials,
    }  # fmt: skip


def _num(v):
    return None if v is None or not np.isfinite(v) else float(v)


def normal_cdf(x: float) -> float:
    return 0.5 * (1 + erf(x / sqrt(2)))


def logistic(x: float) -> float:
    return 1 / (1 + exp(-x)) if x > -700 else 0.0


def logit(p: float) -> float:
    return log(p / (1 - p))
