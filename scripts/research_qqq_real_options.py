"""Reprice the study's 2026 QQQ calls with real hourly option bars saved from Robinhood (read-only)."""

import argparse
import json
from pathlib import Path

import pandas as pd
from research_qqq import CONTRACT_FEE, OPTION_COSTS, ROOT, STOP, TARGET, load, stats, verify

from quant_ai.data.calendar import NY

FIRST_REAL = pd.Timestamp("2026-01-06 15:00", tz="UTC")
HOUR = pd.Timedelta(hours=1)
STUDY = ROOT / "data/reports/qqq-study"


def wanted(study=STUDY):
    rows = pd.read_csv(study / "trades_options.csv", parse_dates=["entry_at", "exit_at", "expiry"])
    rows = rows[(rows.scenario == "main") & (rows.entry_at >= FIRST_REAL)]
    return rows.reset_index(drop=True)


def read_bars(folder):
    """Real bars by (expiry, strike); gap-filled rows are discarded."""
    found = {}
    for path in sorted(Path(folder).glob("*.json")):
        for item in json.loads(path.read_text())["data"]["results"]:
            code = item["occ_symbol"].split()[1]
            key = pd.Timestamp("20" + code[:6]), int(code[7:]) / 1000
            for bar in item["bars"]:
                if not bar.get("interpolated"):
                    values = [float(bar[f"{name}_price"]) for name in ("open", "high", "low", "close")]
                    found.setdefault(key, {})[pd.Timestamp(bar["begins_at"])] = values
    names = ["open", "high", "low", "close"]
    return {
        k: pd.DataFrame.from_dict(v, orient="index", columns=names).sort_index() for k, v in found.items()
    }


def price_at(bars, when):
    """Real price at a trade time, following amendment 1. None when no real bar covers it."""
    local = when.tz_convert(NY)
    if (local.hour, local.minute) == (9, 30):
        when = when + HOUR / 2
    elif local.minute == 30:
        start = when - HOUR / 2
        return (bars.open[start] + bars.close[start]) / 2 if start in bars.index else None
    if when in bars.index:
        return bars.open[when]
    before = when - HOUR
    return bars.close[before] if before in bars.index else None


def exit_3to1(bars, entry_at, entry, limit_at):
    """First real touch of -13.33% or +40% in hours starting after the entry; the loss wins ties."""
    stop, target = entry * (1 - STOP), entry * (1 + TARGET)
    path = bars[(bars.index >= entry_at) & (bars.index < limit_at)]
    for at, bar in path.iterrows():
        if at > path.index[0] and bar.open <= stop:
            return bar.open, at
        if bar.low <= stop:
            return stop, at + HOUR
        if bar.high >= target:
            return target, at + HOUR
    return price_at(bars, limit_at), limit_at


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--raw", type=Path, default=STUDY / "robinhood")
    args = parser.parse_args()
    rows = wanted()
    if args.list:
        need = rows.groupby(["expiry", "strike"]).agg(first=("entry_at", "min"), last=("exit_at", "max"))
        print(len(rows), "trades")
        print(need.to_string())
        return
    data, days = read_bars(args.raw), load("B")
    out = []
    for row in rows.itertuples():
        bars = data.get((row.expiry, row.strike))
        entry = price_at(bars, row.entry_at) if bars is not None else None
        if not entry:
            continue
        leave, at = None, row.exit_at
        if row.exit == "mirror":
            leave = price_at(bars, at)
        else:
            if row.part == "A":
                limit = days.end[days.ts.dt.date == row.entry_at.date()].iloc[0]
            else:
                later = days.ts[days.ts > row.entry_at]
                limit = later.iloc[6] if len(later) > 6 else days.end.iloc[-1]
            leave, at = exit_3to1(bars, row.entry_at, entry, limit)
        if leave is None:
            continue
        size, cost = 100 * row.contracts, OPTION_COSTS["main"]
        gross = size * (leave - entry)
        costs = size * cost * (entry + leave) + 2 * CONTRACT_FEE * row.contracts
        out.append(
            row._asdict()
            | {
                "model_entry": row.entry_price,
                "model_exit": row.exit_price,
                "model_net": row.net,
                "entry_price": entry,
                "exit_price": leave,
                "exit_at": at,
                "gross": gross,
                "costs": costs,
                "net": gross - costs,
                "stake": size * entry,
            }
        )
    real = pd.DataFrame(out).drop(columns="Index").sort_values("entry_at", ignore_index=True)
    keep = []
    for _, group in real.groupby(["part", "variant", "exit"]):
        free = pd.Timestamp(0, tz="UTC")
        for row in group.itertuples():
            if row.entry_at >= free:
                keep.append(row.Index)
                free = row.exit_at
    dropped = len(real) - len(keep)
    real = real.loc[sorted(keep)].reset_index(drop=True)
    verify(real)
    real.to_csv(STUDY / "trades_options_real.csv", index=False)
    print(f"{len(rows)} trades, {len(rows) - len(real) - dropped} without real prices, {dropped} overlapping")
    table = []
    for key, group in real.groupby(["part", "exit", "variant"]):
        model = group.assign(net=group.model_net)
        table.append(
            dict(zip(("part", "exit", "variant"), key, strict=True))
            | stats(group)
            | {"model_net": model.net.sum()}
        )
    table = pd.DataFrame(table)
    table.to_csv(STUDY / "summary_real.csv", index=False)
    print(table.round(2).to_string())
    error = 100 * (real.model_entry / real.entry_price - 1)
    print("model premium error %:", error.quantile([0.1, 0.5, 0.9]).round(1).to_dict())


if __name__ == "__main__":
    main()
