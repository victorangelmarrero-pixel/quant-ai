"""Hypothetical instruments, cached path resampling, and scenario metrics."""

from dataclasses import replace

import numpy as np
import pandas as pd

from quant_ai.backtest import SYNTHETIC
from quant_ai.backtest.engine import RAW, SPLIT_ADJUSTED, run_backtest
from quant_ai.backtest.leverage_math import SimulationTerms
from quant_ai.backtest.metrics import equity_returns, summarize
from quant_ai.config import INSTRUMENT_RULES, InstrumentRules, LeverageConfig
from quant_ai.data.models import AssetClass, Timeframe

HISTORICAL_PATH = "HISTORICAL PATH (cached data, survivorship-biased)"
DERIVED = "SYNTHETIC-DERIVED daily-reset ETF"
FUNDING_SCENARIOS = (-5, 0, 1, 5, 10)


def supports_instrument(market, instrument):
    if instrument == "perp":
        return market.asset_class is AssetClass.CRYPTO
    if instrument == "margin":
        return market.asset_class.is_us_session
    if instrument == "leveraged_etf":
        return market.asset_class.is_us_session and market.timeframe is Timeframe.D1
    return instrument == "spot"


def daily_reset_etf(market, multiple, rules, as_of=None):
    """Compound closes and apply the same reset to each observable daily open/range."""
    if not supports_instrument(market, "leveraged_etf"):
        raise ValueError("daily-reset ETFs require a daily US-session underlying")
    bars = market.snapshot(as_of).bars.copy()
    elapsed = rules.etf_expense_ratio / 252 + rules.etf_financing_drag_annual * (multiple - 1) / 252
    opens = market.execution_opens(as_of)
    if (
        market.price_basis == RAW
        and len(opens)
        and any(opens.ts.iloc[0] <= split_at <= opens.ts.iloc[-1] for split_at, _ in market.splits())
    ):
        raise ValueError("raw split series is unsupported")
    if bars.empty:
        return replace(market, bars=bars)
    previous = bars.close.shift().fillna(bars.open.iloc[0])
    factor = 1 + multiple * (bars.close / previous - 1) - elapsed
    if (factor <= 0).any():
        raise ValueError("synthetic daily-reset ETF exhausted its NAV")
    prior_nav = factor.cumprod().shift().fillna(1) * bars.open.iloc[0]
    for column in ("open", "high", "low", "close"):
        drag = elapsed if column == "close" else 0
        bars[column] = prior_nav * (1 + multiple * (bars[column] / previous - 1) - drag)
    if (bars[["open", "low"]] <= 0).any().any():
        raise ValueError("synthetic daily-reset ETF exhausted its intraday NAV")
    bars["volume"] *= market.bars.close.iloc[: len(bars)].to_numpy() / bars.close
    bars["high"] = bars[["high", "open", "close"]].max(axis=1)
    bars["low"] = bars[["low", "open", "close"]].min(axis=1)
    bars[["dividend", "split_ratio"]] = np.nan
    if len(opens) > len(bars):
        first_unfinished = opens.iloc[len(bars)]
        terminal = bars.close.iloc[-1]
        original_close = market.bars.close.iloc[len(bars) - 1]
        raw = terminal * (1 + multiple * (first_unfinished.open / original_close - 1))
        stub = pd.DataFrame({"ts": [first_unfinished.ts], "open": [raw]}).reindex(columns=bars.columns)
        bars = pd.concat([bars, stub], ignore_index=True)
    return replace(market, bars=bars, daily_actions=None, split_vintage=(), price_basis=SPLIT_ADJUSTED)


class _UnderlyingSignals:
    def __init__(self, strategy, markets, multiplier):
        self.strategy = strategy
        self.bars = {market.symbol: market.bars.set_index("ts", drop=False) for market in markets}
        self.multiplier = multiplier
        self.name = strategy.name
        self.entry_indicators = strategy.entry_indicators
        self.warmup_bars = strategy.warmup_bars

    def compute(self, bars):
        underlying = self.bars[bars.attrs["backtest_symbol"]].loc[bars.ts].reset_index(drop=True)
        features = self.strategy.compute(underlying)
        scale = self.multiplier * bars.close / underlying.close
        return features.assign(
            close=bars.close, stop_dist=features.stop_dist * scale, tp_dist=features.tp_dist * scale
        )


def run_leveraged(
    markets, strategy, *, config=None, instrument_type="spot", multiplier=1, rules=None, **options
):
    config = config or LeverageConfig()
    rules = rules or INSTRUMENT_RULES[instrument_type]
    if config.live_leverage_allowed or rules.instrument_type != instrument_type:
        raise ValueError("invalid research simulation settings")
    if isinstance(multiplier, bool) or not isinstance(multiplier, int):
        raise ValueError("multiplier must be an integer")
    if multiplier == 1:
        return run_backtest(markets, strategy, **options)
    rules = InstrumentRules.model_validate(rules.model_dump())
    terms = SimulationTerms(rules, config, multiplier)
    if any(not supports_instrument(market, instrument_type) for market in markets):
        raise ValueError("instrument simulation is unavailable for the selected asset or timeframe")
    if instrument_type == "leveraged_etf":
        strategy = _UnderlyingSignals(strategy, markets, multiplier)
        markets = [daily_reset_etf(market, multiplier, rules, options.get("as_of")) for market in markets]
        options["label"] = SYNTHETIC
    return run_backtest(markets, strategy, _simulation=terms, **options)


def expected_shortfall(values, fraction=0.05):
    if not 0 < fraction <= 1:
        raise ValueError("tail mass must be in (0, 1]")
    values = np.sort(np.asarray(values, dtype=float))
    if not len(values):
        return None
    mass = len(values) * fraction
    complete = int(mass)
    partial = (mass - complete) * values[complete] if complete < len(values) else 0
    return float((values[:complete].sum() + partial) / mass)


def leverage_metrics(result, *, min_trades=30, min_periods=20, period_block=5):
    metrics = summarize(result, min_trades=min_trades, min_periods=min_periods, period_block=period_block)
    _, returns, _ = equity_returns(result)
    terminal = result.risk_marks[-1] if result.risk_marks else None
    commitment = metrics["average_capital_committed"]
    return metrics | {
        "filled_entries": len(result.fills) - len(result.trades),
        "rejections": dict(result.rejections),
        "net_expectancy_usd": float(np.mean([trade.net_pnl for trade in result.trades]))
        if result.trades
        else None,
        "period_cvar_05": expected_shortfall(returns) if metrics["return_clock"]["coverage"] == 1 else None,
        "capital_efficiency": metrics["net_profit_usd"] / commitment if commitment else None,
        "funding_drag_usd": getattr(terminal, "funding", 0),
        "borrow_drag_usd": getattr(terminal, "borrow", 0),
        "liquidation_fee_usd": getattr(terminal, "liquidation_fees", 0),
        "shortfall_beyond_collateral": getattr(result, "shortfall_beyond_collateral", 0),
        "liquidation_count": getattr(result, "liquidation_count", 0),
        "gap_stress_usd": getattr(result, "gap_stress", {}),
    }


def _path_inputs(markets, start, end):
    frames = []
    for market in markets:
        snapshot = market.snapshot(end)
        bars = snapshot.bars
        bars = bars if start is None else bars.loc[bars.ts >= start]
        frames.append(bars.reset_index(drop=True))
    return frames


def ruin_bootstrap(markets, strategy, *, config, seed=0, _portfolio_statistics=False, **options):
    """Re-simulate exchangeable synchronized OHLC ratio blocks, including prior-close gaps."""
    market_frames = _path_inputs(markets, options.pop("trade_start", None), options.pop("as_of", None))
    options.pop("entry_cutoffs", None)
    n = len(market_frames[0])
    warmup = strategy.warmup_bars
    length = warmup + config.ruin_horizon_bars
    block = config.bootstrap_block_bars
    report = {
        "resampled_ruin_fraction": None,
        "terminal_pnl_cvar_05_usd": None,
        "ruin_floor_fraction": config.ruin_floor,
        "definition": "equity at or below the floor, or any shortfall beyond collateral",
        "horizon_bars": config.ruin_horizon_bars,
        "source_bars": n,
        "samples": 0,
        "requested_samples": config.bootstrap_samples,
        "block_bars": block,
        "seed": seed,
        "assumption": "exchangeable synchronized OHLC-ratio blocks; conditional historical resampling",
        "corporate_actions": "split-adjusted where available; dividend cash flows omitted",
    }
    if n < max(length, 2 * block + 1) or any(not market_frames[0].ts.equals(f.ts) for f in market_frames):
        return report | {"status": "insufficient aligned sample"}
    columns = ["open", "high", "low", "close"]
    arrays = [
        f[columns].to_numpy(dtype=float)[1:] / f.close.to_numpy(dtype=float)[:-1, None] for f in market_frames
    ]
    windows = np.random.default_rng(seed).integers(
        0, n - block, size=(config.bootstrap_samples, (length + block - 1) // block)
    )
    indices = (windows[:, :, None] + np.arange(block)).reshape(config.bootstrap_samples, -1)[:, :length]
    ruin, terminal, drawdowns, liquidations, filled = [], [], [], [], []
    for draw in indices:
        paths = []
        for market, frame, ratios in zip(markets, market_frames, arrays, strict=True):
            sampled = ratios[draw]
            previous = np.r_[1, sampled[:-1, -1].cumprod()] * frame.open.iloc[0]
            sample = frame.iloc[draw + 1].reset_index(drop=True).copy()
            sample[columns] = sampled * previous[:, None]
            sample["volume"] = sample["volume"] * frame.close.to_numpy()[draw] / previous
            sample["ts"] = frame.ts.iloc[:length]
            sample[["dividend", "split_ratio"]] = np.nan
            paths.append(replace(market, bars=sample, daily_actions=None, split_vintage=()))
        try:
            result = run_leveraged(
                paths,
                strategy,
                config=config,
                trade_start=paths[0].bars.ts.iloc[warmup],
                **(options | {"label": SYNTHETIC}),
            )
        except ValueError as error:
            if "synthetic daily-reset ETF exhausted" not in str(error):
                raise
            ruin.append(True)
            drawdowns.append(1.0)
            liquidations.append(False)
            filled.append(False)
            terminal.append(-options["capital"].starting_capital_usd if "capital" in options else -100)
            continue
        risk = result.risk_marks
        if _portfolio_statistics:
            equity = np.array([result.starting_capital, *(mark.equity for mark in risk)])
            drawdowns.append(float((1 - equity / np.maximum.accumulate(equity)).max()))
            liquidations.append(bool(getattr(result, "liquidation_count", 0)))
            filled.append(any(fill.reason in {"entry", "participation_reduced"} for fill in result.fills))
        got_ruin = getattr(result, "ruin", False) or any(
            mark.equity <= result.starting_capital * config.ruin_floor for mark in risk
        )
        ruin.append(got_ruin)
        terminal.append((risk[-1].equity if risk else result.starting_capital) - result.starting_capital)
    return (
        report
        | {
            "resampled_ruin_fraction": float(np.mean(ruin)),
            "terminal_pnl_cvar_05_usd": expected_shortfall(terminal),
            "samples": len(ruin),
            "status": "conditional resampling",
        }
        | (
            {
                "max_drawdown_p95": float(np.quantile(drawdowns, 0.95)),
                "resampled_liquidation_fraction": float(np.mean(liquidations)),
                "fill_path_fraction": float(np.mean(filled)),
            }
            if _portfolio_statistics
            else {}
        )
    )
