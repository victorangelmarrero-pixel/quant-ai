"""Isolated short-selling study with fictitious money. Rules: docs/shorts_preregistration.md.

Reads the frozen Coinbase snapshot and writes only to data/reports/shorts-study. No orders, no network.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
import types
from contextlib import contextmanager, suppress
from pathlib import Path

import numpy as np
import pandas as pd

from quant_ai.backtest import HISTORICAL, carry
from quant_ai.backtest import engine as shared_engine
from quant_ai.backtest.costs import AssetCosts, CostModel
from quant_ai.backtest.engine import RAW, MarketSeries
from quant_ai.backtest.leverage_math import SimulationTerms
from quant_ai.config import INSTRUMENT_RULES, CapitalConfig, LeverageConfig
from quant_ai.data.models import BAR_COLUMNS, Timeframe
from quant_ai.modes import TradingMode
from quant_ai.phase7 import engine
from quant_ai.phase7.profiles import CRYPTO_1500 as PROFILE
from quant_ai.risk import RiskEngine

ROOT = Path(__file__).resolve().parents[1]
PREREG = ROOT / "docs/shorts_preregistration.md"
SNAPSHOT = ROOT / "data/snapshots/coinbase-phase6d"
OUT = ROOT / "data/reports/shorts-study"
HOUR = pd.Timedelta(hours=1)
WARMUP = 60 * HOUR
CAPITAL = 10_000
LEVERAGE = 2  # The engine's minimum for perpetuals. The position stays at $1,500; collateral is $750.
PERP = INSTRUMENT_RULES["perp"]
# The perpetual's own 10 bps fee comes from its rules, so the spot fee must not be added on top.
PERP_COSTS = CostModel(crypto=PROFILE.costs.crypto.model_copy(update={"fee_bps": 0}))
PERIODS = {
    "design": (pd.Timestamp("2015-07-01", tz="UTC"), pd.Timestamp("2024-07-01", tz="UTC")),
    "test": (pd.Timestamp("2024-07-01", tz="UTC"), pd.Timestamp("2026-11-29", tz="UTC")),
}
REHEARSAL = pd.Timestamp("2022-01-01", tz="UTC"), pd.Timestamp("2022-01-29", tz="UTC")
# base: (family, seven days without target or signal exit)
BASES = {
    "B1": ("trend_following", False), "B2": ("mean_reversion", False), "B3": ("momentum", False),
    "B4": ("trend_following", True), "B5": ("momentum", True),
}
# form: (perpetual, long, short)
FORMS = {
    "A": (False, True, False), "B": (True, True, False), "C": (True, True, True), "D": (True, False, True)
}


def _with_funding_through_gaps():
    """Private copy of the shared engine that survives exchange outages (Amendment 1).

    The shared engine stops when a payment is due and the last price is older than one bar. The copy charges
    that payment on the last known price. Every other line is identical, and the shared file is not changed.
    """
    source = Path(shared_engine.__file__).read_text()
    stale = (
        "\n                    or (at - mark_times[symbol]).total_seconds()"
        " > markets[symbol].timeframe.seconds"
    )
    if source.count(stale) != 1:
        raise RuntimeError("the shared engine changed; review the outage rule")
    module = types.ModuleType("shorts_study_engine")
    module.__file__ = shared_engine.__file__
    sys.modules[module.__name__] = module  # Dataclasses look their module up here.
    exec(compile(source.replace(stale, ""), module.__name__, "exec"), module.__dict__)
    return module


replay = _with_funding_through_gaps()


class Sided:
    """The current signals restricted to the allowed sides, optionally held for seven days."""

    def __init__(self, base, long, short, week):
        self._base, self._long, self._short, self._week = base, long, short, week

    def __getattr__(self, name):
        if name.startswith("__") or name == "_base":
            raise AttributeError(name)
        return getattr(self._base, name)

    def compute(self, frame):
        out = self._base.compute(frame)
        up, down = out.long_entry.astype(bool), out.short_entry.astype(bool)
        if self._week:
            # Never reached in seven days: 11 times the price going up, minus 90% going down.
            out = out.assign(
                exit_long=False, exit_short=False, tp_dist=frame.close * np.where(down & ~up, 0.9, 10.0)
            )
        return out.assign(long_entry=up & self._long, short_entry=down & self._short)


@contextmanager
def adverse_funding():
    """In this process only, charge funding to both sides instead of crediting shorts."""
    def charge(notional, rules, side):
        return notional * abs(rules.funding_bps) / 10_000

    saved = replay.funding_charge, carry.funding_charge
    replay.funding_charge = carry.funding_charge = charge
    try:
        yield
    finally:
        replay.funding_charge, carry.funding_charge = saved


def clean(bars):
    """Drop bars whose open is impossible against both neighbours."""
    around = pd.concat([bars.close.shift(1), bars.open.shift(-1)], axis=1)
    low, high = around.min(axis=1, skipna=False), around.max(axis=1, skipna=False)
    bad = (bars.open < low / 2) | (bars.open > high * 2)
    return bars[~bad].reset_index(drop=True)


def load(start, end):
    """Bars completed inside [start - warm-up, end]. Nothing later is read."""
    if end > PERIODS["test"][1]:
        raise ValueError("the reserved period is not available")
    manifest = json.loads((SNAPSHOT / "snapshot_manifest.json").read_text())
    hashes = {row["path"]: row["sha256"] for row in manifest["files"]}
    markets = []
    for symbol, asset in PROFILE.universe:
        path = f"ohlcv/id-{b'coinbase'.hex()}/id-{symbol.encode().hex()}/1h.parquet"
        if hashlib.sha256((SNAPSHOT / path).read_bytes()).hexdigest() != hashes[path]:
            raise ValueError(f"{symbol} differs from the frozen snapshot")
        bars = pd.read_parquet(
            SNAPSHOT / path, columns=BAR_COLUMNS, filters=[("ts", ">=", start - WARMUP), ("ts", "<", end)]
        )
        bars = clean(bars.sort_values("ts").reset_index(drop=True))
        if len(bars):
            markets.append(MarketSeries(symbol, asset, Timeframe.H1, bars, price_basis=RAW))
    return markets


def simulate(markets, base, form, start, end):
    family, week = BASES[base]
    perpetual, long, short = FORMS[form]
    original = next(v.strategy for v in engine.variants() if v.name == f"{family}-1-fixed")
    strategy = Sided(original, long, short, week)
    leverage, options, multiplier = None, {}, 1
    if perpetual:
        multiplier = LEVERAGE
        leverage = LeverageConfig(
            leverage_simulation_enabled=True, max_simulated_leverage=multiplier, simulate_shorts=short
        )
        options["_simulation"] = SimulationTerms(PERP, leverage, multiplier)
    costs = PERP_COSTS if perpetual else PROFILE.costs
    risk = RiskEngine(
        None, config=engine.RISK_CONFIG, costs=costs, leverage=leverage, mode=TradingMode.PAPER,
        net_gain_over_loss=PROFILE.net_gain_over_loss, spread_reference_bps=PROFILE.spread_reference_bps,
    )
    # Spot runs on the shared engine itself, exactly like the live test.
    with adverse_funding():
        return (replay if perpetual else shared_engine).run_backtest(
            markets, strategy, as_of=end, trade_start=start, costs=costs, label=HISTORICAL,
            capital=CapitalConfig(starting_capital_usd=CAPITAL, max_position_pct_of_equity=15 / multiplier),
            risk_engine=risk, position_usd=CAPITAL * engine.POSITION_FRACTION / multiplier,
            max_holding_bars=168 if week else engine.HOLD,
            risk_candidate_assumptions={
                (strategy.name, m.symbol, m.timeframe): engine.ASSUMED_EDGE_BPS for m in markets
            },
            **options,
        )


def trade_table(result):
    """Pair every closed trade with its fills and its stop."""
    stops = {(a.symbol, a.at): a.stop for a in result.audit if a.action == "order" and a.reason == "entry"}
    opened, rows, trades = {}, [], {(t.symbol, t.entry_at, t.exit_at): t for t in result.trades}
    for fill in result.fills:
        entry = opened.pop(fill.symbol, None)
        if entry is None:
            opened[fill.symbol] = fill
            continue
        trade = trades.pop((fill.symbol, entry.at, fill.at))
        side = 1 if entry.side == "buy" else -1
        rows.append({
            "symbol": fill.symbol, "side": side, "entry_at": entry.at, "exit_at": fill.at,
            "reason": trade.exit_reason, "bars": trade.holding_bars, "coins": entry.shares,
            "entry_price": entry.raw_price, "exit_price": fill.raw_price,
            "stop": stops[fill.symbol, entry.at],
            "gross": trade.gross_pnl, "costs": trade.costs,
            "funding": getattr(trade, "funding", 0.0), "net": trade.net_pnl,
        })
    if trades:
        raise AssertionError("closed trades without matching fills")
    columns = ["symbol", "side", "entry_at", "exit_at", "reason", "bars", "coins", "entry_price",
               "exit_price", "stop", "gross", "costs", "funding", "net"]
    return pd.DataFrame(rows, columns=columns)


def verify(trades, week):
    """Raise unless the ledger follows the documented system."""
    for symbol, rows in trades.groupby("symbol"):
        rows = rows.sort_values(["entry_at", "exit_at"])
        if (rows.entry_at.iloc[1:].to_numpy() < rows.exit_at.iloc[:-1].to_numpy()).any():
            raise AssertionError(f"overlapping positions in {symbol}")
    events = sorted([(at, 1) for at in trades.entry_at] + [(at, -1) for at in trades.exit_at])
    if len(events) and max(np.cumsum([change for _, change in events])) > 4:
        raise AssertionError("more than four open positions")
    if (trades.side * (trades.entry_price - trades.stop) <= 0).any():
        raise AssertionError("a stop is on the wrong side of the entry")
    if (trades.bars > (168 if week else engine.HOLD)).any():
        raise AssertionError("position held too long")
    gross = trades.side * trades.coins * (trades.exit_price - trades.entry_price)
    if len(trades) and (
        (gross - trades.gross).abs().max() > 1e-6
        or (trades.gross - trades.costs - trades.funding - trades.net).abs().max() > 1e-6
    ):
        raise AssertionError("ledger arithmetic does not reconcile")


def reprice(trades, perpetual):
    """Same trades, other costs. Informative only."""
    entry, exit_ = trades.coins * trades.entry_price, trades.coins * trades.exit_price
    if not perpetual:
        return {"primary": float(trades.net.sum())}
    published = AssetCosts(half_spread_bps=5, slippage_bps=5, fee_bps=1)
    cost = (entry + exit_) * published.crossing + (entry + exit_) * published.fee_bps / 10_000
    cheap = trades.gross - cost - trades.funding
    squeezed = (trades.side < 0) & trades.reason.isin(["stop", "stop_gap"])
    return {
        "primary": float(trades.net.sum()),
        "published_fee": float(cheap.sum()),
        "published_fee_and_cent_per_coin": float((cheap - 0.02 * trades.coins).sum()),
        "squeeze_50bps": float((trades.net - 0.005 * exit_ * squeezed).sum()),
        "funding_x5": float((trades.net - 4 * trades.funding).sum()),
    }


def periods_for(period):
    start, end = PERIODS[period]
    edges = [start, *(pd.Timestamp(f"{y}-01-01", tz="UTC") for y in range(start.year + 1, end.year + 1)), end]
    return [(str(a.year), a, b) for a, b in zip(edges, edges[1:], strict=False) if a < b]


def unit(base, form, start, end):
    markets = load(start, end)
    first = min(m.bars.ts.iloc[0] for m in markets)
    start = max(start, first + WARMUP)
    result = simulate(markets, base, form, start, end)
    trades = trade_table(result)
    verify(trades, BASES[base][1])
    path = np.array([CAPITAL, *(mark.equity for mark in result.risk_marks)])
    ledger = pd.Series([m.equity for m in result.ledger], index=[m.at for m in result.ledger], dtype=float)
    # A bar closing at midnight belongs to the day that just ended.
    daily = ledger.groupby((ledger.index - pd.Timedelta(1)).floor("D")).last()
    returns = daily.pct_change(fill_method=None)
    returns.iloc[0] = daily.iloc[0] / CAPITAL - 1
    return {
        "net": float(ledger.iloc[-1] - CAPITAL), "halted": result.halted,
        "drawdown": float((np.maximum.accumulate(path) - path).max()),
        "liquidations": getattr(result, "liquidation_count", 0),
        "open_at_end": len(result.fills) - 2 * len(result.trades), "rejections": dict(result.rejections),
        "daily": {day.date().isoformat(): float(r) for day, r in returns.items()},
        "months": {str(m): float(v) for m, v in daily.diff().fillna(daily.iloc[0] - CAPITAL).groupby(
            daily.index.tz_localize(None).to_period("M")).sum().items()},
    }, trades


def combine(base, form, units):
    """One row over all yearly accounts. Drawdown is the worst account."""
    trades = pd.concat([t for _, t in units.values()], ignore_index=True)
    info = {year: row for year, (row, _) in units.items()}
    net, gross = trades.net, float(trades.gross.sum())
    wins, losses = net[net > 0], net[net < 0]
    months = [v for row in info.values() for v in row["months"].values()]
    total = sum(row["net"] for row in info.values())
    drop = max(row["drawdown"] for row in info.values())
    friction = float((trades.costs + trades.funding).sum())
    return {
        "base": base, "form": form, "trades": len(trades), "shorts": int((trades.side < 0).sum()),
        "net": total,
        "gross": gross, "costs": float(trades.costs.sum()), "funding": float(trades.funding.sum()),
        "cost_to_gross": friction / gross if gross > 0 else None,
        "profit_factor": float(wins.sum() / -losses.sum()) if len(losses) else None,
        "win_pct": 100 * len(wins) / len(net) if len(net) else None,
        "avg_win": float(wins.mean()) if len(wins) else 0.0,
        "avg_loss": float(losses.mean()) if len(losses) else 0.0,
        "worst_trade": float(net.min()) if len(net) else None, "worst_drawdown": drop,
        "net_to_drawdown": total / drop if drop else None, "years": {y: r["net"] for y, r in info.items()},
        "positive_years": sum(r["net"] > 0 for r in info.values()), "months": len(months),
        "positive_months_pct": 100 * float(np.mean([m > 0 for m in months])),
        "liquidations": sum(r["liquidations"] for r in info.values()),
        "halted_years": [y for y, r in info.items() if r["halted"]],
        "net_longs": float(net[trades.side > 0].sum()), "net_shorts": float(net[trades.side < 0].sum()),
        "other_costs": reprice(trades, FORMS[form][0]),
    }


def daily_series(units):
    return pd.Series({day: r for row, _ in units.values() for day, r in row["daily"].items()}, dtype=float)


def failures(rows, correlation):
    """Preregistered conditions version C does not meet."""
    a, b, c, d = (rows[form] for form in "ABCD")
    checks = {
        "net": c["net"] > max(0, a["net"], b["net"]),
        "shorts_alone": d["net"] > 0 and (d["profit_factor"] or 0) > 1,
        "sample": c["shorts"] >= 30,
        "consistency": (c["profit_factor"] or 0) > 1 and 2 * c["positive_years"] > len(c["years"]),
        "loss_smaller_than_win": -c["avg_loss"] < c["avg_win"],
        "drawdown": c["worst_drawdown"] <= a["worst_drawdown"] or (c["net_to_drawdown"] or 0) > 1,
        "cost": c["cost_to_gross"] is not None and c["cost_to_gross"] <= 0.5,
        "liquidations": c["liquidations"] == 0,
        "correlation": correlation is not None and correlation < 0.5,
    }
    return [name for name, passed in checks.items() if not passed]


def wait_for_quiet_minutes(now=None):
    """Leave the live tests alone around each hour change."""
    while 50 <= (minute := (now or pd.Timestamp.now)().minute) or minute < 15:
        time.sleep(30)


def study(period, bases):
    folder = OUT / period
    folder.mkdir(parents=True, exist_ok=True)
    seal = {"prereg": hashlib.sha256(PREREG.read_bytes()).hexdigest(),
            "script": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}
    summary = {}
    for base in bases:
        rows, days = {}, {}
        for form in FORMS:
            units = {}
            for year, start, end in periods_for(period):
                stem = folder / f"{base}-{form}-{year}"
                if stem.with_suffix(".json").exists():
                    saved = json.loads(stem.with_suffix(".json").read_text())
                    if saved.pop("seal") != seal:
                        raise ValueError(f"{stem.name} came from other rules or code; move it away first")
                    units[year] = saved, pd.read_parquet(stem.with_suffix(".parquet"))
                    continue
                wait_for_quiet_minutes()
                units[year] = unit(base, form, start, end)
                units[year][1].to_parquet(stem.with_suffix(".parquet"))
                stem.with_suffix(".json").write_text(json.dumps(units[year][0] | {"seal": seal}))
                print(f"{base}-{form}-{year} done", flush=True)
            rows[form], days[form] = combine(base, form, units), daily_series(units)
        value = days["D"].corr(days["A"])
        correlation = float(value) if np.isfinite(value) else None
        summary[base] = {"rows": rows, "correlation": correlation, "fails": failures(rows, correlation)}
    (folder / "summary.json").write_text(json.dumps({"seal": seal, "bases": summary}, indent=2) + "\n")
    return summary


def same_as_live(markets, result, start, end):
    """Form A of B1 must reproduce the live paper code trade by trade."""
    variant = next(v for v in engine.variants() if v.name == "trend_following-1-fixed")
    live = {}
    engine._portfolio(markets, variant, CAPITAL, start, end, {}, False, live, PROFILE)
    if next(iter(live.values())).trades != result.trades:
        raise AssertionError("form A differs from the live paper engine")


def rehearse():
    """Blind check on one fixed block: never prints whether it won or lost."""
    start, end = REHEARSAL
    markets = load(start, end)
    example = None
    for form in FORMS:
        began = time.perf_counter()
        result = simulate(markets, "B1", form, start, end)
        took = time.perf_counter() - began
        trades = trade_table(result)
        verify(trades, False)
        if form == "A":
            same_as_live(markets, result, start, end)
        shorts = trades[trades.side < 0]
        print(f"B1-{form}: {len(trades)} closed, {len(shorts)} shorts, {took:.1f}s, checks passed")
        if form == "D" and len(shorts):
            example = shorts.sort_values("entry_at").iloc[0]
    print("First closed short:\n" + (example.to_string() if example is not None else "none"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("rehearse", "design", "test"))
    parser.add_argument("--elected", choices=tuple(BASES))
    args = parser.parse_args()
    with suppress(PermissionError):  # The sandbox forbids changing priority.
        os.nice(15)
    if args.action == "rehearse":
        rehearse()
        return
    bases = tuple(BASES)
    if args.action == "test":
        design = OUT / "design/summary.json"
        if not args.elected or f"Elegida: {args.elected}\n" not in PREREG.read_text():
            parser.error("write the elected version in the preregistration first")
        if not design.exists() or json.loads(design.read_text())["bases"][args.elected]["fails"]:
            parser.error("the elected version did not pass the design period")
        if (OUT / "test/summary.json").exists():
            parser.error("the test period was already used")
        bases = (args.elected,)
    for base, row in study(args.action, bases).items():
        print(base, "PASS" if not row["fails"] else f"FAIL {row['fails']}")
        print(pd.DataFrame(row["rows"]).drop(index=["years", "other_costs", "base", "form"]).to_string())


if __name__ == "__main__":
    main()
