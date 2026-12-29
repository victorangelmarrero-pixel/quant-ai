"""Run docs/trigger_entry_preregistration.md: hourly checks against 5-minute checks. To June 2024."""

from __future__ import annotations

import argparse
import json
from functools import lru_cache
from unittest.mock import patch

import numpy as np
import pandas as pd
import shadow_candidates as sc
import shadow_log as sl

from quant_ai.backtest import engine as replay
from quant_ai.backtest.engine import RAW, MarketSeries
from quant_ai.data.models import AssetClass, Timeframe
from quant_ai.phase7 import engine
from quant_ai.risk.engine import RiskEngine
from quant_ai.risk.market import spread_statistics

PREREG = sl.ROOT / "docs/trigger_entry_preregistration.md"
OUT = sl.ROOT / "data/reports/trigger-study"
STORED = sl.SNAPSHOT
COINS = ("BTC", "ETH", "SOL", "XRP", "DOGE", "ADA", "LINK")
FIRST, CUTOFF = pd.Timestamp("2021-01-15", tz="UTC"), pd.Timestamp("2024-07-01", tz="UTC")
STORED_FROM = pd.Timestamp("2023-12-01", tz="UTC")
STEP = pd.Timedelta(minutes=5)
PER_HOUR = 12
WARMUP = pd.Timedelta(days=14)
# name: (engine variant, hours held at most, T4 changes)
RULES = {"trend": ("trend_following-1-fixed", 7, False), "momentum": ("momentum-1-fixed", 7, False),
         "reversion": ("mean_reversion-1-fixed", 7, False), "T4": ("trend_following-1-fixed", 168, True)}
MODES = ("trigger", *(f"clock{5 * k:02d}" for k in range(PER_HOUR)))
RESAMPLES = 10_000


def rolling_hours(bars, phase):
    """Complete hours that end `phase` five-minute steps after the hour."""
    label = (bars.ts - phase * STEP).dt.floor("h")
    hours = bars.groupby(label.to_numpy()).agg(
        ts=("ts", "last"), open=("open", "first"), high=("high", "max"), low=("low", "min"),
        close=("close", "last"), volume=("volume", "sum"))
    # Known only once its last five minutes are in; an hour without them gives no signal.
    ends = hours.index.tz_localize("UTC") if hours.index.tz is None else hours.index
    hours["whole"] = hours.ts.to_numpy() == (ends + (phase + PER_HOUR - 1) * STEP).to_numpy()
    return hours.reset_index(drop=True)


class Watcher:
    """An hourly rule evaluated on the last full hour, at the chosen minutes, over 5-minute bars."""

    def __init__(self, base, mode, averages=None):
        self._base, self._averages = base, averages
        self._phases = range(PER_HOUR) if mode == "trigger" else [int(mode.removeprefix("clock")) // 5]

    def __getattr__(self, name):
        if name.startswith("__") or name == "_base":
            raise AttributeError(name)
        return getattr(self._base, name)

    @property
    def warmup_bars(self):
        return self._base.warmup_bars * PER_HOUR

    def compute(self, frame):
        pieces = []
        for phase in self._phases:
            hours = rolling_hours(frame, phase)
            out = self._base.compute(hours).assign(ts=hours.ts)
            pieces.append(out.iloc[self._base.warmup_bars:][hours.whole.iloc[self._base.warmup_bars:]])
        out = pd.concat(pieces).set_index("ts").reindex(frame.ts)
        flags = ["long_entry", "short_entry", "exit_long", "exit_short", "avoid"]
        out[flags] = out[flags].eq(True)
        out["short_entry"] = False
        out = out.reset_index(drop=True)
        if self._averages is not None:
            average = self._averages[frame.attrs["backtest_symbol"]]
            # Only averages of hours already closed when this bar ends.
            known = average.reindex((frame.ts + STEP).dt.floor("h")).to_numpy()
            out["long_entry"] &= frame.close.to_numpy() > known
            out["exit_long"] = False
            out["tp_dist"] = frame.close * sc.NO_TARGET
        return out


def five_minute(coin):
    pieces = [pd.read_parquet(path) for path in sorted((OUT / "five-minute").glob(f"{coin}-*.parquet"))]
    stored = pd.read_parquet(STORED / f"id-{f'{coin}/USD'.encode().hex()}/5m.parquet",
                             filters=[("ts", ">=", STORED_FROM), ("ts", "<", CUTOFF)])
    bars = pd.concat([*(p for p in pieces if len(p)), stored], ignore_index=True)
    return bars[bars.ts < CUTOFF].drop_duplicates("ts").sort_values("ts").reset_index(drop=True)


def averages(coin):
    path = STORED / f"id-{f'{coin}/USD'.encode().hex()}/1h.parquet"
    hourly = sc.drop_impossible(sl.load_bars(path, CUTOFF))
    mean = hourly.close.rolling(sc.SMA_BARS).mean()
    return pd.Series(mean.to_numpy(), hourly.ts + sl.HOUR)


def market(coin, bars):
    """The size limit looks at the last hour of volume, as in the hourly runs."""
    volume = bars.set_index("ts").volume.rolling("1h").sum().to_numpy()
    return MarketSeries(f"{coin}/USD", AssetClass.CRYPTO, Timeframe.M5,
                        bars.assign(volume=volume).reset_index(drop=True), price_basis=RAW)


class QuickLimits(RiskEngine):
    """Repeats the rejection while trades or positions are full. Losses are still checked."""

    _full = None

    def fork_experiment(self):
        fork = super().fork_experiment()
        fork.__class__ = type(self)  # The replay works on a fork, which is a plain RiskEngine.
        return fork

    def decide(self, proposal, state, *, execution_block=None, **options):
        blocked = execution_block in ("max_open_positions", "max_trades_per_day", "drawdown_halt")
        if blocked and self._full is not None:
            return self._full
        decision = super().decide(proposal, state, execution_block=execution_block, **options)
        if blocked and "kill_switch_engaged" not in decision.reasons:
            self._full = decision
        return decision


@lru_cache(maxsize=len(COINS))
def _spreads(key):
    return spread_statistics(*_spreads.inputs)


def spreads(bars, contiguous):
    """The same bars give the same spreads for every rule and clock of a quarter."""
    _spreads.inputs = bars, contiguous
    columns = [bars[name].to_numpy().tobytes() for name in ("open", "high", "low", "close", "volume")]
    return _spreads(hash((*columns, bars.ts.iloc[0], bars.ts.iloc[-1], contiguous.to_numpy().tobytes())))


def run(rule, mode, markets, start, end, mean):
    variant, hours, long_trend = RULES[rule]
    base = {v.name: v.strategy for v in engine.variants()}[variant]
    strategy = Watcher(base, mode, mean if long_trend else None)
    with patch.object(sc, "RiskEngine", QuickLimits), patch.object(replay, "spread_statistics", spreads):
        return sc.run_strategy(strategy, hours * PER_HOUR, markets, start, end)


def quarters():
    starts = [FIRST, *pd.date_range("2021-04-01", "2024-07-01", freq="QS", tz="UTC", inclusive="left")]
    return list(zip(starts, [*starts[1:], CUTOFF], strict=True))


def job(args):
    rule, number = args
    start, end = quarters()[number]
    markets, mean = [], {}
    for coin in COINS:
        bars = five_minute(coin)
        bars = bars[(bars.ts >= start - WARMUP) & (bars.ts < end)].reset_index(drop=True)
        if len(bars):
            markets.append(market(coin, bars))
            mean[f"{coin}/USD"] = averages(coin)
    for mode in MODES:
        path = OUT / "parts" / f"{rule}-{number:02d}-{mode}"
        if path.with_suffix(".done").exists():
            continue
        result = run(rule, mode, markets, start, end, mean)
        row, trades = sc.summarize(rule, 1, result, markets, start, end)
        # Open trades at the end count at their last price.
        row["marked"] = row["final_equity"] - sl.CAPITAL
        trades.to_parquet(path.with_suffix(".parquet"))
        path.with_suffix(".done").write_text(json.dumps(row))
    return f"{rule} {start:%Y-%m}"


def report():
    rows = []
    for rule in RULES:
        for number, (start, _) in enumerate(quarters()):
            for mode in MODES:
                row = json.loads((OUT / "parts" / f"{rule}-{number:02d}-{mode}.done").read_text())
                rows.append({"rule": rule, "quarter": f"{start:%Y-%m}", "mode": mode} | row)
    rows = pd.DataFrame(rows).fillna({"net": 0, "gross": 0, "costs": 0, "max_drawdown_usd": 0})
    totals = rows.groupby(["rule", "mode"]).agg(
        marked=("marked", "sum"), gross=("gross", "sum"), costs=("costs", "sum"), trades=("trades", "sum"),
        worst_drop=("max_drawdown_usd", "max"), good_quarters=("marked", lambda v: int((v > 0).sum())),
        halted=("halted", "sum"))
    picks = np.random.default_rng(sl.SEED).integers(0, len(quarters()), (RESAMPLES, len(quarters())))
    verdicts = {}
    for rule in RULES:
        table = rows[rows.rule == rule].pivot(index="quarter", columns="mode", values="marked")
        change = (table.trigger - table.clock00).to_numpy()
        low, high = np.percentile(change[picks].sum(axis=1), [2.5, 97.5])
        clocks = totals.loc[rule].filter(like="clock", axis=0)
        now, new = clocks.loc["clock00"], totals.loc[rule, "trigger"]
        better = low > 0 and new.worst_drop <= now.worst_drop and new.marked > clocks.marked.max()
        worse = high < 0 and new.worst_drop >= now.worst_drop and new.marked < clocks.marked.min()
        verdicts[rule] = {"hour": now.marked, "trigger": new.marked, "change": change.sum(), "low": low,
                          "high": high, "clock_min": clocks.marked.min(), "clock_max": clocks.marked.max(),
                          "better": bool(better), "worse": bool(worse)}
    good = sum(v["better"] for v in verdicts.values())
    passes = good >= 3 and not any(v["worse"] for v in verdicts.values())
    (OUT / "result.json").write_text(json.dumps(
        {"prereg_sha256": sl.digest(PREREG), "passes": passes, "verdicts": verdicts}, indent=2) + "\n")
    totals.to_csv(OUT / "totals.csv")
    print(totals.round(0).to_string(), pd.DataFrame(verdicts).T.to_string(), f"passes {passes}", sep="\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rules", nargs="*", choices=RULES, default=list(RULES))
    parser.add_argument("--quarters", nargs="*", type=int)
    parser.add_argument("--report", action="store_true")
    args = parser.parse_args()
    if args.report:
        return report()
    (OUT / "parts").mkdir(parents=True, exist_ok=True)
    jobs = [(rule, n) for n in (args.quarters or range(len(quarters()))) for rule in args.rules]
    for item in jobs:
        print(job(item), pd.Timestamp.now(), flush=True)


if __name__ == "__main__":
    main()
