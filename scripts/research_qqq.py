"""Preregistered QQQ and QQQ-call study of the current algorithm (read-only, simulated)."""

import argparse
import hashlib
import json
import math
import pickle
import subprocess
import sys
import tempfile
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd

import quant_ai.risk.engine as risk_engine
from quant_ai.backtest.costs import AssetCosts, CostModel
from quant_ai.backtest.engine import SPLIT_ADJUSTED, MarketSeries
from quant_ai.data.calendar import NY, bar_end_times
from quant_ai.data.models import AssetClass, Timeframe
from quant_ai.phase7 import engine
from quant_ai.phase7.profiles import equity_profile

ROOT = Path(__file__).resolve().parents[1]
PREREG = ROOT / "docs/qqq_options_preregistration.md"
PREREG_HASH = "f1b12106616bd72bdbc7458c380364dcf47d57de65d2753c4e532eb744eda48f"
SNAPSHOT = ROOT / "data/snapshots/yahoo-20261129T223957Z"
RESERVED = pd.Timestamp("2026-11-29", tz="UTC")
CAPITAL, STAKE, WARMUP, SEED = 10_000, 1_500, 56, 20261222
REAL = equity_profile().costs.etf
QQQ_COSTS = {
    "main": AssetCosts(half_spread_bps=0.75, slippage_bps=0.75),
    "system": REAL,
    "zero": AssetCosts(half_spread_bps=0, slippage_bps=0),
}
OPTION_COSTS = {"main": 0.01, "expensive": 0.02, "zero": 0.0}
CONTRACT_FEE = 0.04
STOP, TARGET, DIVIDEND = 200 / 1500, 600 / 1500, 0.006
OPTION_VARIANTS = ("trend_following-1-fixed", "mean_reversion-1-fixed", "momentum-1-fixed")
PARTS = {"A": Timeframe.H1, "B": Timeframe.D1}
_original_reasons = risk_engine.market_reasons


def _reasons_with_system_spread(order, at, model_cost, **kwargs):
    # A near-zero assumed spread would make the abnormal-spread screen reject nearly every order.
    return _original_reasons(order, at, REAL, **kwargs)


def check_prereg():
    if hashlib.sha256(PREREG.read_bytes()).hexdigest() != PREREG_HASH:
        raise ValueError("preregistration changed")


def load(part):
    tf = PARTS[part]
    path = f"ohlcv/id-{b'yahoo'.hex()}/id-{b'QQQ'.hex()}/{tf.value}.parquet"
    manifest = json.loads((SNAPSHOT / "snapshot_manifest.json").read_text())
    hashes = {row["path"]: row["sha256"] for row in manifest["files"]}
    if hashlib.sha256((SNAPSHOT / path).read_bytes()).hexdigest() != hashes[path]:
        raise ValueError("QQQ differs from the frozen snapshot")
    bars = pd.read_parquet(SNAPSHOT / path)
    bars["end"] = bar_end_times(bars, AssetClass.ETF, tf).to_numpy()
    bars["end"] = pd.to_datetime(bars.end, utc=True)
    if bars.end.max() >= RESERVED:
        raise ValueError("reserved period loaded")
    return bars


def run_year(part, bars, year, variant, scenario):
    risk_engine.market_reasons = _reasons_with_system_spread
    in_year = bars.index[bars.ts.dt.year == year]
    first = max(in_year[0], WARMUP)
    if first > in_year[-1]:
        return None, []
    window = bars.iloc[first - WARMUP : in_year[-1] + 1].reset_index(drop=True)
    start, at = window.ts.iloc[WARMUP], window.end.iloc[-1]
    profile = replace(
        equity_profile(),
        universe=(("QQQ", AssetClass.ETF),),
        costs=CostModel(etf=QQQ_COSTS[scenario]),
        session_based=part == "A",
    )
    market = MarketSeries(
        "QQQ", AssetClass.ETF, PARTS[part], window.drop(columns="end"), price_basis=SPLIT_ADJUSTED
    )
    results = {}
    engine._portfolio([market], variant, CAPITAL, start, at, {}, False, results, profile)
    result = next(iter(results.values()))
    equity = pd.Series([CAPITAL] + [mark.equity for mark in result.risk_marks])
    base = {"part": part, "scenario": scenario, "variant": variant.name, "year": year}
    summary = base | {
        "pnl": result.ledger[-1].equity - CAPITAL,
        "drawdown_usd": float((equity.cummax() - equity).max()),
        "rejections": dict(result.rejections),
    }
    buys = {f.at: f for f in result.fills if f.side == "buy"}
    sells = {f.at: f for f in result.fills if f.side == "sell"}
    rows = []
    for t in result.trades:
        buy, sell = buys[t.entry_at], sells[t.exit_at]
        rows.append(
            base
            | {
                "entry_at": t.entry_at,
                "exit_at": t.exit_at,
                "bars": t.holding_bars,
                "reason": t.exit_reason,
                "shares": buy.shares,
                "entry_price": buy.raw_price,
                "exit_price": sell.raw_price,
                "stake": buy.shares * buy.raw_price,
                "gross": t.gross_pnl,
                "costs": t.costs,
                "net": t.net_pnl,
            }
        )
    return summary, rows


def verify(trades, max_bars=engine.HOLD):
    """Raise on overlapping, impossible or misaccounted trades."""
    for _, rows in trades.groupby([c for c in ("part", "scenario", "variant", "exit") if c in trades]):
        rows = rows.sort_values(["entry_at", "exit_at"])
        if (rows.entry_at.iloc[1:].to_numpy() < rows.exit_at.iloc[:-1].to_numpy()).any():
            raise ValueError("overlapping positions")
    if (trades.exit_at < trades.entry_at).any() or (trades.bars > max_bars).any():
        raise ValueError("invalid holding period")
    if (trades.gross - trades.costs - trades.net).abs().max() > 1e-6:
        raise ValueError("gross minus costs differs from net")
    day = trades[trades.part == "A"]
    if (day.entry_at.dt.tz_convert(NY).dt.date != day.exit_at.dt.tz_convert(NY).dt.date).any():
        raise ValueError("day trade held overnight")


# ---------------------------------------------------------------- options


_GRID = np.linspace(-9, 9, 180_001)
_CDF = np.array([0.5 * math.erfc(-x / math.sqrt(2)) for x in _GRID])


def normal_cdf(x):
    return np.interp(x, _GRID, _CDF)


def call_price(spot, strike, years, rate, vol):
    spot, strike, years = (np.asarray(x, float) for x in (spot, strike, years))
    root = vol * np.sqrt(np.maximum(years, 1e-9))
    d1 = (np.log(spot / strike) + (rate - DIVIDEND + vol**2 / 2) * years) / root
    price = spot * np.exp(-DIVIDEND * years) * normal_cdf(d1)
    return price - strike * np.exp(-rate * years) * normal_cdf(d1 - root)


def expiry_for(day):
    """Third Friday closest to 30 calendar days away, at least 14; Thursday when Friday is a holiday."""
    options = []
    for offset in range(4):
        month = (pd.Timestamp(day).replace(day=1) + pd.DateOffset(months=offset)).normalize()
        friday = month + pd.Timedelta(days=(4 - month.dayofweek) % 7 + 14)
        if (friday - pd.Timestamp(day)).days >= 14:
            options.append(friday)
    best = min(options, key=lambda x: abs((x - pd.Timestamp(day)).days - 30))
    from quant_ai.data.calendar import session_bounds

    if best.year >= 2022 and session_bounds(best.date()) is None:
        best -= pd.Timedelta(days=1)
    return best


class Calls:
    """Theoretical calls on a bar series; every array is aligned with the bars."""

    def __init__(self, bars, rates):
        self.bars = bars
        self.local = bars.ts.dt.tz_convert(NY)
        days = self.local.dt.tz_localize(None).dt.normalize()
        prior = rates.shift(1).dropna()
        at = prior.index.searchsorted(days.to_numpy(), side="right") - 1
        self.ok = at >= 0
        self.vol = np.where(self.ok, prior.vxn.to_numpy()[at], np.nan)
        self.rate = np.where(self.ok, prior.irx.to_numpy()[at], np.nan)
        unique = {day: expiry_for(day) for day in days.unique()}
        expiry = pd.DatetimeIndex(days.map(unique))
        self.expiry_day = expiry
        expires = (expiry + pd.Timedelta(hours=16)).tz_localize(NY).tz_convert("UTC")
        self.expires = expires.as_unit("ns").asi8
        self.start = pd.DatetimeIndex(bars.ts).as_unit("ns").asi8
        self.end = pd.DatetimeIndex(bars.end).as_unit("ns").asi8
        self.year = 365 * 86_400e9

    def value(self, spot, strike, entry, bar, when):
        years = (self.expires[entry] - when) / self.year
        return call_price(spot, strike, years, self.rate[bar], self.vol[bar])

    def open_position(self, entry, spot, cost):
        """Strike and whole contracts for a $1,500 stake at the entry bar's opening."""
        strike = np.floor(np.asarray(spot) + 0.5)
        while True:
            mid = self.value(spot, strike, entry, entry, self.start[entry])
            each = 100 * mid * (1 + cost) + CONTRACT_FEE
            if (each <= STAKE).all():
                return strike, mid, np.floor(STAKE / each)
            strike = strike + (each > STAKE)

    def bracket(self, entry, strike, mid, limit):
        """3-to-1 exit: returns (exit price, exit bar, exit time, reason). `limit` = last bar held."""
        n = len(entry)
        price, bar = np.full(n, np.nan), np.zeros(n, int)
        when, reason = np.zeros(n, "int64"), np.full(n, "", object)
        o, h, low = (self.bars[c].to_numpy() for c in ("open", "high", "low"))
        stop, target = mid * (1 - STOP), mid * (1 + TARGET)

        def settle(mask, value, at, time, why):
            mask = mask & np.isnan(price)
            price[mask], bar[mask], when[mask] = value[mask], at[mask], time[mask]
            reason[mask] = why

        for step in range(int((limit - entry).max()) + 1):
            at = np.minimum(entry + step, len(o) - 1)
            live = entry + step <= limit
            if step:
                gap = self.value(o[at], strike, entry, at, self.start[at])
                settle(live & (gap <= stop), gap, at, self.start[at], "stop_gap")
                settle(live & (gap >= target), target, at, self.start[at], "target")
            worst = self.value(low[at], strike, entry, at, self.end[at])
            best = self.value(h[at], strike, entry, at, self.end[at])
            settle(live & (worst <= stop), stop, at, self.end[at], "stop")
            settle(live & (best >= target), target, at, self.end[at], "target")
        return price, bar, when, reason

    def simulate(self, entry, limit, exit_spot=None, exit_when=None, rule="mirror", cost=0.01, daily=False):
        """`limit` is the last bar held; without an explicit exit the call is sold when time runs out."""
        entry, limit = np.asarray(entry, int), np.asarray(limit, int)
        o, c = self.bars.open.to_numpy(), self.bars.close.to_numpy()
        strike, mid, contracts = self.open_position(entry, o[entry], cost)
        last = limit
        if exit_spot is None:
            after = np.minimum(limit + 1, len(o) - 1)
            nxt = daily & (limit + 1 < len(o))
            exit_spot = np.where(nxt, o[after], c[limit])
            exit_when = np.where(nxt, self.start[after], self.end[limit])
            last = np.where(nxt, after, limit)
        out = self.value(exit_spot, strike, entry, last, exit_when)
        when, reason = np.array(exit_when), np.full(len(entry), "time", object)
        if rule == "3to1":
            price, _, hit, why = self.bracket(entry, strike, mid, limit)
            done = ~np.isnan(price)
            out, when, reason = (
                np.where(done, price, out),
                np.where(done, hit, when),
                np.where(done, why, reason),
            )
        size = 100 * contracts
        gross = size * (out - mid)
        costs = size * cost * (out + mid) + 2 * CONTRACT_FEE * contracts * (cost > 0)
        return pd.DataFrame(
            {
                "strike": strike,
                "expiry": self.expiry_day[entry],
                "contracts": contracts,
                "entry_price": mid,
                "exit_price": out,
                "exit_at": pd.to_datetime(when, utc=True),
                "option_reason": reason,
                "stake": size * mid,
                "gross": gross,
                "costs": costs,
                "net": gross - costs,
            }
        )


def option_trades(part, bars, calls, shares, rule, cost_name):
    """Calls bought on the algorithm's own QQQ entries; never two at once."""
    cost, daily = OPTION_COSTS[cost_name], part == "B"
    entry = bars.ts.searchsorted(shares.entry_at)
    good = calls.ok[entry]
    shares, entry = shares[good].reset_index(drop=True), entry[good]
    if rule == "mirror":
        when = pd.DatetimeIndex(shares.exit_at).as_unit("ns").asi8
        held = np.clip(calls.start.searchsorted(when, side="left") - 1, entry, None)
        out = calls.simulate(entry, held, shares.exit_price.to_numpy(), when, cost=cost)
    else:
        if daily:
            limit = np.minimum(entry + engine.HOLD - 1, len(bars) - 1)
        else:
            days = calls.local.dt.date.to_numpy()
            limit = np.array([np.flatnonzero(days == days[i])[-1] for i in entry], dtype=int)
        out = calls.simulate(entry, limit, rule="3to1", cost=cost, daily=daily)
    out = out.assign(
        part=part, scenario=cost_name, variant=shares.variant, exit=rule, entry_at=shares.entry_at
    )
    out["year"], out["entry_bar"] = out.entry_at.dt.year, entry
    out["bars"] = shares.bars if rule == "mirror" else limit - entry + 1
    keep, free = [], pd.Timestamp(0, tz="UTC")
    for row in out.itertuples():
        keep.append(row.entry_at >= free)
        if keep[-1]:
            free = row.exit_at
    return out[np.array(keep, bool)].reset_index(drop=True)


def random_calls(part, bars, calls, trades, rule, rounds=200):
    """Average gross per trade of the same calls bought at random times of the same years."""
    rng, daily = np.random.default_rng(SEED), part == "B"
    index = np.arange(len(bars))
    days = calls.local.dt.date.to_numpy()
    end_of_day = pd.Series(index).groupby(days).transform("max").to_numpy()
    years = calls.local.dt.year.to_numpy()
    entry = []
    for (year, held), rows in trades.groupby(["year", "bars"]):
        last = index + held - 1
        pool = (years == year) & calls.ok & (last < len(bars))
        if not daily and rule == "mirror":
            pool &= last <= end_of_day
        entry.append((rng.choice(index[pool], (rounds, len(rows))), held))
    starts = np.concatenate([e for e, _ in entry], axis=1)
    held = np.concatenate([np.full(e.shape[1], h) for e, h in entry])
    limit = np.minimum(starts + held - 1, len(bars) - 1)
    if rule == "3to1" and not daily:
        limit = end_of_day[starts]
    out = calls.simulate(starts.ravel(), limit.ravel(), rule=rule, daily=daily and rule == "3to1")
    return out.gross.to_numpy().reshape(starts.shape).mean(axis=1)


# ---------------------------------------------------------------- statistics


def drift(part, bars, trades):
    """Average QQQ return over every span with the same number of bars (same day in part A)."""
    o, c = bars.open.to_numpy(), bars.close.to_numpy()
    days = bars.ts.dt.tz_convert(NY).dt.date.to_numpy()
    table = {}
    for held in trades.bars.unique():
        a, b = np.arange(len(o) - held + 1), np.arange(held - 1, len(o))
        same = days[a] == days[b] if part == "A" else np.full(len(a), True)
        table[held] = (c[b] / o[a] - 1)[same].mean()
    return trades.bars.map(table)


def interval(values, dates, rounds=10_000):
    """95% interval of the mean, resampling whole months."""
    months = pd.Series(np.asarray(values)).groupby(np.asarray(dates.dt.strftime("%Y-%m")))
    total, count = months.sum().to_numpy(), months.size().to_numpy()
    pick = np.random.default_rng(SEED).integers(0, len(total), (rounds, len(total)))
    return np.percentile(total[pick].sum(1) / count[pick].sum(1), [2.5, 97.5])


def stats(rows):
    if rows.empty:
        return {"trades": 0}
    net, yearly = rows.net, rows.groupby("year").net.sum()
    wins, losses = net[net > 0], net[net < 0]
    curve = pd.concat([pd.Series([0.0]), rows.sort_values("exit_at").net.cumsum()])
    return {
        "trades": len(rows),
        "gross": rows.gross.sum(),
        "costs": rows.costs.sum(),
        "net": net.sum(),
        "profit_factor": wins.sum() / -losses.sum() if len(losses) else np.inf,
        "win_pct": 100 * len(wins) / len(rows),
        "avg_win": wins.mean() if len(wins) else 0.0,
        "avg_loss": -losses.mean() if len(losses) else 0.0,
        "max_drawdown": float((curve.cummax() - curve).max()),
        "years_positive": int((yearly > 0).sum()),
        "years_active": len(yearly),
    }


def passes(row):
    if not row["trades"]:
        return False
    return bool(
        row["net"] > 0
        and row["profit_factor"] > 1
        and row["trades"] >= 30
        and row["years_positive"] > row["years_active"] / 2
        and row["avg_loss"] < row["avg_win"]
        and 0 <= row["costs"] <= row["gross"] / 2
        and row["beats_holding"]
    )


def fetch_rates(path):
    import yfinance as yf

    data = {
        name: yf.download(ticker, start="2000-01-01", end="2026-11-28", progress=False, auto_adjust=False)[
            "Close"
        ].iloc[:, 0]
        for name, ticker in (("vxn", "^VXN"), ("irx", "^IRX"))
    }
    frame = pd.DataFrame(data) / 100
    frame["irx"] = frame.irx.ffill()
    frame.dropna().to_csv(path)


def run_accounts(workers):
    """Every yearly account, split over plain subprocesses (pools need semaphores the sandbox denies)."""
    with tempfile.TemporaryDirectory() as folder:
        paths = [Path(folder) / f"{i}.pkl" for i in range(workers)]
        command = [sys.executable, "-W", "ignore", __file__, "--workers", str(workers)]
        running = [
            subprocess.Popen([*command, "--shard", str(i), "--shard-output", str(path)])
            for i, path in enumerate(paths)
        ]
        if any([process.wait() for process in running]):
            raise RuntimeError("a study worker failed")
        done = [item for path in paths for item in pickle.loads(path.read_bytes())]
    done.sort(key=lambda item: item[0])
    return [summary for _, summary, _ in done if summary], [row for *_, rows in done for row in rows]


def run_shard(shard, workers):
    done, loaded = [], {part: load(part) for part in PARTS}
    tradable = [v for v in engine.variants() if v.strategy]
    jobs = [
        (part, scenario, number, year)
        for part, bars in loaded.items()
        for scenario in QQQ_COSTS
        for number in range(len(tradable))
        for year in sorted(bars.ts.dt.year.unique().tolist())
    ]
    for index in range(shard, len(jobs), workers):
        part, scenario, number, year = jobs[index]
        done.append((index, *run_year(part, loaded[part], year, tradable[number], scenario)))
    return done


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--shard", type=int, help=argparse.SUPPRESS)
    parser.add_argument("--shard-output", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--output", type=Path, default=ROOT / "data/reports/qqq-study")
    args = parser.parse_args()
    check_prereg()
    if args.shard is not None:
        args.shard_output.write_bytes(pickle.dumps(run_shard(args.shard, args.workers)))
        return
    args.output.mkdir(parents=True)  # never overwrite a completed study
    fetch_rates(args.output / "rates.csv")
    rates = pd.read_csv(args.output / "rates.csv", index_col=0, parse_dates=True)
    calls_out, table = [], []
    accounts, shares = run_accounts(args.workers)
    shares = pd.DataFrame(shares)
    verify(shares)
    accounts = pd.DataFrame(accounts)
    for part in PARTS:
        bars = load(part)
        calls = Calls(bars, rates)
        for scenario in QQQ_COSTS:
            for name in [v.name for v in engine.variants() if v.strategy]:
                key = (shares.part == part) & (shares.scenario == scenario) & (shares.variant == name)
                rows = shares[key].reset_index(drop=True)
                out = {"part": part, "what": "QQQ", "exit": "", "scenario": scenario, "variant": name}
                out |= stats(rows)
                if len(rows):
                    edge = rows.gross / rows.stake - drift(part, bars, rows)
                    low, high = interval(edge, rows.entry_at)
                    out |= {"edge_bps": 1e4 * edge.mean(), "edge_low": 1e4 * low, "edge_high": 1e4 * high}
                    out["beats_holding"] = low > 0
                table.append(out)
                if scenario != "main" or name not in OPTION_VARIANTS or rows.empty:
                    continue
                for rule in ("mirror", "3to1"):
                    for cost in OPTION_COSTS:
                        opts = option_trades(part, bars, calls, rows, rule, cost)
                        calls_out.append(opts)
                        out = {"part": part, "what": "calls", "exit": rule, "scenario": cost, "variant": name}
                        out |= stats(opts)
                        if len(opts):
                            chance = random_calls(part, bars, calls, opts, rule)
                            out["beats_holding"] = opts.gross.mean() > np.percentile(chance, 95)
                            out["gross_per_trade"] = opts.gross.mean()
                            out["random_per_trade"] = chance.mean()
                        table.append(out)
    options = pd.concat(calls_out, ignore_index=True)
    verify(options)
    table = pd.DataFrame(table)
    table["passes"] = [row.scenario == "main" and passes(row) for _, row in table.iterrows()]
    hold = {}
    for part in PARTS:
        bars = load(part)
        yearly = bars.groupby(bars.ts.dt.year).agg(first=("open", "first"), last=("close", "last"))
        hold[part] = (STAKE * (yearly["last"] / yearly["first"] - 1)).round(2).to_dict()
    accounts.to_json(args.output / "accounts.json", orient="records", indent=1)
    shares.to_csv(args.output / "trades_qqq.csv", index=False)
    options.to_csv(args.output / "trades_options.csv", index=False)
    table.to_csv(args.output / "summary.csv", index=False)
    (args.output / "meta.json").write_text(json.dumps({"prereg": PREREG_HASH, "hold": hold}, indent=1))
    print(table.round(2).to_string())


if __name__ == "__main__":
    main()
