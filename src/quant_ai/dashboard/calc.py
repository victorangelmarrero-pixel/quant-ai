"""Pure, deterministic dashboard maths. Nothing here touches disk or the network."""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import date, datetime

import numpy as np
import pandas as pd

FRESHNESS = ("real-time", "delayed", "stale", "unavailable")


def classify_freshness(
    last_bar_end: datetime | None,
    now: datetime,
    bar_seconds: int,
    *,
    provider_realtime: bool = False,
    market_open: bool = True,
) -> str:
    """real-time only when the provider is a real-time feed AND the newest bar is current.

    Free Yahoo data is never labelled real-time. When the market is closed the newest bar is as
    fresh as it can be, so it is 'delayed' (not stale) if it is the last session's bar.
    """
    if last_bar_end is None:
        return "unavailable"
    age = (now - last_bar_end).total_seconds()
    if age < -60:
        return "unavailable"  # timestamp from the future: refuse to trust it
    if not market_open:
        return "delayed" if age <= 4 * 86400 else "stale"
    if age <= 2 * bar_seconds:
        return "real-time" if provider_realtime else "delayed"
    if age <= 6 * bar_seconds:
        return "delayed"
    return "stale"


def drawdown_series(equity: pd.Series) -> pd.Series:
    peak = equity.cummax()
    return (equity / peak - 1.0).where(peak > 0, 0.0)


def max_drawdown(equity: pd.Series) -> float:
    return float(drawdown_series(equity).min()) if len(equity) else 0.0


def daily_flow_adjusted_returns(equity: pd.Series, flows: pd.Series | None = None) -> pd.Series:
    """r_t = (E_t - F_t) / E_{t-1} - 1: external deposits are removed from performance."""
    equity = equity.astype(float).sort_index()
    f = pd.Series(0.0, index=equity.index) if flows is None else flows.reindex(equity.index).fillna(0.0)
    prev = equity.shift(1)
    r = (equity - f) / prev - 1.0
    return r.where(prev > 0).dropna()


def twr(equity: pd.Series, flows: pd.Series | None = None) -> float | None:
    r = daily_flow_adjusted_returns(equity, flows)
    return float((1.0 + r).prod() - 1.0) if len(r) else None


def period_returns(equity: pd.Series, freq: str, flows: pd.Series | None = None) -> pd.Series:
    """Compounded flow-adjusted returns per 'D', 'W' (ISO week) or 'M' calendar period."""
    r = daily_flow_adjusted_returns(equity, flows)
    if freq == "D" or r.empty:
        return r
    rule = {"W": "W-SUN", "M": "ME"}[freq]
    idx = pd.DatetimeIndex(r.index)
    return (1.0 + r.set_axis(idx)).resample(rule).prod().sub(1.0)[lambda s: s.index.notna()]


def distribution(values: pd.Series) -> dict[str, float | int | None]:
    v = values.dropna().astype(float)
    if v.empty:
        return {"count": 0}
    q = v.quantile([0.05, 0.25, 0.5, 0.75, 0.95])
    return {
        "count": int(len(v)),
        "mean": float(v.mean()),
        "median": float(q.loc[0.5]),
        "p5": float(q.loc[0.05]),
        "p25": float(q.loc[0.25]),
        "p75": float(q.loc[0.75]),
        "p95": float(q.loc[0.95]),
        "worst": float(v.min()),
        "best": float(v.max()),
        "hit_rate": float((v > 0).mean()),
        "probability_losing": float((v < 0).mean()),
    }


def xirr(cashflows: Sequence[tuple[date, float]], *, min_days: int = 30) -> float | None:
    """Money-weighted return (annualised). None when there is not enough information.

    Convention: deposits are negative (money leaves the investor), the final account value is a
    positive flow. Requires at least one of each sign and a span of `min_days`.
    """
    if len(cashflows) < 2:
        return None
    amounts = np.array([a for _, a in cashflows], dtype=float)
    if not (amounts > 0).any() or not (amounts < 0).any():
        return None
    d0 = min(d for d, _ in cashflows)
    years = np.array([(d - d0).days / 365.25 for d, _ in cashflows])
    if (max(d for d, _ in cashflows) - d0).days < min_days:
        return None

    def npv(rate: float) -> float:
        return float(np.sum(amounts / (1.0 + rate) ** years))

    lo, hi = -0.999, 1e6
    f_lo, f_hi = npv(lo), npv(hi)
    if not (math.isfinite(f_lo) and math.isfinite(f_hi)) or f_lo * f_hi > 0:
        return None
    for _ in range(200):
        mid = (lo + hi) / 2
        f_mid = npv(mid)
        if f_lo * f_mid <= 0:
            hi = mid
        else:
            lo, f_lo = mid, f_mid
    return (lo + hi) / 2


def mwr_from_ledger(
    initial: float, start: date, contributions: Sequence[tuple[date, float]], end_equity: float, end: date
) -> float | None:
    flows = [(start, -float(initial)), *[(d, -float(a)) for d, a in contributions], (end, float(end_equity))]
    return xirr(flows)


def benchmark_curve(
    bars: pd.DataFrame,
    initial: float,
    contributions: Sequence[tuple[date, float]] = (),
    *,
    reinvest_dividends: bool = True,
) -> pd.Series:
    """Buy-and-hold with the SAME cash flows. `bars` needs ts, close, dividend (daily).

    Contributions buy shares at that day's close (or the next available). Dividends are
    reinvested at the ex-date close when `reinvest_dividends`. Prices are split-adjusted but
    NOT dividend-adjusted (Yahoo basis here), so reinvestment makes this a total-return proxy.
    """
    b = bars.copy()
    b["day"] = pd.to_datetime(b["ts"], utc=True).dt.tz_convert("America/New_York").dt.date
    b = b.drop_duplicates("day", keep="last").set_index("day").sort_index()
    if b.empty:
        return pd.Series(dtype=float)
    flows = {}
    for d, a in contributions:
        flows[d] = flows.get(d, 0.0) + float(a)
    days = list(b.index)
    shares, out = 0.0, {}
    pending = dict(flows)
    first = days[0]
    shares += initial / float(b.loc[first, "close"])
    for d in days:
        row = b.loc[d]
        if reinvest_dividends and "dividend" in row and pd.notna(row["dividend"]) and row["dividend"] > 0:
            shares += shares * float(row["dividend"]) / float(row["close"])
        due = [k for k in pending if k <= d]
        for k in due:
            shares += pending.pop(k) / float(row["close"])
        out[d] = shares * float(row["close"])
    return pd.Series(out, dtype=float)


def cash_curve(
    index: Sequence[date], initial: float, contributions: Sequence[tuple[date, float]]
) -> pd.Series:
    flows: dict[date, float] = {}
    for d, a in contributions:
        flows[d] = flows.get(d, 0.0) + float(a)
    total, out = float(initial), {}
    for d in index:
        total += sum(a for k, a in list(flows.items()) if k <= d)
        for k in [k for k in flows if k <= d]:
            flows.pop(k)
        out[d] = total
    return pd.Series(out, dtype=float)


def hypothetical_projection(
    initial: float,
    contribution: float,
    every_days: int,
    annual_return: float,
    years: float,
) -> pd.DataFrame:
    """Deterministic compounding. HYPOTHETICAL: `annual_return` is an input, not a forecast."""
    steps = int(years * 365.25)
    daily = (1.0 + annual_return) ** (1 / 365.25) - 1.0
    bal, dep, rows = float(initial), float(initial), []
    for day in range(steps + 1):
        if day and every_days > 0 and day % every_days == 0:
            bal += contribution
            dep += contribution
        rows.append((day, bal, dep))
        bal *= 1.0 + daily
    return pd.DataFrame(rows, columns=["day", "balance", "deposited"])


def scaling_table(balances: Sequence[float], net_return: float, fixed_cost_per_trade: float, trades: int):
    """What the same percentage return and a fixed per-trade cost mean at different balances."""
    rows = []
    for b in balances:
        gross = b * net_return
        fixed = fixed_cost_per_trade * trades
        rows.append(
            {
                "balance": b,
                "pnl_at_return": gross,
                "fixed_costs": fixed,
                "fixed_cost_share_of_pnl": (fixed / abs(gross)) if gross else None,
            }
        )
    return pd.DataFrame(rows)
