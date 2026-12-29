"""Run the closed list in docs/entry_exit_preregistration.md. Design period only."""

from __future__ import annotations

import argparse
import json

import pandas as pd
import shadow_candidates as sc
import shadow_log as sl

from quant_ai.backtest.adaptive_exits import TrailingATR

PREREG = sl.ROOT / "docs/entry_exit_preregistration.md"
OUT = sl.ROOT / "data/reports/entry-exit-study"
JUMP_HOURS, JUMP_ATR = 6, 4.0
PULLBACK_BARS, PULLBACK_ATR = 24, 1.5
HALF = pd.Timestamp("2020-01-01", tz="UTC")
BASES = ("current-trend_following", "current-momentum", "T4")
VERSIONS = [(base, entry, None) for base in BASES for entry in ("J", "P")]
VERSIONS += [("T4", None, 2.0), ("T4", None, 4.0)]


def jumped(close, atr):
    return close - close.shift(JUMP_HOURS) > JUMP_ATR * atr.shift(JUMP_HOURS)


class EntryFilter:
    """Same strategy; only drops entry signals."""

    def __init__(self, base, rule):
        self._base, self._rule = base, rule

    def __getattr__(self, name):
        if name.startswith("__") or name == "_base":
            raise AttributeError(name)
        return getattr(self._base, name)

    def compute(self, frame):
        out = self._base.compute(frame)
        jump = jumped(frame.close, out.atr)
        if self._rule == "J":
            allowed = ~jump
        else:
            recent = jump.astype(float).rolling(PULLBACK_BARS, min_periods=1).max().astype(bool)
            top = frame.close.rolling(PULLBACK_BARS, min_periods=1).max()
            allowed = ~recent | (frame.close <= top - PULLBACK_ATR * out.atr)
        return out.assign(long_entry=out.long_entry.astype(bool) & allowed)


def label(base, entry, trail):
    return "+".join([base, *([entry] if entry else []), *([f"S{trail:g}"] if trail else [])])


def book(base, entry, trail, markets, start, cutoff):
    strategy, hold = sc.strategy_for(base)
    if entry:
        strategy = EntryFilter(strategy, entry)
    policy = TrailingATR(trail) if trail else None
    return sc.run_strategy(strategy, hold, markets, start, cutoff, exit_policy=policy)


def halves(trades):
    early = trades.exit_at < HALF
    return [float(trades.net[early].sum()), float(trades.net[~early].sum())]


def failures(row, base):
    checks = {
        "net": row["net"] > max(0, base["net"]),
        "net_to_drawdown": (row["net_to_drawdown"] or 0) > (base["net_to_drawdown"] or 0),
        "both_halves": all(a > b for a, b in zip(row["halves"], base["halves"], strict=True)),
        "trades": row["trades"] >= 30,
        "cost": row["cost_to_gross"] is not None and row["cost_to_gross"] <= 0.5,
        "loss_smaller_than_win": -row["avg_loss"] < row["avg_win"],
    }
    return [name for name, passed in checks.items() if not passed]


def saved(base, entry, trail, start, cutoff):
    path = OUT / "parts" / label(base, entry, trail)
    if not path.with_suffix(".done").exists():
        markets = sc.markets_for(start, cutoff)
        result = book(base, entry, trail, markets, start, cutoff)
        row, trades = sc.summarize(path.name, 1, result, markets, start, cutoff)
        row["halves"] = halves(trades)
        trades.to_parquet(f"{path}.parquet")
        path.with_suffix(".done").write_text(json.dumps(row))
        print("finished", path.name, pd.Timestamp.now(), flush=True)
    return json.loads(path.with_suffix(".done").read_text())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--only", nargs="*", help="Run just these books and save them; no comparison")
    args = parser.parse_args()
    (OUT / "parts").mkdir(parents=True, exist_ok=True)
    start, cutoff = sl.START, sl.cutoff_for(sl.DESIGN_END)
    if args.only:
        jobs = {label(*job): job for job in [*((base, None, None) for base in BASES), *VERSIONS]}
        for name in args.only:
            saved(*jobs[name], start, cutoff)
        return
    # The bases run again here, so every comparison uses the same code and data.
    bases = {base: saved(base, None, None, start, cutoff) for base in BASES}
    rows = [saved(*version, start, cutoff) for version in VERSIONS]
    for row, (base, _, _) in zip(rows, VERSIONS, strict=True):
        row["fails"] = failures(row, bases[base])
    passed = [(row, v) for row, v in zip(rows, VERSIONS, strict=True) if v[0] == "T4" and not row["fails"]]
    entries = [p for p in passed if p[1][1]]
    trails = [p for p in passed if p[1][2]]
    if entries and trails:
        def best(group):
            return max(group, key=lambda p: p[0]["net_to_drawdown"])[1]
        combined = saved("T4", best(entries)[1], best(trails)[2], start, cutoff)
        combined["fails"] = failures(combined, bases["T4"])
        rows.append(combined)
    table = [*bases.values(), *rows]
    report = {"prereg_sha256": sl.digest(PREREG), "rows": table}
    (OUT / "result.json").write_text(json.dumps(report, indent=2) + "\n")
    keep = ["name", "net", "gross", "costs", "trades", "win_pct", "profit_factor", "max_drawdown_usd",
            "net_to_drawdown", "halves", "net_without_2017", "positive_years", "months_positive", "halted",
            "avg_win", "avg_loss", "fails"]
    print(pd.DataFrame(table).reindex(columns=keep).round(2).T.to_string())


if __name__ == "__main__":
    main()
