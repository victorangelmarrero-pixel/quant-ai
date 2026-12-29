"""Measure the live crypto-multi bot with and without costs on the frozen snapshot (read-only)."""

import argparse
import hashlib
import json
import pickle
import subprocess
import sys
import tempfile
from dataclasses import asdict, replace
from pathlib import Path

import pandas as pd

import quant_ai.risk.engine as risk_engine
from quant_ai.backtest.costs import AssetCosts, CostModel
from quant_ai.backtest.engine import RAW, MarketSeries
from quant_ai.data.models import BAR_COLUMNS, Timeframe
from quant_ai.phase7 import engine
from quant_ai.phase7.profiles import CRYPTO_MULTI

ROOT = Path(__file__).resolve().parents[1]
PREREG = ROOT / "docs/bot_costs_study_preregistration.md"
PREREG_HASH = "b5261e74ea37f8b60f63a8126e069b742de34c80a19c78c12fcb161a3910224c"
SNAPSHOT = ROOT / "data/snapshots/coinbase-phase6d"
HOLDOUT = pd.Timestamp("2026-11-29 21:00", tz="UTC")
HOUR = pd.Timedelta(hours=1)
WARMUP = 56 * HOUR
REAL = CRYPTO_MULTI.costs.crypto


def _profile(fee, half_spread, slippage):
    cost = AssetCosts(fee_bps=fee, half_spread_bps=half_spread, slippage_bps=slippage)
    return replace(CRYPTO_MULTI, costs=CostModel(crypto=cost))


SCENARIOS = {
    "robinhood": (CRYPTO_MULTI, 10_000),
    "average": (_profile((2 + 80 + 120) / 3, 5, 5), 10_000),
    "binance_us": (_profile(2, 5, 5), 10_000),
    "zero": (_profile(0, 0, 0), 10_000),
    "robinhood_100": (CRYPTO_MULTI, 100),
}
_original_reasons = risk_engine.market_reasons


def _reasons_with_real_spread(order, at, model_cost, **kwargs):
    # A near-zero assumed spread would make the abnormal-spread screen reject nearly every order.
    return _original_reasons(order, at, REAL, **kwargs)


def clean(bars):
    """Drop bars whose open is impossible against both neighbours."""
    around = pd.concat([bars.close.shift(1), bars.open.shift(-1)], axis=1)
    low, high = around.min(axis=1, skipna=False), around.max(axis=1, skipna=False)
    bad = (bars.open < low / 2) | (bars.open > high * 2)
    return bars[~bad].reset_index(drop=True), bars.ts[bad].tolist()


def load():
    if hashlib.sha256(PREREG.read_bytes()).hexdigest() != PREREG_HASH:
        raise ValueError("preregistration changed")
    manifest = json.loads((SNAPSHOT / "snapshot_manifest.json").read_text())
    hashes = {row["path"]: row["sha256"] for row in manifest["files"]}
    frames, dropped = {}, {}
    for symbol in CRYPTO_MULTI.symbols:
        path = f"ohlcv/id-{b'coinbase'.hex()}/id-{symbol.encode().hex()}/1h.parquet"
        if hashlib.sha256((SNAPSHOT / path).read_bytes()).hexdigest() != hashes[path]:
            raise ValueError(f"{symbol} differs from the frozen snapshot")
        bars = pd.read_parquet(SNAPSHOT / path, columns=BAR_COLUMNS)
        frames[symbol], dropped[symbol] = clean(bars[bars.ts + HOUR <= HOLDOUT])
    return frames, dropped


def run_year(year, name, scenario):
    profile, capital = SCENARIOS[scenario]
    risk_engine.market_reasons = _reasons_with_real_spread
    frames, _ = load()
    start = pd.Timestamp(year=year, month=1, day=1, tz="UTC")
    end = min(pd.Timestamp(year=year + 1, month=1, day=1, tz="UTC"), HOLDOUT)
    first = min(frame.ts.iloc[0] for frame in frames.values())
    start = max(start, first.ceil("h") + WARMUP)
    markets = []
    for symbol, asset in profile.universe:
        bars = frames[symbol]
        bars = bars[(bars.ts >= start - WARMUP) & (bars.ts + HOUR <= end)].reset_index(drop=True)
        if len(bars):
            markets.append(MarketSeries(symbol, asset, Timeframe.H1, bars, price_basis=RAW))
    variant = next(v for v in engine.variants() if v.name == name)
    results = {}
    engine._portfolio(markets, variant, capital, start, end, {}, True, results, profile)
    if not results:
        return {"scenario": scenario, "variant": name, "year": year, "pnl": 0.0, "gross": 0.0}, []
    result = next(iter(results.values()))
    equity = pd.Series([capital] + [mark.equity for mark in result.risk_marks])
    last = result.ledger[-1]
    halted = next((mark.at for mark in result.ledger if mark.halted), None)
    summary = {
        "scenario": scenario,
        "variant": name,
        "year": year,
        "pnl": last.equity - capital,
        "gross": last.gross_equity - capital,
        "costs": last.costs,
        "max_drawdown_pct": float((1 - equity / equity.cummax()).max() * 100),
        "halted_at": halted.isoformat() if halted else None,
        "open_at_end": sum(1 if f.side == "buy" else -1 for f in result.fills),
        "rejections": dict(result.rejections),
        "volume_reduced": sum(f.side == "buy" and f.reason == "participation_reduced" for f in result.fills),
    }
    buys = {(f.symbol, f.at): f for f in result.fills if f.side == "buy"}
    sells = {(f.symbol, f.at): f for f in result.fills if f.side == "sell"}
    trades = []
    for trade in result.trades:
        entry, exit_ = buys[trade.symbol, trade.entry_at], sells[trade.symbol, trade.exit_at]
        trades.append(
            {k: v for k, v in asdict(trade).items() if k not in ("asset_class", "timeframe", "strategy")}
            | {
                "scenario": scenario,
                "variant": name,
                "year": year,
                "shares": entry.shares,
                "entry_price": entry.raw_price,
                "exit_price": exit_.raw_price,
                "notional": entry.shares * entry.raw_price,
            }
        )
    return summary, trades


def verify(trades):
    """Raise on overlapping or impossible trades; return the maximum simultaneously open."""
    most = 0
    for _, account in trades.groupby(["scenario", "variant", "year"]):
        for _, rows in account.groupby("symbol"):
            rows = rows.sort_values(["entry_at", "exit_at"])
            if (rows.entry_at.iloc[1:].to_numpy() < rows.exit_at.iloc[:-1].to_numpy()).any():
                raise ValueError("overlapping positions")
        events = [(at, 1) for at in account.entry_at] + [(at, -1) for at in account.exit_at]
        count = 0
        for _, change in sorted(events):  # exits sort before entries at the same time
            count += change
            most = max(most, count)
    if most > 4:
        raise ValueError("more than four open positions")
    if (trades.holding_bars > engine.HOLD).any() or (trades.exit_at < trades.entry_at).any():
        raise ValueError("invalid holding period")
    expected = trades.shares * (trades.exit_price - trades.entry_price)
    if (expected - trades.gross_pnl).abs().max() > 1e-6:
        raise ValueError("gross does not match prices")
    if (trades.gross_pnl - trades.costs - trades.net_pnl).abs().max() > 1e-6:
        raise ValueError("gross minus costs differs from net")
    return most


def stats(pnl):
    wins, losses = pnl[pnl > 0], pnl[pnl < 0]
    return {
        "trades": len(pnl),
        "total": pnl.sum(),
        "win_pct": 100 * len(wins) / len(pnl) if len(pnl) else None,
        "avg_win": wins.mean(),
        "avg_loss": losses.mean(),
        "profit_factor": wins.sum() / -losses.sum() if len(losses) else None,
    }


def run_shards(workers):
    """Plain subprocesses: process pools need semaphores that the sandbox denies."""
    with tempfile.TemporaryDirectory() as folder:
        paths = [Path(folder) / f"{i}.pkl" for i in range(workers)]
        command = [sys.executable, __file__, "--workers", str(workers)]
        running = [
            subprocess.Popen([*command, "--shard", str(i), "--shard-output", str(path)])
            for i, path in enumerate(paths)
        ]
        if any([process.wait() for process in running]):
            raise RuntimeError("a study worker failed")
        return [row for path in paths for row in pickle.loads(path.read_bytes())]


def load_parts(folder, jobs):
    """Merge an interrupted seven-shard run with its remaining jobs saved one by one."""
    shards = {i: pickle.loads(path.read_bytes()) for i in range(7) if (path := folder / f"{i}.pkl").exists()}
    output = []
    for number, (year, name, scenario) in enumerate(jobs):
        if number % 7 in shards:
            row = shards[number % 7][number // 7]
        else:
            row = pickle.loads((folder / f"job-{number}.pkl").read_bytes())
        if (row[0]["year"], row[0]["variant"], row[0]["scenario"]) != (year, name, scenario):
            raise ValueError("saved part does not match its job")
        output.append(row)
    return output


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=ROOT / "data/reports/bot-costs-study")
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--parts", type=Path, help="merge saved shards 0-6 and job-N files")
    parser.add_argument("--shard", type=int, help=argparse.SUPPRESS)
    parser.add_argument("--shard-output", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    names = [v.name for v in engine.variants()]
    jobs = [(y, n, s) for s in SCENARIOS for y in range(2015, 2027) for n in names]
    if args.shard is not None:
        done = [run_year(*job) for job in jobs[args.shard :: args.workers]]
        args.shard_output.write_bytes(pickle.dumps(done))
        return
    args.output.mkdir(parents=True)  # never overwrite a completed study
    _, dropped = load()
    output = load_parts(args.parts, jobs) if args.parts else run_shards(args.workers)
    if len(output) != len(jobs):
        raise ValueError("incomplete study")
    accounts = pd.DataFrame([summary for summary, _ in output])
    trades = pd.DataFrame([trade for _, rows in output for trade in rows])
    most = verify(trades)
    accounts.to_json(args.output / "accounts.json", orient="records", indent=1)
    trades.to_csv(args.output / "trades.csv", index=False)
    rows = []
    views = [("A", s, "net_pnl", "pnl") for s in SCENARIOS]
    views.append(("B", "robinhood", "gross_pnl", "gross"))
    for view, scenario, column, field in views:
        for name in names:
            chosen = trades[(trades.scenario == scenario) & (trades.variant == name)]
            account = accounts[(accounts.scenario == scenario) & (accounts.variant == name)]
            yearly = account.set_index("year")[field]
            active = yearly[yearly.index.isin(chosen.year)]
            rows.append(
                {"view": view, "scenario": scenario, "variant": name}
                | stats(chosen[column])
                | {
                    "account_pnl": yearly.sum(),
                    "years_positive": int((active > 0).sum()),
                    "years_active": len(active),
                    "worst_drawdown_pct": account.max_drawdown_pct.max(),
                    "years_halted": int(account.halted_at.notna().sum()),
                    "gross_bps": 1e4 * chosen.gross_pnl.sum() / max(chosen.notional.sum(), 1),
                    "cost_bps": 1e4 * chosen.costs.sum() / max(chosen.notional.sum(), 1),
                    "volume_reduced": int(account.volume_reduced.sum()),
                }
            )
    table = pd.DataFrame(rows)
    table.to_csv(args.output / "summary.csv", index=False)
    (args.output / "meta.json").write_text(
        json.dumps(
            {
                "prereg": PREREG_HASH,
                "dropped": {k: [t.isoformat() for t in v] for k, v in dropped.items()},
                "max_open": most,
            },
            indent=1,
        )
    )
    print(table.round(2).to_string())


if __name__ == "__main__":
    main()
