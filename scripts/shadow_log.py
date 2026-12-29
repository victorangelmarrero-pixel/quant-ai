"""Offline shadow log for the preregistered crypto-multi design period."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from bisect import bisect_right
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from dataclasses import astuple, dataclass, replace
from datetime import date
from math import isclose
from pathlib import Path

import numpy as np
import pandas as pd

from quant_ai.backtest.costs import AssetCosts, CostModel
from quant_ai.backtest.engine import RAW, Entry, MarketSeries, _bracket_exit
from quant_ai.backtest.metrics import drawdown
from quant_ai.data.models import AssetClass, Timeframe
from quant_ai.phase7 import engine
from quant_ai.phase7.profiles import CRYPTO_MULTI

ROOT = Path(__file__).resolve().parents[1]
PREREG = ROOT / "docs/shadow_log_algorithm_preregistration.md"
SNAPSHOT = ROOT / "data/snapshots/coinbase-phase6d/ohlcv/id-636f696e62617365"
START = pd.Timestamp("2015-07-10", tz="UTC")
DESIGN_END = date(2024, 6, 30)
HOUR = pd.Timedelta(hours=1)
BLOCK = pd.Timedelta(days=28)
CAPITAL = 10_000
# Preregistered costs: Binance.US decides; the other two are reported only.
PROFILE = replace(
    CRYPTO_MULTI,
    costs=CostModel(crypto=AssetCosts(half_spread_bps=5, slippage_bps=5, fee_bps=2)),
    cost_version="binance-us-research-v1",
)
REFERENCE_COSTS = {
    "average": AssetCosts(half_spread_bps=5, slippage_bps=5, fee_bps=67.33),
    "robinhood": AssetCosts(half_spread_bps=95, slippage_bps=15),
}
FAMILIES = ("trend_following", "mean_reversion", "momentum")
HORIZONS = (1, 4, 7, 24, 72, 168)
RESAMPLES = 2000
SEED = 42
COST_REJECTION = "edge_consumed_by_costs"


@dataclass(frozen=True)
class Outcome:
    hypothetical_entry_at: pd.Timestamp | None = None
    hypothetical_entry_price: float | None = None
    hypothetical_exit_at: pd.Timestamp | None = None
    hypothetical_exit_price: float | None = None
    exit_reason: str | None = None
    gross_bps: float | None = None
    cost_bps: float | None = None
    net_bps: float | None = None


SIGNAL_COLUMNS = (
    "family", "symbol", "block_start", "signal_at", "entry_at", "atr_pct", "reference_close",
    "stop", "target", "status", "reasons", "counted", "repeated", *Outcome.__dataclass_fields__,
    *(f"fwd_{h}" for h in HORIZONS),
)


def cutoff_for(through, allow_test=False):
    if through > DESIGN_END and not allow_test:
        raise ValueError(f"--through after {DESIGN_END} requires --allow-test")
    return pd.Timestamp(through, tz="UTC") + pd.Timedelta(days=1)


def load_bars(path, cutoff):
    bars = pd.read_parquet(path, filters=[("ts", "<", cutoff)])
    bars = bars.loc[bars.ts < cutoff].sort_values("ts").reset_index(drop=True)
    if bars.ts.duplicated().any() or not bars.ts.eq(bars.ts.dt.floor("h")).all():
        raise ValueError(f"Nonunique or unaligned hourly bars in {path}")
    return bars


def digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def forward_returns(bars, index, entry_at):
    prices = dict.fromkeys(HORIZONS)
    if index < len(bars) and bars[index].ts == entry_at:
        for horizon in HORIZONS:
            end = index + horizon
            if end < len(bars) and bars[end].ts == entry_at + horizon * HOUR:
                prices[horizon] = 10_000 * (bars[end].open / bars[index].open - 1)
    return {f"fwd_{h}": value for h, value in prices.items()}


def simulate(bars, exit_long, index, entry_at, bracket, notional, cost):
    if index == len(bars) or bars[index].ts != entry_at or bracket is None:
        return Outcome()
    raw = bars[index].open
    scheduled = None
    for i in range(index, len(bars)):
        bar = bars[i]
        # An isolated entry forced through a gap can hit its bracket at once.
        opening_exit = _bracket_exit(bar, bracket, opening=True)
        if opening_exit or scheduled:
            exit_raw, reason = opening_exit or (bar.open, scheduled)
            exit_at = bar.ts
            break
        if intrabar := _bracket_exit(bar, bracket, opening=False):
            exit_raw, reason = intrabar
            exit_at = bar.ts + HOUR
            break
        if exit_long[i]:
            scheduled = "strategy_exit"
        elif i - index + 1 >= engine.HOLD:
            scheduled = "time_exit"
    else:
        return Outcome(entry_at, raw)
    gross = 10_000 * (exit_raw - raw) / raw
    costs = 10_000 * cost.round_trip_fraction(notional, exit_ratio=exit_raw / raw)
    return Outcome(entry_at, raw, exit_at, exit_raw, reason, gross, costs, gross - costs)


def check_parity(outcome, entry, trade, exit_fill):
    notional = entry.shares * entry.raw_price
    actual = (
        trade.entry_at, entry.raw_price, trade.exit_at, exit_fill.raw_price, trade.exit_reason,
        trade.gross_pnl / notional * 10_000, trade.costs / notional * 10_000,
        trade.net_pnl / notional * 10_000,
    )
    if not all(
        value is not None and (isclose(value, expected, rel_tol=1e-6) if isinstance(expected, float)
                               else value == expected)
        for value, expected in zip(astuple(outcome), actual, strict=True)
    ):
        raise AssertionError(
            f"Engine parity failed for {trade.symbol} at {trade.entry_at}: {outcome} != {actual}"
        )


def collect(result, family, strategy, markets, tail, start, end):
    entries = {(f.symbol, f.at): f for f in result.fills if f.side == "buy"}
    exits = {(f.symbol, f.at): f for f in result.fills if f.side == "sell"}
    trades = {(t.symbol, t.entry_at): t for t in result.trades}
    rejections = defaultdict(list)
    orders = []
    shorts = Counter()
    for event in result.audit:
        if event.action == "reject":
            if event.reason == "short_not_supported":
                if start <= event.at < end:
                    shorts[event.symbol] += 1
            elif event.reason == "invalid_bracket":
                if start <= event.at < end:
                    orders.append(event)
            else:
                rejections[event.symbol, event.at].append(event.reason)
        if event.action == "order" and event.reason == "entry" and start <= event.at < end:
            orders.append(event)
    market_map = {market.symbol: market for market in markets}
    cache = {}
    rows, seen = [], set()
    for event in orders:
        symbol = event.symbol
        if symbol not in cache:
            bars = tail[symbol]
            bars.attrs["backtest_symbol"] = symbol
            cache[symbol] = (
                list(bars.itertuples(index=False)), pd.DatetimeIndex(bars.ts), strategy.compute(bars)
            )
        bars, clock, features = cache[symbol]
        entry_at = event.at
        index = int(clock.searchsorted(entry_at))
        bar, row = bars[index - 1], features.iloc[index - 1]
        if bar.ts + HOUR != event.at:
            raise AssertionError(f"No signal bar for {event}")
        key = symbol, entry_at
        fill, trade = entries.get(key), trades.get(key)
        valid = event.reason == "entry"
        stop, target = (event.stop, event.target) if valid else (
            bar.close - row.stop_dist, bar.close + row.tp_dist
        )
        if not valid:
            reasons = [event.reason]
        elif fill:
            seen.add(key)
            reasons = []
        else:
            # A missing next bar is rejected at the next observed open, or at
            # the engine's last timestamp when no further open is in this block.
            last = market_map[symbol].bars.ts.iloc[-1]
            attempt = bars[index].ts if index < len(bars) and bars[index].ts <= last else result.ledger[-1].at
            reasons = rejections[symbol, attempt]
            if not reasons:
                raise AssertionError(f"No fill or rejection for {event}")
        cost = PROFILE.asset_costs(symbol)
        outcome = simulate(
            bars, features.exit_long.to_numpy(), index, entry_at,
            Entry(stop, target, 0, "") if valid else None,
            fill.shares * fill.raw_price if fill else CAPITAL * engine.POSITION_FRACTION, cost,
        )
        if trade:
            check_parity(outcome, fill, trade, exits[symbol, trade.exit_at])
        rows.append({
            "family": family, "symbol": symbol, "block_start": start, "signal_at": event.at,
            "entry_at": entry_at, "atr_pct": 100 * row.atr / bar.close, "reference_close": bar.close,
            "stop": stop, "target": target, "status": "executed" if fill else "rejected",
            "reasons": "|".join(dict.fromkeys(reasons)), **outcome.__dict__,
            **forward_returns(bars, index, entry_at),
        })
    if seen != entries.keys():
        raise AssertionError(f"Unmatched engine entries for {family} in {start}: {entries.keys() - seen}")
    return rows, shorts


def _init_worker(data):
    global _DATA
    _DATA = data


def _block(start):
    end = start + BLOCK
    warmup = max(engine.warmup_bars(), 60)
    markets, tail = [], {}
    for symbol, bars in _DATA.items():
        first, last = bars.ts.searchsorted([start, end])
        if first < warmup or first == last:
            continue
        prefix = bars.iloc[first - warmup:last].reset_index(drop=True)
        market = MarketSeries(symbol, AssetClass.CRYPTO, Timeframe.H1, prefix, price_basis=RAW)
        markets.append(market)
        # A scheduled exit may wait through a gap. Bound the extension by
        # both the observed bars needed for exits and the forward-return clock.
        extension = max(last + engine.HOLD + 1, bars.ts.searchsorted(end + max(HORIZONS) * HOUR))
        tail[symbol] = bars.iloc[first - warmup:extension].reset_index(drop=True)
    variants = {variant.name: variant for variant in engine.variants()}
    rows, books, shorts = [], [], []
    for family in FAMILIES:
        book = {
            "family": family, "block_start": start.isoformat(), "closed_trades": 0,
            "gross_usd": 0.0, "cost_usd": 0.0, "net_usd": 0.0, "max_drawdown_pct": 0.0,
        }
        if markets:
            variant = variants[f"{family}-1-fixed"]
            results = {}
            summary = engine._portfolio(
                markets, variant, CAPITAL, start, end, {}, False, results, PROFILE
            )
            result = results[summary["account_id"]]
            signals, counts = collect(result, family, variant.strategy, markets, tail, start, end)
            rows.extend(signals)
            shorts.extend({
                "family": family, "block_start": start.isoformat(), "symbol": symbol, "count": count,
            } for symbol, count in counts.items())
            equity = np.array([CAPITAL, *(r.equity for r in result.risk_marks)])
            book.update(
                closed_trades=len(result.trades),
                gross_usd=sum(t.gross_pnl for t in result.trades),
                cost_usd=sum(t.costs for t in result.trades),
                net_usd=sum(t.net_pnl for t in result.trades),
                max_drawdown_pct=float(100 * drawdown(equity).max()),
            )
        books.append(book)
    return rows, books, shorts


def select_trades(rows):
    groups = defaultdict(list)
    for row in rows:
        groups[row["family"], row["symbol"]].append(row)
    for group in groups.values():
        real = [row for row in group if row["status"] == "executed"]
        # Real intervals can overlap across the reset of two consecutive books.
        # Prefix maxima let a single lookup test against their union.
        starts = [row["entry_at"] for row in real]
        infinity = pd.Timestamp.max.tz_localize("UTC")
        ends = []
        for row in real:
            ends.append(max(row["hypothetical_exit_at"] or infinity, ends[-1] if ends else starts[0]))
        last_exit = None
        for row in group:
            start = row["signal_at"]
            end = row["hypothetical_exit_at"] or (infinity if row["hypothetical_entry_at"] else start)
            next_real = bisect_right(starts, start)
            conflict = (
                (last_exit is not None and start < last_exit)
                or (next_real > 0 and start < ends[next_real - 1])
                or (next_real < len(starts) and starts[next_real] < end)
            )
            repeated = row["status"] == "rejected" and conflict
            row.update(counted=not repeated, repeated=repeated)
            if row["status"] == "rejected" and row["counted"] and end > start:
                last_exit = end


def build(out, through, jobs, allow_test=False):
    cutoff = cutoff_for(through, allow_test)
    check_output(out, ("signals.parquet", "manifest.json"))
    paths = {symbol: SNAPSHOT / f"id-{symbol.encode().hex()}/1h.parquet" for symbol in CRYPTO_MULTI.symbols}
    data = {symbol: load_bars(path, cutoff) for symbol, path in paths.items()}
    starts = pd.date_range(START, cutoff - BLOCK, freq=BLOCK)
    rows, books, shorts = [], [], []
    with ProcessPoolExecutor(max_workers=jobs, initializer=_init_worker, initargs=(data,)) as pool:
        for signals, block_books, counts in pool.map(_block, starts):
            rows.extend(signals)
            books.extend(block_books)
            shorts.extend(counts)
    rows.sort(key=lambda row: (row["signal_at"], row["family"], row["symbol"]))
    select_trades(rows)
    frame = pd.DataFrame(rows, columns=SIGNAL_COLUMNS)
    for column in ("block_start", "signal_at", "entry_at", "hypothetical_entry_at", "hypothetical_exit_at"):
        frame[column] = pd.to_datetime(frame[column], utc=True)
    frame.attrs.update(books=books, short_signals=shorts, through=through.isoformat())
    manifest = {
        "through": through.isoformat(), "blocks": len(starts),
        "snapshot_sha256": {str(path.relative_to(ROOT)): digest(path) for path in paths.values()},
        "prereg_sha256": digest(PREREG), "script_sha256": digest(Path(__file__)),
        "row_counts": {
            "signals": len(rows), "executed": sum(row["status"] == "executed" for row in rows),
            "rejected": sum(row["status"] == "rejected" for row in rows),
            "counted": sum(row["counted"] for row in rows), "repeated": sum(row["repeated"] for row in rows),
            "null_outcomes": sum(row["net_bps"] is None for row in rows),
            "short_signals": sum(item["count"] for item in shorts),
            "parity_checked_closed_trades": sum(book["closed_trades"] for book in books),
        },
        "short_signals": shorts,
    }
    out.mkdir(parents=True, exist_ok=True)
    frame.to_parquet(out / "signals.parquet", index=False)
    write_json(out / "manifest.json", manifest)
    counts = manifest["row_counts"]
    print(f"Engine parity passed for {counts['parity_checked_closed_trades']} closed executed trades. "
          f"Signals: {len(rows)}. Null outcomes: {counts['null_outcomes']}.")


def write_json(path, payload):
    path.write_text(json.dumps(payload, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def week_weights(signal_at):
    dates = signal_at.dt.normalize()
    starts = dates - pd.to_timedelta(dates.dt.day_of_week, unit="D")
    weeks, index = np.unique(starts.to_numpy(), return_inverse=True)
    rng = np.random.default_rng(SEED)
    weights = rng.multinomial(len(weeks), np.full(len(weeks), 1 / len(weeks)), size=RESAMPLES)
    return index, weights


def week_interval(values, weeks, weights):
    size = weights.shape[1]
    if len(values) == 0:
        return [None, None]
    sums = weights @ np.bincount(weeks, weights=values, minlength=size)
    counts = weights @ np.bincount(weeks, minlength=size)
    observed = counts > 0
    return np.quantile(sums[observed] / counts[observed], [0.025, 0.975]).tolist()


def metrics(group, weights):
    completed = group.dropna(subset=["net_bps"])
    ratio = completed.hypothetical_exit_price / completed.hypothetical_entry_price
    net = completed.net_bps
    gross = completed.gross_bps
    losses = -net[net < 0].sum()
    wins = net[net > 0].sum()
    by_year = completed.groupby("year").net_bps.sum()
    return {
        "n": len(completed), "null": len(group) - len(completed),
        "gross_bps": float(gross.mean()) if len(gross) else None,
        "cost_bps": float(completed.cost_bps.mean()) if len(completed) else None,
        "net_bps": float(net.mean()) if len(net) else None,
        "cost_to_gross": float(completed.cost_bps.sum() / gross.sum()) if gross.sum() > 0 else None,
        "profit_factor": float(wins / losses) if losses else ("inf" if wins else None),
        "win_pct": float(100 * (net > 0).mean()) if len(net) else None,
        "avg_win_bps": float(net[net > 0].mean()) if (net > 0).any() else None,
        "avg_loss_bps": float(net[net < 0].mean()) if (net < 0).any() else None,
        # Same trades repriced; the cost gate is not rerun at these costs.
        "reference_net_bps": {
            name: float((gross - 10_000 * cost.round_trip_fraction(1, exit_ratio=ratio)).mean())
            if len(gross) else None
            for name, cost in REFERENCE_COSTS.items()
        },
        "positive_years": int((by_year > 0).sum()), "observed_years": len(by_year),
        "gross_ci95": week_interval(gross.to_numpy(), completed.week.to_numpy(), weights),
        "net_ci95": week_interval(net.to_numpy(), completed.week.to_numpy(), weights),
    }


def select_forward(frame, horizon):
    selected = []
    for _, group in frame.groupby(["family", "symbol"], sort=False):
        next_signal = None
        for row in group.itertuples():
            if next_signal is None or row.signal_at >= next_signal:
                selected.append(row.Index)
                next_signal = row.entry_at + horizon * HOUR
    return frame.loc[selected]


def fmt(value, places=2):
    return "—" if value is None else (f"{value:.{places}f}" if isinstance(value, float) else str(value))


def interval(values):
    return "[" + ", ".join(map(fmt, values)) + "]"


def table(title, headers, rows):
    print(f"\n{title}")
    lines = [headers, *rows]
    widths = [max(map(len, column)) for column in zip(*lines, strict=True)]
    for line in lines:
        print("  ".join(value.rjust(width) for value, width in zip(line, widths, strict=True)).lstrip())


def analyze(out):
    check_output(out, ("signals.parquet", "analysis.json"))
    frame = pd.read_parquet(out / "signals.parquet").sort_values("signal_at", kind="stable")
    books = frame.attrs["books"]
    frame["group"] = np.select(
        [frame.status.eq("executed"), frame.reasons.str.split("|", regex=False).map(
            lambda reasons: COST_REJECTION in reasons
        ).astype(bool)],
        ["executed", "rejected_cost"],
        default="rejected_other",
    )
    frame["year"] = frame.signal_at.dt.year
    frame["week"], weights = week_weights(frame.signal_at) if len(frame) else ([], np.zeros((RESAMPLES, 0)))
    quantiles = frame.atr_pct.quantile([1 / 3, 2 / 3])
    low, high = quantiles.tolist()
    frame["ATR tercile"] = np.select(
        [frame.atr_pct <= low, frame.atr_pct <= high], ["low", "middle"], default="high"
    )
    counted = frame.loc[frame.counted.astype(bool)]
    groups = []
    group_names = ("executed", "rejected_cost", "rejected_other")
    for dimension, values in (
        ("overall", ("all",)), ("family", FAMILIES), ("symbol", CRYPTO_MULTI.symbols),
        ("year", sorted(frame.year.unique())), ("ATR tercile", ("low", "middle", "high")),
    ):
        for value in values:
            subset = counted if dimension == "overall" else counted.loc[counted[dimension] == value]
            for name in group_names:
                groups.append({
                    "dimension": dimension, "value": str(value), "group": name,
                    **metrics(subset.loc[subset.group == name], weights),
                })
    forward = []
    for horizon in HORIZONS:
        selected = select_forward(frame, horizon)
        for family in FAMILIES:
            group = selected.loc[selected.family == family]
            name = f"fwd_{horizon}"
            known = group.dropna(subset=[name])
            values = known[name].to_numpy()
            mean = float(values.mean()) if len(values) else None
            forward.append({
                "family": family, "hours": horizon, "n": len(values), "null": len(group) - len(values),
                "mean_bps": mean,
                "above_24_bps": mean > 24 if mean is not None else None,
                "above_220_bps": mean > 220 if mean is not None else None,
                "ci95": week_interval(values, known.week.to_numpy(), weights),
            })
    actual = [
        {"family": family, **{
            field: sum(book[field] for book in books if family == "all" or book["family"] == family)
            for field in ("closed_trades", "gross_usd", "cost_usd", "net_usd")
        }}
        for family in ("all", *FAMILIES)
    ]
    null_outcomes = int(frame.net_bps.isna().sum())
    print(f"Signals: {len(frame)}. Null outcomes: {null_outcomes} ({counted.net_bps.isna().sum()} counted).")
    print(f"ATR tercile cutoffs (%): {fmt(low, 6)}, {fmt(high, 6)}")
    table(
        "Trade outcomes (bps, ISO-week bootstrap 95% intervals)",
        ("Split", "Value", "Group", "N", "Null", "Gross", "Cost", "Net", "Cost/Gross", "PF", "Win %",
         "Avg win", "Avg loss", "Net avg-exch", "Net RH", "+ Years", "Gross CI", "Net CI"),
        [
            (row["dimension"], row["value"], row["group"],
             *(fmt(row[key]) for key in ("n", "null", "gross_bps", "cost_bps", "net_bps", "cost_to_gross",
                                         "profit_factor", "win_pct", "avg_win_bps", "avg_loss_bps")),
             *(fmt(row["reference_net_bps"][key]) for key in REFERENCE_COSTS),
             f"{row['positive_years']}/{row['observed_years']}",
             interval(row["gross_ci95"]), interval(row["net_ci95"]))
            for row in groups
        ],
    )
    table(
        "Non-overlapping forward returns (entry open to horizon open, bps)",
        ("Family", "Hours", "N", "Null", "Mean", "Mean > 24", "Mean > 220", "95% CI"),
        [
            (*(fmt(row[key]) for key in ("family", "hours", "n", "null", "mean_bps", "above_24_bps",
                                         "above_220_bps")),
             interval(row["ci95"]))
            for row in forward
        ],
    )
    table(
        "Realized engine results (USD)",
        ("Family", "Trades", "Gross", "Cost", "Net"),
        [tuple(fmt(value) for value in row.values()) for row in actual],
    )
    drawdowns = defaultdict(dict)
    for book in books:
        drawdowns[book["block_start"][:10]][book["family"]] = book["max_drawdown_pct"]
    table(
        "Max engine drawdown by block (%)",
        ("UTC block start", *FAMILIES),
        [(start, *(fmt(values[family], 4) for family in FAMILIES)) for start, values in drawdowns.items()],
    )
    write_json(out / "analysis.json", {
        "through": frame.attrs["through"], "signals": len(frame), "null_outcomes": null_outcomes,
        "atr_tercile_cutoffs_pct": [low, high] if len(frame) else [None, None],
        "bootstrap": {"unit": "ISO week", "samples": RESAMPLES, "seed": SEED},
        "groups": groups, "forward": forward, "actual_usd": actual, "blocks": books,
    })


def check_output(out, files):
    paper = ROOT / "data/paper"
    for name in files:
        path = Path(os.path.abspath(out / name))
        if path.is_relative_to(paper) or path.resolve().is_relative_to(paper):
            raise ValueError("--out must be outside data/paper")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    build_cmd = commands.add_parser("build")
    build_cmd.add_argument("--through", type=date.fromisoformat, required=True)
    build_cmd.add_argument("--allow-test", action="store_true")
    build_cmd.add_argument("--jobs", type=int, default=6)
    analyze_cmd = commands.add_parser("analyze")
    for command in (build_cmd, analyze_cmd):
        command.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.command == "build":
            if args.jobs < 1:
                raise ValueError("--jobs must be positive")
            build(args.out, args.through, args.jobs, args.allow_test)
        else:
            analyze(args.out)
    except ValueError as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
