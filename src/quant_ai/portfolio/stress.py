"""Stress the fixed plan with synchronized 4D OHLC-block resimulation."""

from math import ceil

import numpy as np

from quant_ai.backtest.leverage import ruin_bootstrap
from quant_ai.config import CapitalConfig, LeverageConfig, PortfolioConfig
from quant_ai.data.models import Timeframe


class _FrozenEntries:
    name = "frozen_portfolio"
    warmup_bars = 0
    entry_indicators = ()

    def __init__(self, candidates):
        self.candidates = {candidate.order.symbol: candidate for candidate in candidates}

    def compute(self, bars):
        candidate = self.candidates[bars.attrs["backtest_symbol"]]
        order = candidate.order
        first = np.arange(len(bars)) == 0
        close = bars.close
        return bars.assign(
            atr=close * 0.01,
            long_entry=first & (order.side == 1),
            short_entry=first & (order.side == -1),
            exit_long=False,
            exit_short=False,
            stop_dist=close * abs(1 - candidate.size.stop / order.entry_ref),
            tp_dist=close * abs(order.target / order.entry_ref - 1),
        )


def stress_plan(candidates, collateral, markets, equity, config: PortfolioConfig, *, as_of, costs):
    """One entry per asset, same frozen proportions on each resampled path."""
    base = {
        "label": "HYPOTHETICAL",
        "max_drawdown_p95": None,
        "terminal_pnl_cvar_05_usd": None,
        "resampled_liquidation_fraction": None,
        "resampled_ruin_fraction": None,
        "samples": 0,
    }
    if not candidates:
        return base | {
            "status": "cash_only",
            "max_drawdown_p95": 0,
            "terminal_pnl_cvar_05_usd": 0,
            "resampled_liquidation_fraction": 0,
            "resampled_ruin_fraction": 0,
        }
    terms = {(c.order.instrument, c.size.leverage) for c in candidates}
    if len(terms) != 1:
        return base | {"status": "heterogeneous instrument terms"}
    instrument, multiplier = terms.pop()
    timeframes = {c.order.timeframe for c in candidates}
    timeframe = next(iter(timeframes)) if len(timeframes) == 1 else Timeframe.D1
    selected = [markets.get((c.order.symbol, timeframe)) for c in candidates]
    if any(m is None or m.bars.empty for m in selected):
        return base | {"status": "missing cached stress paths"}
    limits = config.limits
    run_config = LeverageConfig(
        leverage_simulation_enabled=multiplier > 1,
        max_simulated_leverage=multiplier,
        simulate_shorts=any(c.order.side < 0 for c in candidates),
        bootstrap_samples=config.stress_draws,
    )
    capital = CapitalConfig(
        starting_capital_usd=equity,
        max_position_pct_of_equity=limits.allocation * 100,
        min_cash_reserve_pct=limits.reserve * 100,
        max_open_positions=limits.max_positions,
        max_trades_per_day=limits.max_daily_trades,
        drawdown_halt_pct=100 * limits.drawdown,
        fractional_assumed=config.fractional_assumed,
        min_order_usd=config.min_order_usd,
    )
    try:
        results = ruin_bootstrap(
            selected,
            _FrozenEntries(candidates),
            config=run_config,
            as_of=as_of,
            capital=capital,
            costs=costs,
            instrument_type=instrument,
            multiplier=multiplier,
            _portfolio_statistics=True,
            source_max_bars=config.stress_source_bars,
            max_cost_to_reward=config.max_cost_to_reward,
            _position_overrides={c.order.symbol: collateral[c.order.idempotency_key] for c in candidates},
            max_holding_bars=min(24, ceil(run_config.ruin_horizon_bars / 2)),
        )
    except (ValueError, ArithmeticError):
        return base | {"status": "stress replay unavailable for cached path"}
    if not results["samples"] or not results["fill_path_fraction"]:
        return (
            base
            | results
            | {"status": results["status"] if not results["samples"] else "no fills in stress replay"}
        )
    return (
        base
        | results
        | {
            "executed_weights": {
                c.order.idempotency_key: results["executed_weights"][c.order.symbol] for c in candidates
            },
            "study": "SYNTHETIC frozen entry and brackets; conditional resimulation",
            "stress_timeframe": timeframe.value,
        }
    )
