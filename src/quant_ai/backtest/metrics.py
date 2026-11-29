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


def equity_returns(result: BacktestResult) -> tuple[np.ndarray, np.ndarray, int]:
    """Mixed-market portfolios use UTC daily closes on a 365-day basis."""
    asset = result.asset_classes[0]
    annual_periods = periods_per_year(result.timeframe, asset)
    marked = pd.Series([row.equity for row in result.ledger], dtype=float)
    if AssetClass.CRYPTO in result.asset_classes and any(a.is_us_session for a in result.asset_classes):
        annual_periods = 365
        if len(marked):
            marked.index = pd.DatetimeIndex([row.at for row in result.ledger])
            daily = marked.groupby(marked.index.ceil("D")).last()
            calendar = pd.date_range(daily.index[0], daily.index[-1], freq="D")
            marked = daily.reindex(calendar).ffill()
    path = np.r_[result.starting_capital, marked.to_numpy()]
    returns = np.divide(np.diff(path), path[:-1], out=np.zeros(len(path) - 1), where=path[:-1] > 0)
    return path, returns, annual_periods


def summarize(
    result: BacktestResult, *, min_trades: int = 30, min_periods: int = 20, period_block: int = 5
) -> dict:
    if min(min_trades, min_periods, period_block) < 1:
        raise ValueError("sample limits and block size must be positive")
    path, returns, annual_periods = equity_returns(result)
    blocks = len(returns) // period_block
    enough = len(result.trades) >= min_trades and blocks >= min_periods
    start = result.starting_capital
    dd = drawdown(np.r_[start, [row.equity for row in result.ledger]])
    net = path[-1] / start - 1
    gross = net + (result.ledger[-1].costs / start if result.ledger else 0)
    annualized = None
    if enough and path[-1] > 0:
        exponent = np.log(path[-1] / start) * annual_periods / len(returns)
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
        "period_block": period_block,
        "min_period_blocks": min_periods,
        "min_trades": min_trades,
        "periods": len(returns),
        "periods_per_year": annual_periods,
        "net_profit_usd": float(path[-1] - start),
        "net_return": float(net),
        "gross_return": float(gross),
        "cost_drag": float(gross - net),
        "cost_drag_usd": result.ledger[-1].costs if result.ledger else 0.0,
        "annualized_return": annualized,
        "sharpe": float(returns.mean() / std * sqrt(annual_periods)) if std else None,
        "sortino": float(returns.mean() / downside * sqrt(annual_periods)) if downside else None,
        "calmar": annualized / float(dd.max()) if annualized is not None and dd.max() else None,
        "max_drawdown": float(dd.max()),
        "max_drawdown_duration": _longest(dd > 0),
        "exposure": sum(row.exposed for row in ledger) / len(ledger) if ledger else 0,
        "average_capital_committed": float(np.mean([row.committed for row in ledger])) if ledger else 0,
        "capital_utilization": float(np.mean([row.committed / row.equity for row in positive]))
        if positive
        else 0,
        "idle_cash_pct": float(np.mean([100 * row.cash / row.equity for row in positive]))
        if positive
        else 100,
        **trade_metrics(result.trades, ratios=enough),
        "breakdowns": groups,
    }
