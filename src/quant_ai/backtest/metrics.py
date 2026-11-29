"""Performance on the marked equity path and on completed trades."""

from collections import defaultdict
from math import ceil, sqrt

import numpy as np
import pandas as pd

from quant_ai.backtest.engine import BacktestResult, Trade
from quant_ai.data.models import AssetClass, Timeframe


def periods_per_year(timeframe: Timeframe, asset: AssetClass) -> int:
    if asset is AssetClass.CRYPTO:
        return 365 * (86400 // timeframe.seconds)
    return 252 if timeframe is Timeframe.D1 else 252 * ceil(23_400 / timeframe.seconds)


def drawdown(path):
    """Fraction below the running high-water mark along the last axis."""
    underwater = 1 - path / np.maximum.accumulate(path, axis=-1)
    return underwater


def _longest(mask) -> int:
    longest = current = 0
    for active in mask:
        current = current + 1 if active else 0
        longest = max(longest, current)
    return longest


def trade_metrics(trades: list[Trade], *, ratios: bool) -> dict:
    pnl = np.array([t.net_pnl for t in trades], dtype=float)
    wins, losses = pnl[pnl > 0], pnl[pnl < 0]
    return {
        "trade_count": len(trades),
        "gross_pnl_usd": sum(t.gross_pnl for t in trades),
        "net_pnl_usd": float(pnl.sum()),
        "costs_usd": sum(t.costs for t in trades),
        "win_rate": float(len(wins) / len(pnl)) if ratios and len(pnl) else None,
        "profit_factor": float(wins.sum() / -losses.sum()) if ratios and len(losses) else None,
        "expectancy_usd": float(pnl.mean()) if ratios and len(pnl) else None,
        "expectancy_r": (
            float(np.mean([t.net_pnl / t.initial_risk for t in trades])) if ratios and trades else None
        ),
        "average_win_usd": float(wins.mean()) if len(wins) else None,
        "average_loss_usd": float(losses.mean()) if len(losses) else None,
        "max_consecutive_losses": _longest(pnl < 0),
        "average_holding_bars": float(np.mean([t.holding_bars for t in trades])) if trades else None,
    }


def return_clock(result: BacktestResult):
    """Observe completed closes on expected market time; mixed books use UTC days."""
    asset = result.asset_classes[0]
    annual = periods_per_year(result.timeframe, asset)
    marked = pd.Series(
        [row.equity for row in result.ledger],
        index=pd.DatetimeIndex([row.at for row in result.ledger]),
        dtype=float,
    )
    expected = (
        pd.DatetimeIndex(result.expected_return_times) if result.expected_return_times else marked.index
    )
    if AssetClass.CRYPTO in result.asset_classes and any(a.is_us_session for a in result.asset_classes):
        annual = 365
        marked = marked.groupby(marked.index.ceil("D")).last()
        expected = expected.ceil("D").unique()
    observed = len(marked.index.intersection(expected))
    return (
        marked,
        annual,
        {
            "basis": "UTC day" if annual == 365 else result.timeframe.value,
            "expected_periods": len(expected),
            "observed_periods": observed,
            "coverage": min(observed / len(expected), result.bar_coverage) if len(expected) else 0,
        },
    )


def equity_returns(result: BacktestResult) -> tuple[np.ndarray, np.ndarray, int]:
    marked, annual, _ = return_clock(result)
    path = np.r_[result.starting_capital, marked.to_numpy()]
    returns = np.divide(np.diff(path), path[:-1], out=np.zeros(len(path) - 1), where=path[:-1] > 0)
    return path, returns, annual


def average_commitment(result):
    if len(result.risk_marks) < 2:
        return float(np.mean([row.committed for row in result.ledger])) if result.ledger else 0
    start, end = result.risk_marks[0].at, result.risk_marks[-1].at
    if end <= start:
        return 0.0
    dollar_seconds = sum(
        row.committed * (next_row.at - row.at).total_seconds()
        for row, next_row in zip(result.risk_marks, result.risk_marks[1:], strict=False)
    )
    return dollar_seconds / (end - start).total_seconds()


def summarize(
    result: BacktestResult, *, min_trades: int = 30, min_periods: int = 20, period_block: int = 5
) -> dict:
    if min(min_trades, min_periods, period_block) < 1:
        raise ValueError("sample limits and block size must be positive")
    path, returns, annual_periods = equity_returns(result)
    blocks = len(returns) // period_block
    _, _, clock = return_clock(result)
    sample_counts_met = len(result.trades) >= min_trades and blocks >= min_periods
    enough = sample_counts_met and clock["coverage"] == 1
    start = result.starting_capital
    risk = result.risk_marks or result.ledger
    dd = drawdown(np.r_[start, [row.equity for row in risk]])
    period_dd = drawdown(path)
    end = risk[-1].equity if risk else start
    costs = risk[-1].costs if risk else 0
    net = end / start - 1
    gross = net + costs / start
    annualized = None
    if sample_counts_met and clock["expected_periods"] and path[-1] > 0:
        exponent = np.log(path[-1] / start) * annual_periods / clock["expected_periods"]
        if exponent < 709:
            annualized = float(np.expm1(exponent))
    std = returns.std(ddof=1) if enough and len(returns) > 1 else 0
    downside = sqrt(np.square(np.minimum(returns, 0)).mean()) if enough else 0
    groups = {}
    for key in ("symbol", "asset_class", "strategy", "timeframe", "regime"):
        partitions = defaultdict(list)
        for trade in result.trades:
            partitions[str(getattr(trade, key))].append(trade)
        groups[key] = {
            name: trade_metrics(trades, ratios=enough and len(trades) >= min_trades)
            for name, trades in sorted(partitions.items())
        }
    ledger = result.ledger
    positive = [row for row in ledger if row.equity > 0]
    return {
        "label": result.label,
        "survivorship_bias": result.survivorship_bias,
        "claim": result.claim,
        "insufficient_sample": not enough,
        "independent_period_blocks": blocks,
        "block_independence_assumed": True,
        "return_clock": clock,
        "benchmark_status": result.benchmark_status,
        "period_block": period_block,
        "min_period_blocks": min_periods,
        "min_trades": min_trades,
        "periods": len(returns),
        "periods_per_year": annual_periods,
        "net_profit_usd": float(end - start),
        "net_return": float(net),
        "gross_return": float(gross),
        "cost_drag": float(gross - net),
        "cost_drag_usd": costs,
        "annualized_return": annualized,
        "sharpe": float(returns.mean() / std * sqrt(annual_periods)) if std else None,
        "sortino": float(returns.mean() / downside * sqrt(annual_periods)) if downside else None,
        "calmar": annualized / float(dd.max()) if enough and annualized is not None and dd.max() else None,
        "max_drawdown": float(dd.max()),
        "max_drawdown_duration": _longest(period_dd > 0),
        "exposure": sum(row.exposed for row in ledger) / len(ledger) if ledger else 0,
        "average_capital_committed": average_commitment(result),
        "capital_utilization": float(np.mean([row.committed / row.equity for row in positive]))
        if positive
        else 0,
        "idle_cash_pct": float(np.mean([100 * row.cash / row.equity for row in positive]))
        if positive
        else 100,
        "gap_loss_beyond_stop_usd": sum(t.gap_loss_beyond_stop for t in result.trades),
        **trade_metrics(result.trades, ratios=enough),
        "breakdowns": groups,
    }
