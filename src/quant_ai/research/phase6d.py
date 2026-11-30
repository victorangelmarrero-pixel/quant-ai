"""Frozen local research protocol and exposure-matched timing diagnostic."""

import hashlib
import json
from math import lcm
from pathlib import Path

import numpy as np
import pandas as pd

from quant_ai.backtest.metrics import return_clock
from quant_ai.data.calendar import bar_end_times

PROTOCOL_PATH = Path(__file__).resolve().parents[3] / "docs/PHASE6D_PROTOCOL.json"
PROTOCOL_HASH = "d0b4396e24210f548731237976f3b70f07535bad61bb134d48c0d4573e3f451a"


def protocol():
    payload = PROTOCOL_PATH.read_bytes()
    if hashlib.sha256(payload).hexdigest() != PROTOCOL_HASH:
        raise ValueError("Phase 6D preregistration SHA-256 mismatch")
    return json.loads(payload)


def _scores(exposure, returns):
    return np.fft.irfft(np.fft.rfft(returns) * np.fft.rfft(exposure).conj(), n=len(returns))


def _rank(scores, family):
    p = float(np.mean(scores >= scores[0] - 1e-12))
    return {
        "p_value": p,
        "adjusted_p_value": min(1.0, family * p),
        "minimum_achievable_p": float(np.mean(scores >= scores.max() - 1e-12)),
        "nominal_resolution": 1 / len(scores),
        "minimum_adjusted_p": min(1.0, family * float(np.mean(scores >= scores.max() - 1e-12))),
        "rotations": len(scores),
    }


def timing_scores(exposure, returns, family, *, years=None):
    exposure, returns = np.asarray(exposure, dtype=float), np.asarray(returns, dtype=float)
    if len(exposure) != len(returns) or len(exposure) < 2:
        raise ValueError("timing series must align and contain multiple periods")
    if not np.isfinite(exposure).all() or not np.isfinite(returns).all():
        raise ValueError("timing series must be finite")
    if np.ptp(exposure) == 0 or np.ptp(returns) == 0:
        return {"status": "unavailable: constant commitment or benchmark", "p_value": None}
    scores = _scores(exposure, returns)
    attribution = {
        "status": "conditional on shift exchangeability; descriptive price attribution",
        "mean_committed_equity_fraction": float(exposure.mean()),
        "price_exposure_component": float(scores.mean()),
        "price_timing_component": float(scores[0] - scores.mean()),
        "price_exposed_component": float(scores[0]),
        **_rank(scores, family),
    }
    if years is not None:
        groups = [years == year for year in np.unique(years)]
        lengths = [int(group.sum()) for group in groups]
        orbit = lcm(*lengths)
        conditioned = [_scores(exposure[group], returns[group]) for group in groups]
        attribution["year_conditioned"] = {
            "price_timing_component": float(sum(parts[0] - parts.mean() for parts in conditioned)),
            "orbit_size": orbit,
            "p_value": None,
        }
        if orbit <= 20_000:
            shifts = np.arange(orbit)
            scores = sum(parts[shifts % size] for parts, size in zip(conditioned, lengths, strict=True))
            attribution["year_conditioned"].update(_rank(scores, family))
    return attribution


def timing_attribution(result, markets, *, family, inference=True):
    marked, _, coverage = return_clock(result)
    clock = marked.index
    if coverage["coverage"] != 1 or len(clock) < 2:
        return {"status": "unavailable: incomplete evaluation return clock", "p_value": None}
    covered = {}
    for market in markets:
        ends = pd.DatetimeIndex(bar_end_times(market.bars, market.asset_class, market.timeframe))
        if ends[0] >= clock[0]:
            continue
        closes = pd.Series(market.bars.close.to_numpy(), index=ends)
        # Constant-weight arithmetic benchmark. Incomplete constituent calendars invalidate inference.
        covered[market.symbol] = closes.pct_change().reindex(clock)
    if not covered or pd.DataFrame(covered).isna().any().any():
        return {"status": "unavailable: incomplete benchmark return clock", "p_value": None}
    returns = pd.DataFrame(covered).mean(axis=1)
    prior_equity = np.r_[result.starting_capital, marked.to_numpy()[:-1]]
    if (prior_equity <= 0).any():
        return {"status": "unavailable: trading equity depleted", "p_value": None}
    exposure = np.array([row.committed for row in result.ledger]) / prior_equity
    if inference:
        attribution = timing_scores(exposure, returns, family, years=clock.year.to_numpy())
    else:
        component = float(exposure.mean() * returns.sum())
        exposed = float(np.dot(exposure, returns))
        attribution = {
            "status": "descriptive only: synthetic power below frozen minimum",
            "p_value": None,
            "mean_committed_equity_fraction": float(exposure.mean()),
            "price_exposure_component": component,
            "price_timing_component": exposed - component,
            "price_exposed_component": exposed,
        }
    if "price_exposed_component" in attribution:
        net_simple = np.sum(np.diff(np.r_[result.starting_capital, marked.to_numpy()]) / prior_equity)
        attribution["net_additive_return"] = float(net_simple)
        attribution["net_residual_after_price_exposure"] = float(
            net_simple - attribution["price_exposure_component"]
        )
        attribution["net_minus_price_timing_proxy"] = float(
            net_simple - attribution["price_exposed_component"]
        )
    return attribution | {"benchmark_symbols": sorted(covered)}


def synthetic_calibration():
    rule = protocol()["synthetic"]
    rng = np.random.default_rng(rule["seed"])
    n = rule["periods"]
    hits = np.zeros(2, dtype=int)
    for _ in range(rule["replicates"]):
        exposure = np.roll(np.tile(np.r_[np.ones(8), np.zeros(24)], n // 32), rng.integers(n))
        raw = rng.normal(size=n)
        noise = raw + 0.5 * np.roll(raw, 1) + 0.25 * np.roll(raw, 2)
        for i, returns in enumerate((noise, noise + rule["skill_shift"] * exposure)):
            hits[i] += timing_scores(exposure, returns, 1)["p_value"] <= rule["alpha"]
    fpr, power = hits / rule["replicates"]
    return {
        "false_positive_rate": float(fpr),
        "power": float(power),
        "rejections": hits.tolist(),
        "design": "Circular moving-average noise, eight-period exposure blocks and a conditional mean shift.",
        "passed": bool(fpr <= rule["maximum_false_positive_rate"] and power >= rule["minimum_power"]),
        "parameters": rule,
        "protocol_hash": PROTOCOL_HASH,
    }
