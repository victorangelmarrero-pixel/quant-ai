"""Run the preregistered BTC/USD daily trend backtest on the frozen snapshot."""

import argparse
import hashlib
import json
import math
import tempfile
from pathlib import Path

import pandas as pd
import research_btc_12h as original
from compare_btc_12h import (
    SNAPSHOT_END,
    SNAPSHOT_HASH,
    TEST_START,
    TRAIN_START,
    VALIDATION_START,
    trade_drawdown,
)

PREREG_HASH = "f7d3936de084e82109aa6e15f60d02ae8a9a5e6b74aa53596b0d394bbff0170a"
HOLDOUT_END = pd.Timestamp("2027-11-29 21:00", tz="UTC")
WINDOWS = {
    "train": (TRAIN_START, VALIDATION_START),
    "validation": (VALIDATION_START, TEST_START),
    "historical_test": (TEST_START, SNAPSHOT_END),
}
DAILY_CLOSE_OFFSET = pd.Timedelta(hours=23)
MAX_EXECUTION_DELAY = pd.Timedelta(hours=6)
DAY = pd.Timedelta(days=1)
TRADE_COLUMNS = [
    "window", "strategy", "signal_at", "entered_at", "exited_at", "entry_usd", "exit_usd",
    "gross_usd", "slippage_usd", "spread_usd", "modeled_cost_usd", "net_usd", "exit_reason",
]
DECISION_COLUMNS = [
    "window", "date", "close", "sma200", "distance_pct", "state_before",
    "target", "action", "reason", "flags",
]


def assert_before_holdout(timestamps):
    if not (timestamps < SNAPSHOT_END).all():
        raise ValueError("Bars must precede the reserved future holdout boundary")


def daily_closes(bars):
    """Use a UTC calendar grid so the SMA never skips over missing daily closes."""
    assert_before_holdout(bars.ts)
    dates = pd.date_range(bars.ts.min().normalize(), bars.ts.max().normalize(), freq="D")
    at_daily_close = bars.ts.eq(bars.ts.dt.normalize() + DAILY_CLOSE_OFFSET)
    closes = bars.loc[at_daily_close].set_index("ts").close
    closes.index = closes.index.normalize()
    closes = closes.reindex(dates)
    return pd.DataFrame({"close": closes, "sma200": closes.rolling(200, min_periods=200).mean()})


def execution_at(opens, signal_at):
    due = signal_at.normalize() + DAY
    index = opens.index.searchsorted(due)
    if index < len(opens) and opens.index[index] - due <= MAX_EXECUTION_DELAY:
        return opens.index[index]
    return None


def closed_trade(window, strategy, position, exited_at, opens, reason):
    signal_at, entered_at = position
    entry_price = opens.at[entered_at]
    exit_price = opens.at[exited_at]
    ratio = exit_price / entry_price
    gross = original.NOTIONAL_USD * (ratio - 1)
    traded_notional = original.NOTIONAL_USD * (1 + ratio)
    cost = original.NOTIONAL_USD * original.COST.round_trip_fraction(original.NOTIONAL_USD, exit_ratio=ratio)
    return {
        "window": window,
        "strategy": strategy,
        "signal_at": signal_at,
        "entered_at": entered_at,
        "exited_at": exited_at,
        "entry_usd": entry_price,
        "exit_usd": exit_price,
        "gross_usd": gross,
        "slippage_usd": traded_notional * original.COST.slippage_bps / 10_000,
        "spread_usd": traded_notional * original.COST.half_spread_bps / 10_000,
        "modeled_cost_usd": cost,
        "net_usd": gross - cost,
        "exit_reason": reason,
    }


def trend_trades(window, days, opens, end):
    strategy = "trend_sma200"
    final_at = opens.index.max()
    position = None
    decisions, trades = [], []
    for date, close, sma in days.itertuples():
        signal_at = date + DAILY_CLOSE_OFFSET
        # The final hourly open can come before the day's decision at the close.
        if position is not None and final_at <= signal_at:
            trades.append(closed_trade(window, strategy, position, final_at, opens, "forced_window_close"))
            position = None

        state = "LONG" if position is not None else "CASH"
        target = action = flags = ""
        distance = None
        if signal_at >= end:
            reason = "window_ended_before_daily_close"
        elif pd.isna(close):
            reason, flags = "missing_daily_close", "missing_daily_close, insufficient_history"
        elif pd.isna(sma):
            reason = flags = "insufficient_history"
        else:
            distance = 100 * (close / sma - 1)
            target = "LONG" if close > sma else "CASH"
            reason = "above_sma200" if target == "LONG" else "at_or_below_sma200"
            action = "hold long" if state == "LONG" else "stay cash"
            if target != state:
                executed_at = execution_at(opens, signal_at)
                if executed_at is None:
                    flags = "execution_bar_missing"
                elif position is None:
                    position = signal_at, executed_at
                    action = "enter"
                else:
                    trades.append(closed_trade(window, strategy, position, executed_at, opens, reason))
                    position = None
                    action = "exit"

        decisions.append({
            "window": window,
            "date": date.date(),
            "close": close,
            "sma200": sma,
            "distance_pct": distance,
            "state_before": state,
            "target": target,
            "action": action,
            "reason": reason,
            "flags": flags,
        })

    if position is not None:
        trades.append(closed_trade(window, strategy, position, final_at, opens, "forced_window_close"))
    return decisions, trades


def buy_and_hold(window, days, opens, end):
    first_decision = days.dropna(subset=["sma200"]).index
    if first_decision.empty:
        return []
    signal_at = first_decision[0] + DAILY_CLOSE_OFFSET
    if signal_at >= end:
        return []
    entered_at = execution_at(opens, signal_at)
    if entered_at is None:
        return []
    return [closed_trade(
        window, "buy_and_hold", (signal_at, entered_at), opens.index[-1], opens, "forced_window_close",
    )]


def summarize(window, strategy, trades, opens, start, end):
    hours = (end - start) / original.HOUR
    held_hours = sum((trade["exited_at"] - trade["entered_at"]) / original.HOUR for trade in trades)
    gross, slippage, spread, cost, net = (
        math.fsum(trade[field] for trade in trades)
        for field in ("gross_usd", "slippage_usd", "spread_usd", "modeled_cost_usd", "net_usd")
    )
    drawdown = trade_drawdown(trades, opens)
    return {
        "window": window,
        "strategy": strategy,
        "trades": len(trades),
        "gross_usd": gross,
        "slippage_usd": slippage,
        "spread_usd": spread,
        "cost_usd": cost,
        "net_usd": net,
        "cost_pct_of_abs_gross": 100 * cost / abs(gross) if gross else None,
        "max_drawdown_usd": drawdown,
        "net_to_drawdown": net / drawdown if drawdown else 0.0,
        "exposure_pct_hours": 100 * held_hours / hours,
        "trades_per_year": len(trades) * (365.25 * 24) / hours,
        "failed_gates": "",
        "passes": None,
    }


def failed_gates(trend, benchmark):
    failed = []
    if trend["trades"] < 3:
        failed.append("trades < 3")
    if trend["net_usd"] <= 0:
        failed.append("net P&L <= $0")
    if trend["max_drawdown_usd"] > 15:
        failed.append("drawdown > $15")
    if benchmark["net_usd"] <= 0:
        if trend["net_to_drawdown"] <= 0:
            failed.append("net/drawdown <= 0")
    elif trend["net_to_drawdown"] <= benchmark["net_to_drawdown"]:
        failed.append("net/drawdown <= buy-and-hold")
    return failed


def evaluate_window(window, start, end, daily, opens):
    assert_before_holdout(opens.index)
    opens = opens.loc[(opens.index >= start) & (opens.index < end)]
    # Assign each decision day to the window containing its 23:00 timestamp.
    signal_times = daily.index + DAILY_CLOSE_OFFSET
    days = daily.loc[(signal_times >= start) & (signal_times < end)]
    if end == SNAPSHOT_END and end.normalize() in daily.index and end.hour < 23:
        days = pd.concat([days, daily.loc[[end.normalize()]]])
    decisions, trend = trend_trades(window, days, opens, end)
    benchmark = buy_and_hold(window, days, opens, end)
    summaries = [
        summarize(window, strategy, trades, opens, start, end)
        for strategy, trades in (("cash", []), ("buy_and_hold", benchmark), ("trend_sma200", trend))
    ]
    if window in ("validation", "historical_test"):
        failed = failed_gates(summaries[2], summaries[1])
        summaries[2].update(failed_gates=", ".join(failed), passes=not failed)
    return summaries, decisions, benchmark + trend


def load_snapshot():
    prereg = original.ROOT / "docs/btc_trend_preregistration.md"
    if hashlib.sha256(prereg.read_bytes()).hexdigest() != PREREG_HASH:
        raise ValueError("Trend preregistration differs from the expected SHA-256")
    if hashlib.sha256(original.SNAPSHOT.read_bytes()).hexdigest() != SNAPSHOT_HASH:
        raise ValueError("Snapshot differs from the preregistered SHA-256")
    cost = original.COST
    if (
        original.NOTIONAL_USD != 15
        or cost.commission_usd != 0
        or cost.fee_bps != 0
        or cost.slippage_bps != 15
        or cost.half_spread_bps != 95
    ):
        raise ValueError("Original sizing or costs differ from the preregistration")
    bars, _ = original.load_research_rows()
    assert_before_holdout(bars.ts)
    if bars.ts.iloc[0] != TRAIN_START or bars.ts.iloc[-1] + original.HOUR != SNAPSHOT_END:
        raise ValueError("Unexpected snapshot boundaries")
    return bars


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, help="Create a new directory for the report files")
    args = parser.parse_args()
    output = Path(tempfile.mkdtemp(prefix="btc-trend-")) if args.output_dir is None else args.output_dir
    if args.output_dir is not None:
        output.mkdir()

    run_at = pd.Timestamp.now(tz="UTC")
    bars = load_snapshot()
    print("Reserved future holdout was not accessed.")
    daily = daily_closes(bars)
    opens = bars.set_index("ts").open

    summaries, decisions, trades = [], [], []
    for window, (start, end) in WINDOWS.items():
        window_summary, window_decisions, window_trades = evaluate_window(window, start, end, daily, opens)
        summaries.extend(window_summary)
        decisions.extend(window_decisions)
        trades.extend(window_trades)

    summary = pd.DataFrame(summaries)
    summary.to_csv(output / "summary.csv", index=False)
    pd.DataFrame(decisions, columns=DECISION_COLUMNS).to_csv(output / "decisions.csv", index=False)
    pd.DataFrame(trades, columns=TRADE_COLUMNS).to_csv(output / "trade_ledger.csv", index=False)
    bounds = {**WINDOWS, "future_holdout": (SNAPSHOT_END, HOLDOUT_END)}
    manifest = {
        "snapshot_sha256": SNAPSHOT_HASH,
        "preregistration_sha256": PREREG_HASH,
        "window_bounds": {
            name: {"start_inclusive": start.isoformat(), "end_exclusive": end.isoformat()}
            for name, (start, end) in bounds.items()
        },
        "max_bar_timestamp_read": bars.ts.max().isoformat(),
        "run_at_utc": run_at.isoformat(),
        "runtime_seconds": (pd.Timestamp.now(tz="UTC") - run_at).total_seconds(),
    }
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    columns = [
        "window", "strategy", "trades", "gross_usd", "cost_usd", "net_usd", "max_drawdown_usd",
        "net_to_drawdown", "exposure_pct_hours", "trades_per_year",
    ]
    print(summary[columns].to_string(index=False, float_format=lambda value: f"{value:.4f}"))
    screened = summary.loc[summary.passes.notna()]
    print("\nGates (train is informational, historical test was previously viewed)")
    for row in screened.itertuples(index=False):
        print(f"  {row.window}: {'PASS' if row.passes else 'FAIL — ' + row.failed_gates}")
    print(f"Pre-registered passes: {int(screened.passes.all())}/1")
    print(f"Reports: {output.resolve()}")


if __name__ == "__main__":
    main()
