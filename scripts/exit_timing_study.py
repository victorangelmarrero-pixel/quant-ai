"""Run docs/exit_timing_preregistration.md: exit statistics, then a closed list of rules. To June 2024."""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass

import numpy as np
import pandas as pd
import position_size_study as ps
import shadow_candidates as sc
import shadow_log as sl

from quant_ai.backtest.adaptive_exits import FixedExit, Levels
from quant_ai.phase7 import engine

PREREG = sl.ROOT / "docs/exit_timing_preregistration.md"
OUT = sl.ROOT / "data/reports/exit-timing-study"
PARTS = {"choose": (sl.START, ps.HALF), "check": (ps.HALF, sl.cutoff_for(sl.DESIGN_END))}
DAYS = (1, 2, 3, 5, 7, 10, 14, 21, 30, 45, 60, 90)
RULE_DAYS = (3, 7, 14, 30)
MONTH_BARS = 30 * 24
NOTIONAL = 1500
FEATURES = {"HV": "volatility", "HL": "liquidity"}
AVERAGE = {"X100": 100 * 24, "X50": 50 * 24, "X0": None}
HOLDS = {"H3": 3, "H14": 14, "H30": 30}
MARKET_EXITS = ("R1", "R2", "R3", "R4", "R5", "R6")
CAP_DAYS = 60
MIN_STATE_HOURS = 200
VERSIONS = ("T4", *HOLDS, *FEATURES, *AVERAGE, *MARKET_EXITS)
RESAMPLES = 1000


def coin_bars(symbol, cutoff):
    return sc.drop_impossible(sl.load_bars(sl.SNAPSHOT / f"id-{symbol.encode().hex()}/1h.parquet", cutoff))


def features(frame):
    moves = np.log(frame.close / frame.close.shift())
    return pd.DataFrame({"volatility": moves.rolling(MONTH_BARS).std(),
                         "liquidity": (frame.close * frame.volume).rolling(MONTH_BARS).mean()})


def tercile(values, cuts):
    """0, 1 or 2; without enough history, the middle one."""
    values = np.asarray(values, float)
    return np.where(np.isnan(values), 1, np.searchsorted(cuts, np.nan_to_num(values), side="right"))


class Entries:
    """Trend signal above an average of `bars` hours, the current stop and an optional hold class."""

    def __init__(self, base, bars, feature=None, cuts=None):
        self._base, self._bars, self._feature, self._cuts = base, bars, feature, cuts

    def __getattr__(self, name):
        if name.startswith("__") or name == "_base":
            raise AttributeError(name)
        return getattr(self._base, name)

    def compute(self, frame):
        out = self._base.compute(frame)
        entry = out.long_entry.astype(bool)
        if self._bars:
            entry &= frame.close > frame.close.rolling(self._bars).mean()
        group = 0
        if self._feature:
            group = tercile(features(frame)[self._feature], self._cuts)
        # The unreachable target carries the hold class to the exit policy.
        return out.assign(long_entry=entry, exit_long=False, tp_dist=frame.close * (sc.NO_TARGET + 2 * group))


@dataclass(frozen=True)
class HoldByGroup(FixedExit):
    bars: tuple[int, ...]

    def update(self, bar, position):
        group = round((position.initial.target / position.raw_entry - 1 - sc.NO_TARGET) / 2)
        if position.bars_held < self.bars[min(max(group, 0), len(self.bars) - 1)]:
            return position.current
        # Both levels at the close: it leaves at the next open.
        return Levels(max(position.current.stop, bar.close * (1 - 1e-9)), bar.close * (1 + 1e-9))


def situation(frame):
    """The three measures R6 compares with the past, known at each close."""
    moves = np.log(frame.close / frame.close.shift())
    return pd.DataFrame({
        "move": frame.close / frame.close.shift(168) - 1,
        "volatility": moves.rolling(24).std() / moves.rolling(MONTH_BARS).std(),
        "volume": frame.volume.rolling(24).mean() / frame.volume.rolling(MONTH_BARS).mean(),
    })


def states(measures, cuts):
    code = sum(3 ** k * tercile(measures[name], cuts[name]) for k, name in enumerate(cuts))
    return pd.Series(code, measures.index).where(measures.notna().all(axis=1), -1)


def learn_patterns():
    """Falling situations from 2015-2019. Each of those years only sees the other ones."""
    start, cutoff = PARTS["choose"]
    pieces = []
    for symbol in sl.PROFILE.symbols:
        bars = coin_bars(symbol, cutoff)
        above = bars.close > bars.close.rolling(sc.SMA_BARS).mean()
        later = bars.close.shift(-24) / bars.close - 1
        pieces.append(situation(bars).assign(later=later, ts=bars.ts)[above & (bars.ts >= start)].dropna())
    hours = pd.concat(pieces, ignore_index=True)
    names = ("move", "volatility", "volume")
    cuts = {name: np.percentile(hours[name], [100 / 3, 200 / 3]).tolist() for name in names}
    hours["state"] = states(hours[list(names)], cuts)
    years = hours.ts.dt.year

    def falling(rows):
        table = rows.groupby("state").later.agg(["mean", "size"])
        return [int(k) for k in table.index[(table["mean"] < 0) & (table["size"] >= MIN_STATE_HOURS)]]

    # A 24-hour outcome crosses the year end by at most one day.
    return {"cuts": cuts, "all": falling(hours),
            "without": {str(year): falling(hours[years != year]) for year in sorted(years.unique())}}


def market_exit(rule, frame, patterns=None):
    close = frame.close
    if rule == "R1":
        return close < close.ewm(span=200, adjust=False).mean()
    if rule == "R2":
        return close < frame.low.rolling(168).min().shift()
    if rule == "R3":
        return close < close.shift(168)
    if rule == "R6":
        state = states(situation(frame), patterns["cuts"])
        out = state.isin(patterns["all"])
        years = frame.ts.dt.year
        for year, falling in patterns["without"].items():
            out = out.where(years != int(year), state.isin(falling))
        return out
    ratio = situation(frame)["volatility" if rule == "R4" else "volume"]
    return (ratio > 2) & (close < close.shift(24))


class MarketExit(Entries):
    """T4 entries; leaves when the market does what the rule says."""

    def __init__(self, base, rule, patterns):
        super().__init__(base, sc.SMA_BARS)
        self._rule, self._patterns = rule, patterns

    def compute(self, frame):
        out = super().compute(frame)
        leave = market_exit(self._rule, frame, self._patterns).astype(bool)
        return out.assign(exit_long=leave, long_entry=out.long_entry & ~leave)


def base_strategy():
    return {v.name: v.strategy for v in engine.variants()}["trend_following-1-fixed"]


def isolated(bars, start, cutoff):
    """Every T4 signal of one coin, with its net result for each longest hold."""
    signal = Entries(base_strategy(), sc.SMA_BARS).compute(bars)
    extra = features(bars)
    opened, low, ts = bars.open.to_numpy(), bars.low.to_numpy(), bars.ts
    stops = (bars.close - signal.stop_dist).to_numpy()
    follows = (ts.shift(-1) - ts == sl.HOUR).to_numpy()
    wanted = signal.long_entry.to_numpy() & follows & (ts >= start - sl.HOUR).to_numpy()
    cost = sl.PROFILE.costs.crypto
    rows = []
    for i in np.flatnonzero(wanted):
        entry, stop = i + 1, stops[i]
        price = opened[entry]
        if ts.iloc[entry] >= cutoff or price <= stop:
            continue
        hits = np.flatnonzero(low[entry:entry + DAYS[-1] * 24] <= stop)
        hit = entry + hits[0] if len(hits) else None
        for days in DAYS:
            leave = entry + days * 24
            if hit is not None and hit < leave:
                leave, out = hit, min(opened[hit], stop)
            elif leave < len(bars):
                out = opened[leave]
            else:
                continue
            gross = out / price - 1
            net = gross - cost.round_trip_fraction(NOTIONAL, exit_ratio=out / price)
            rows.append((days, i, leave, ts.iloc[entry], net, leave - entry,
                         extra.volatility.iloc[i], extra.liquidity.iloc[i]))
    return pd.DataFrame(rows, columns=["days", "signal", "leave", "entry_at", "net", "hours", *extra.columns])


def one_at_a_time(trades):
    kept, free = [], {}
    for row in trades.sort_values("signal").itertuples():
        if row.signal >= free.get(row.days, 0):
            kept.append(row.Index)
            free[row.days] = row.leave
    return trades.loc[kept]


def describe(group):
    month = group.entry_at.dt.tz_localize(None).dt.to_period("M")
    months = group.groupby(month).net.agg(["sum", "size"]).to_numpy()
    picks = np.random.default_rng(sl.SEED).integers(0, len(months), (RESAMPLES, len(months)))
    totals = months[picks].sum(axis=1)
    low, high = np.percentile(100 * totals[:, 0] / totals[:, 1], [2.5, 97.5])
    return pd.Series({"trades": len(group), "net_pct": 100 * group.net.mean(), "low": low, "high": high,
                      "total_usd": NOTIONAL * group.net.sum(),
                      "usd_per_day_in": NOTIONAL * group.net.sum() / (group.hours.sum() / 24),
                      "above_drift_pct": 100 * (group.net - group.drift).mean(),
                      "wins_pct": 100 * (group.net > 0).mean(), "avg_days": group.hours.mean() / 24})


def statistics():
    frames = []
    for symbol in sl.PROFILE.symbols:
        bars = coin_bars(symbol, PARTS["check"][1])
        for part, (start, cutoff) in PARTS.items():
            known = bars[bars.ts < cutoff].reset_index(drop=True)  # Nothing after the part is visible.
            trades = isolated(known, start, cutoff) if len(known) else pd.DataFrame()
            if len(trades):
                inside = known[known.ts >= start]
                hourly = (inside.close.iloc[-1] / inside.close.iloc[0]) ** (1 / len(inside)) - 1
                trades["drift"] = (1 + hourly) ** trades.hours - 1
                frames.append(trades.assign(symbol=symbol, part=part))
    trades = pd.concat([one_at_a_time(t) for t in frames], ignore_index=True)
    first = trades[(trades.part == "choose") & (trades.days == 7)]
    cuts = {name: np.nanpercentile(first[name], [100 / 3, 200 / 3]).tolist() for name in FEATURES.values()}
    for name in FEATURES.values():
        trades[f"{name}_third"] = tercile(trades[name], cuts[name])
    tables = {}
    for key in (None, "symbol", "volatility_third", "liquidity_third"):
        by = ["part", *([key] if key else []), "days"]
        groups = trades.groupby(by)[["entry_at", "net", "hours", "drift"]]
        tables[key or "all"] = groups.apply(describe).reset_index()
    rules = {}
    for version, name in FEATURES.items():
        table = tables[f"{name}_third"]
        table = table[(table.part == "choose") & table.days.isin(RULE_DAYS)]
        best = table.loc[table.groupby(f"{name}_third").total_usd.idxmax()].set_index(f"{name}_third").days
        rules[version] = {"cuts": cuts[name], "days": [int(best.get(group, 7)) for group in range(3)]}
    return trades, tables, rules


def book(name, part, rules):
    start, cutoff = PARTS[part]
    path = OUT / "parts" / f"{name}-{part}"
    done = path.with_suffix(".done")
    if not done.exists():
        average = AVERAGE.get(name, sc.SMA_BARS)
        rule = rules[name] if name in FEATURES else None
        strategy = Entries(base_strategy(), average, FEATURES.get(name), rule and rule["cuts"])
        policy, hold = None, 24 * HOLDS.get(name, 7)
        if rule:
            policy, hold = HoldByGroup(tuple(24 * d for d in rule["days"])), 24 * max(RULE_DAYS) + 24
        if name == "check7":
            policy, hold = HoldByGroup((168,)), 400
        if name in MARKET_EXITS:
            strategy, hold = MarketExit(base_strategy(), name, rules["R6"]), CAP_DAYS * 24
        markets = sc.markets_for(start, cutoff, clean=True)
        result = sc.run_strategy(strategy, hold, markets, start, cutoff, exit_policy=policy)
        row, trades = sc.summarize(name, 1, result, markets, start, cutoff)
        row["growth"] = ps.growth(ps.equity_marks(result, start))
        row["reasons"] = trades.reason.value_counts().to_dict()
        row["avg_days"] = float(((trades.exit_at - trades.entry_at) / sl.HOUR).mean() / 24)
        trades.to_parquet(f"{path}.parquet")
        done.write_text(json.dumps(row))
        print("finished", path.name, pd.Timestamp.now(), flush=True)
    return json.loads(done.read_text())


def beats(row, base):
    return (not row["halted"] and row["growth"]["yearly_pct"] > base["growth"]["yearly_pct"]
            and (row["growth"]["ratio"] or 0) > (base["growth"]["ratio"] or 0))


def elect(rows):
    passing = [name for name, row in rows.items() if name != "T4" and beats(row, rows["T4"])]
    return max(passing, key=lambda name: rows[name]["growth"]["ratio"], default=None)


def confirmed(row, base):
    return (beats(row, base) and row["trades"] >= 30 and row["cost_to_gross"] is not None
            and row["cost_to_gross"] <= 0.5 and -row["avg_loss"] < row["avg_win"]
            and row["net"] > row["same_money_in_market"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("step", choices=("statistics", "books", "report"))
    parser.add_argument("--part", choices=PARTS)
    parser.add_argument("--only", nargs="*")
    args = parser.parse_args()
    (OUT / "parts").mkdir(parents=True, exist_ok=True)
    saved_rules = OUT / "rules.json"
    if args.step == "statistics":
        trades, tables, rules = statistics()
        trades.to_parquet(OUT / "isolated-trades.parquet")
        for name, table in tables.items():
            table.to_csv(OUT / f"by-{name}.csv", index=False)
            print(name, table.round(2).to_string(index=False), sep="\n")
        rules["R6"] = learn_patterns()
        saved_rules.write_text(json.dumps(rules, indent=2) + "\n")
        print(json.dumps(rules))
        return
    rules = json.loads(saved_rules.read_text())
    if args.step == "books":
        for name in args.only or VERSIONS:
            book(name, args.part, rules)
        return
    rows = {part: {name: book(name, part, rules) for name in VERSIONS} for part in PARTS}
    elected = elect(rows["choose"])
    report = {"prereg_sha256": sl.digest(PREREG), "rules": rules, "elected": elected, "rows": rows,
              "confirmed": bool(elected) and confirmed(rows["check"][elected], rows["check"]["T4"])}
    (OUT / "result.json").write_text(json.dumps(report, indent=2) + "\n")
    keep = ["net", "gross", "costs", "trades", "win_pct", "profit_factor", "max_drawdown_usd", "halted",
            "avg_days", "avg_win", "avg_loss", "same_money_in_market", "yearly_pct", "drop_pct", "ratio"]
    for part, books in rows.items():
        table = pd.DataFrame({name: row | row["growth"] for name, row in books.items()}).loc[keep]
        print(part, table.to_string(float_format=lambda v: f"{v:.2f}"), sep="\n")
    print("elected", elected, "confirmed", report["confirmed"])


if __name__ == "__main__":
    main()
