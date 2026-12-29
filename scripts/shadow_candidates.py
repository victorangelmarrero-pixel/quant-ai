"""Run the closed list in docs/shadow_log_algorithm_preregistration.md (Amendment 1) through the engine."""

from __future__ import annotations

import argparse
import json
import os
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd
import shadow_log as sl

from quant_ai.backtest.engine import RAW, MarketSeries, run_backtest
from quant_ai.backtest.leverage_math import SimulationTerms
from quant_ai.config import INSTRUMENT_RULES, CapitalConfig, LeverageConfig, TradingMode
from quant_ai.data.models import AssetClass, Timeframe
from quant_ai.phase7 import engine
from quant_ai.risk.engine import RiskEngine

TEST_START = pd.Timestamp("2024-07-01", tz="UTC")
TEST_CUTOFF = pd.Timestamp("2026-11-29", tz="UTC")  # Exclusive: the last test day is 2026-11-28.
SMA_BARS = 200 * 24
HOLD = 168
# Target at 11 times the price: never reached in 7 days. Much higher and the engine's cost gate, which
# prices the exit at the target, rejects every order.
NO_TARGET = 10
# name: (signal, stop multiple, target in stop distances or None, 200-day filter)
CANDIDATES = {
    "T1": ("trend_following", 1, None, False), "T2": ("trend_following", 1.5, None, False),
    "T3": ("trend_following", 1, 3, False), "T4": ("trend_following", 1, None, True),
    "M1": ("momentum", 1, None, False), "M2": ("momentum", 1.5, None, False),
    "M3": ("momentum", 1, 3, False), "M4": ("momentum", 1, None, True),
}
FILLED = "-filled"
CURRENT = {f"current-{family}": family for family in sl.FAMILIES}


class Modified:
    """Same entry signals as the current rule, with other exits."""

    def __init__(self, base, stop, target, above_average):
        self._base, self._stop, self._target, self._above = base, stop, target, above_average

    def __getattr__(self, name):
        if name.startswith("__") or name == "_base":
            raise AttributeError(name)
        return getattr(self._base, name)

    def compute(self, frame):
        out = self._base.compute(frame)
        stop = out.stop_dist * self._stop
        entry = out.long_entry.astype(bool)
        if self._above:
            entry &= frame.close > frame.close.rolling(SMA_BARS).mean()
        return out.assign(
            stop_dist=stop, long_entry=entry, exit_long=False,
            tp_dist=frame.close * NO_TARGET if self._target is None else stop * self._target,
        )


def fill_missing_hours(bars):
    """Repeat the last close, with no volume, so funding always has a mark. No volume means no entry."""
    clock = pd.date_range(bars.ts.iloc[0], bars.ts.iloc[-1], freq="h", name="ts")
    full = bars.set_index("ts").reindex(clock.astype(bars.ts.dtype))
    missing = full.close.isna()
    close = full.close.ffill()
    for column in ("open", "high", "low", "close"):
        full[column] = full[column].where(~missing, close)
    full["volume"] = full.volume.where(~missing, 0.0)
    return full.reset_index()[list(bars.columns)]


def drop_impossible(bars):
    """An open under half or over twice both neighbours (docs/bot_costs_study_preregistration.md)."""
    around = pd.concat([bars.close.shift(), bars.open.shift(-1)], axis=1)
    low, high = around.min(axis=1, skipna=False), around.max(axis=1, skipna=False)
    return bars[~((bars.open < low / 2) | (bars.open > high * 2))].reset_index(drop=True)


def markets_for(start, cutoff, filled=False, clean=False):
    markets = []
    for symbol in sl.PROFILE.symbols:
        bars = sl.load_bars(sl.SNAPSHOT / f"id-{symbol.encode().hex()}/1h.parquet", cutoff)
        if clean:
            bars = drop_impossible(bars)
        # Indicators need history before the first trade; nothing before `start` can trade.
        first = max(0, int(bars.ts.searchsorted(start)) - SMA_BARS - 60)
        bars = bars.iloc[first:].reset_index(drop=True)
        if len(bars) and filled:
            bars = fill_missing_hours(bars)
        if len(bars):
            markets.append(MarketSeries(symbol, AssetClass.CRYPTO, Timeframe.H1, bars, price_basis=RAW))
    return markets


def replay(name, start, cutoff, multiplier=1):
    # Leverage needs a price at every funding hour. "-filled" is 1x on that same data, to compare fairly.
    label, name = name, name.removesuffix(FILLED)
    markets = markets_for(start, cutoff, multiplier > 1 or label != name)
    _, result = run_book(name, markets, start, cutoff, multiplier)
    return summarize(label, multiplier, result, markets, start, cutoff)


def strategy_for(name):
    base = {v.name: v.strategy for v in engine.variants()}
    if name in CURRENT:
        return base[f"{CURRENT[name]}-1-fixed"], engine.HOLD
    family, stop, target, above = CANDIDATES[name]
    return Modified(base[f"{family}-1-fixed"], stop, target, above), HOLD


def run_book(name, markets, start, cutoff, multiplier=1):
    strategy, hold = strategy_for(name)
    return strategy, run_strategy(strategy, hold, markets, start, cutoff, multiplier)


def run_strategy(strategy, hold, markets, start, cutoff, multiplier=1, exit_policy=None,
                 cap_pct=15, position_usd=sl.CAPITAL * engine.POSITION_FRACTION, risk_pct=None):
    leverage, options = None, {}
    if multiplier > 1:
        leverage = LeverageConfig(leverage_simulation_enabled=True, max_simulated_leverage=multiplier)
        # The engine allows leverage on crypto only with its own perpetual-futures terms (ASSUMPTIONS):
        # funding of 1 bp of the full position every 8 hours, 4.5% maintenance, 50 bps if liquidated.
        options["_simulation"] = SimulationTerms(INSTRUMENT_RULES["perp"], leverage, multiplier)
    return run_backtest(
        markets, strategy, as_of=cutoff, trade_start=start, costs=sl.PROFILE.costs,
        capital=CapitalConfig(starting_capital_usd=sl.CAPITAL, max_position_pct_of_equity=cap_pct),
        risk_engine=RiskEngine(
            None, config=engine.RISK_CONFIG, costs=sl.PROFILE.costs, leverage=leverage, mode=TradingMode.PAPER
        ),
        position_usd=position_usd, risk_pct=risk_pct, max_holding_bars=hold, exit_policy=exit_policy,
        risk_candidate_assumptions={
            (strategy.name, m.symbol, m.timeframe): engine.ASSUMED_EDGE_BPS for m in markets
        },
        **options,
    )


def summarize(name, multiplier, result, markets, start, cutoff):
    entries = {(f.symbol, f.at): f for f in result.fills if f.side == "buy"}
    trades = pd.DataFrame([{
        "symbol": t.symbol, "entry_at": t.entry_at, "exit_at": t.exit_at, "reason": t.exit_reason,
        "notional": entries[t.symbol, t.entry_at].shares * entries[t.symbol, t.entry_at].raw_price,
        "gross": t.gross_pnl, "costs": t.costs, "net": t.net_pnl,
    } for t in result.trades])
    equity = np.array([sl.CAPITAL, *(mark.equity for mark in result.risk_marks)])
    row = {"name": name, "multiplier": multiplier, "trades": len(trades), "halted": result.halted,
           "open_at_end": len(entries) - len(trades), "final_equity": float(equity[-1])}
    if trades.empty:
        return row, trades
    ordered = trades.sort_values(["symbol", "entry_at"])
    if (ordered.entry_at < ordered.groupby("symbol").exit_at.shift()).any():
        raise AssertionError(f"Overlapping positions in {name}")
    net, months = trades.net, pd.period_range(start.tz_localize(None), cutoff.tz_localize(None)
                                              - pd.Timedelta(1), freq="M")
    exits = trades.exit_at.dt.tz_localize(None)
    monthly = net.groupby(exits.dt.to_period("M")).sum().reindex(months)
    streak = longest = 0
    for value in monthly.fillna(0):
        streak = streak + 1 if value < 0 else 0
        longest = max(longest, streak)
    years = net.groupby(exits.dt.year).sum()
    wins, losses = net[net > 0], net[net < 0]
    drop = float((np.maximum.accumulate(equity) - equity).max())
    gross = float(trades.gross.sum())
    # Same average money always spread equally over the coins available, before costs.
    closes = pd.concat([m.bars.set_index("ts").close.rename(m.symbol) for m in markets], axis=1)
    basket = closes.pct_change(fill_method=None).loc[start:].mean(axis=1)
    held = (trades.notional * (trades.exit_at - trades.entry_at) / (cutoff - start)).sum()
    row |= {
        "net": float(net.sum()), "gross": gross, "costs": float(trades.costs.sum()),
        "cost_to_gross": float(trades.costs.sum() / gross) if gross > 0 else None,
        "profit_factor": float(wins.sum() / -losses.sum()) if len(losses) else None,
        "win_pct": 100 * len(wins) / len(net),
        "avg_win": float(wins.mean()) if len(wins) else 0.0,
        "avg_loss": float(losses.mean()) if len(losses) else 0.0,
        "max_drawdown_usd": drop, "net_to_drawdown": float(net.sum() / drop) if drop else None,
        "months": len(months), "months_positive": int((monthly > 0).sum()),
        "months_negative": int((monthly < 0).sum()), "months_without_trades": int(monthly.isna().sum()),
        "positive_months_pct": 100 * float((monthly > 0).mean()), "worst_month": float(monthly.min()),
        "longest_losing_streak": longest, "yearly_net": {str(y): float(v) for y, v in years.items()},
        "positive_years": int((years > 0).sum()), "net_without_2017": float(net.sum() - years.get(2017, 0)),
        "net_without_ltc": float(net[trades.symbol != "LTC/USD"].sum()),
        "break_even_round_trip_pct": 100 * gross / float(trades.notional.sum()),
        "liquidations": int(trades.reason.str.contains("liquidation").sum()),
        "average_invested": float(held), "same_money_in_market": float(held * basket.sum()),
    }
    return row, trades


def failures(row, best):
    """Preregistered conditions the version does not meet, against the best current book."""
    if not row["trades"]:
        return ["trades"]
    checks = {
        "net": row["net"] > 0 and row["net"] > best["net"],
        "drawdown": row["max_drawdown_usd"] <= best["max_drawdown_usd"] or (row["net_to_drawdown"] or 0) > 1,
        "trades": row["trades"] >= 30,
        "loss_smaller_than_win": -row["avg_loss"] < row["avg_win"],
        "cost": row["cost_to_gross"] is not None and row["cost_to_gross"] <= 0.5,
    }
    return [name for name, passed in checks.items() if not passed]


def saved_replay(folder, name, start, cutoff, multiplier):
    """Each finished book is kept, so an interrupted run continues where it stopped."""
    part = folder / f"{name}-x{multiplier}"
    if not part.with_suffix(".json").exists():
        row, trades = replay(name, start, cutoff, multiplier)
        trades.to_parquet(part.with_suffix(".parquet"))
        temporary = part.with_suffix(".tmp")
        temporary.write_text(json.dumps(row))
        temporary.rename(part.with_suffix(".json"))
        print("finished", name, multiplier, pd.Timestamp.now(), flush=True)
    return json.loads(part.with_suffix(".json").read_text()), pd.read_parquet(part.with_suffix(".parquet"))


def run(jobs, folder, start, cutoff, workers):
    folder.mkdir(parents=True, exist_ok=True)
    if workers == 1:
        return [saved_replay(folder, name, start, cutoff, multiplier) for name, multiplier in jobs]
    with ProcessPoolExecutor(workers) as pool:
        futures = [
            pool.submit(saved_replay, folder, name, start, cutoff, multiplier) for name, multiplier in jobs
        ]
        return [future.result() for future in futures]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("period", choices=("design", "test"))
    parser.add_argument("--elected", help="The version written in the preregistration before the test period")
    parser.add_argument("--multiplier", type=int, nargs="*", default=[1])
    parser.add_argument("--jobs", type=int, default=1)
    args = parser.parse_args()
    out = sl.ROOT / "data/reports/shadow-log" / args.period
    label = f"{args.elected}-x{'-'.join(map(str, args.multiplier))}" if args.elected else "candidates"
    target = out / f"{label}.json"
    if args.period == "test":
        written = f"Elegida: {args.elected} a {args.multiplier[-1]}x"
        if not args.elected or written not in sl.PREREG.read_text():
            parser.error("write the elected version in the preregistration first")
        if any(out.glob("*.json")):
            parser.error("the test period was already used")
        start, cutoff = TEST_START, TEST_CUTOFF
    else:
        start, cutoff = sl.START, sl.cutoff_for(sl.DESIGN_END)
    names = [args.elected] if args.elected else list(CANDIDATES)
    jobs = [(name, 1) for name in CURRENT] + [(name, m) for name in names for m in args.multiplier]
    if max(args.multiplier) > 1:
        jobs += [(name + FILLED, 1) for name in names]
    out.mkdir(parents=True, exist_ok=True)
    results = run(jobs, out / "parts", start, cutoff, min(args.jobs, os.cpu_count() or 1))
    rows = [row for row, _ in results]
    best = max((r for r in rows if r["name"] in CURRENT), key=lambda r: r.get("net", 0))
    for row in rows:
        if row["name"] not in CURRENT:
            row["fails"] = failures(row, best)
    target.write_text(json.dumps({"best_current": best["name"], "prereg_sha256": sl.digest(sl.PREREG),
                                  "rows": rows}, indent=2) + "\n")
    pd.concat([t.assign(name=r["name"], multiplier=r["multiplier"]) for r, t in results]).to_parquet(
        out / f"{label}-trades.parquet"
    )
    columns = [c for c in rows[-1] if c != "yearly_net"]
    print(pd.DataFrame(rows).reindex(columns=columns).round(2).T.to_string())
    print(pd.DataFrame({f"{r['name']}x{r['multiplier']}": r.get("yearly_net", {}) for r in rows}).round(0))


if __name__ == "__main__":
    main()
