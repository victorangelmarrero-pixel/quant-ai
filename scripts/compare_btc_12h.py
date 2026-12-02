"""Reproduce the original experiment and run the registered BTC/USD comparison."""

import argparse
import hashlib
import math
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd
import research_btc_12h as original

SNAPSHOT_HASH = "ae0b0c7c0f67a1a98122f02d47cc23b122bb4fa613617aea6931c440a00d91a9"
TRAIN_START = pd.Timestamp("2015-07-08 09:00", tz="UTC")
VALIDATION_START = pd.Timestamp("2022-05-10 05:00", tz="UTC")
TEST_START = pd.Timestamp("2024-08-19 08:00", tz="UTC")
SNAPSHOT_END = pd.Timestamp("2026-11-29 21:00", tz="UTC")
MIN_TRADES = 30
MAX_DRAWDOWN_USD = 15.0
TRADE_COLUMNS = [
    "window", "strategy", "signal_at", "entered_at", "exited_at", "side",
    "predicted_return_bps", "entry_usd", "exit_usd", "gross_usd", "commission_usd",
    "slippage_usd", "spread_usd", "modeled_cost_usd", "net_usd",
]


def chronological_rows(rows, start, end):
    return rows.loc[(rows.known_at >= start) & (rows.exit_at < end)]


def regression_forecasts(train, validation, test):
    features = original.FEATURES
    average = train[features].mean()
    scale = train[features].std()
    target_average = train.log_return.mean()
    train_x = (train[features] - average) / scale
    coefficients = np.linalg.lstsq(train_x, train.log_return - target_average, rcond=None)[0]
    return {
        name: ((window[features] - average) / scale).to_numpy() @ coefficients + target_average
        for name, window in (("validation", validation), ("historical_test", test))
    }


def trade_drawdown(trades, opens):
    realized = 0.0
    peak = 0.0
    max_drawdown = 0.0
    notional = original.NOTIONAL_USD
    for trade in trades:
        first = pd.Timestamp(trade["entered_at"])
        last = pd.Timestamp(trade["exited_at"])
        for price in opens.loc[first:last]:
            ratio = price / trade["entry_usd"]
            liquidation_cost = notional * original.COST.round_trip_fraction(notional, exit_ratio=ratio)
            equity = realized + notional * (ratio - 1) - liquidation_cost
            peak = max(peak, equity)
            max_drawdown = max(max_drawdown, peak - equity)
        realized += trade["net_usd"]
    return max_drawdown


def evaluate(name, strategy, window, prediction, opens):
    if not np.isfinite(prediction).all():
        raise ValueError(f"Nonfinite prediction in {name}/{strategy}")

    trades = original.evaluate(window, prediction, allow_shorts=False, include_trades=True)["ledger"]
    traded = {trade["signal_at"] for trade in trades}
    for trade in trades:
        total_notional = original.NOTIONAL_USD * (1 + trade["exit_usd"] / trade["entry_usd"])
        trade.update(
            window=name,
            strategy=strategy,
            commission_usd=2 * original.COST.commission_usd,
            slippage_usd=total_notional * original.COST.slippage_bps / 10_000,
            spread_usd=total_notional * original.COST.half_spread_bps / 10_000,
        )

    decisions = []
    for row, forecast in zip(window.itertuples(index=False), np.expm1(prediction), strict=True):
        decision_at = row.known_at.isoformat()
        signal = forecast > original.THRESHOLD
        if decision_at in traded:
            status = "entry_scheduled"
        elif signal:
            status = "overlapping_position"
        elif strategy == "zero_prediction":
            status = "always_cash"
        else:
            status = "at_or_below_hurdle"
        decisions.append(
            {
                "window": name,
                "strategy": strategy,
                "decision_at": decision_at,
                "eligible_entry_at": row.entry_at.isoformat(),
                "eligible_exit_at": row.exit_at.isoformat(),
                "predicted_return_bps": forecast * 10_000,
                "signal": "LONG" if signal else "CASH",
                "status": status,
            }
        )

    decisions = pd.DataFrame(decisions)
    statuses = decisions.status.value_counts()
    ledger = pd.DataFrame(trades, columns=TRADE_COLUMNS)
    net = math.fsum(ledger.net_usd)
    drawdown = trade_drawdown(trades, opens)
    failed = []
    if len(trades) < MIN_TRADES:
        failed.append("trades < 30")
    if net <= 0:
        failed.append("net P&L <= $0")
    if drawdown > MAX_DRAWDOWN_USD:
        failed.append("drawdown > $15")

    summary = {
        "window": name,
        "strategy": strategy,
        "first_decision_utc": decisions.decision_at.iloc[0],
        "last_decision_utc": decisions.decision_at.iloc[-1],
        "last_eligible_exit_utc": decisions.eligible_exit_at.iloc[-1],
        "decisions": len(decisions),
        "long_signals": int(decisions.signal.eq("LONG").sum()),
        "trades": len(trades),
        "gross_usd": math.fsum(ledger.gross_usd),
        "commission_usd": math.fsum(ledger.commission_usd),
        "slippage_usd": math.fsum(ledger.slippage_usd),
        "spread_usd": math.fsum(ledger.spread_usd),
        "cost_usd": math.fsum(ledger.modeled_cost_usd),
        "net_usd": net,
        "max_drawdown_usd": drawdown,
        "always_cash": statuses.get("always_cash", 0),
        "at_or_below_hurdle": statuses.get("at_or_below_hurdle", 0),
        "overlapping_position": statuses.get("overlapping_position", 0),
        "failed_gates": ", ".join(failed),
    }
    return summary, decisions, ledger


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, help="Create a new directory for the report files")
    args = parser.parse_args()
    if hashlib.sha256(original.SNAPSHOT.read_bytes()).hexdigest() != SNAPSHOT_HASH:
        raise ValueError("Snapshot differs from the preregistered SHA-256")
    if (
        original.NOTIONAL_USD != 15
        or original.ENTRY_OFFSET != 2
        or original.HOLD_HOURS != 12
        or original.COST.half_spread_bps != 95
        or original.COST.slippage_bps != 15
        or original.COST.commission_usd != 0
        or original.COST.fee_bps != 0
    ):
        raise ValueError("Original execution or costs differ from the preregistration")

    baseline = subprocess.run(
        [sys.executable, str(Path(original.__file__).resolve())], check=True, capture_output=True, text=True
    ).stdout
    print(baseline, end="", flush=True)

    bars, rows = original.load_research_rows()
    if bars.ts.iloc[0] != TRAIN_START or bars.ts.iloc[-1] + original.HOUR != SNAPSHOT_END:
        raise ValueError("Unexpected snapshot boundaries")
    train = chronological_rows(rows, TRAIN_START, VALIDATION_START)
    validation = chronological_rows(rows, VALIDATION_START, TEST_START)
    test = chronological_rows(rows, TEST_START, SNAPSHOT_END)
    regression = regression_forecasts(train, validation, test)
    momentum = np.log(bars.close).diff(12)
    opens = bars.set_index("ts").open

    summaries, decisions, ledgers = [], [], []
    for name, window in (("validation", validation), ("historical_test", test)):
        rules = {
            "zero_prediction": np.zeros(len(window)),
            "simple_momentum": momentum.loc[window.index].to_numpy(),
            "current_regression": regression[name],
        }
        for strategy, prediction in rules.items():
            summary, decision_rows, ledger = evaluate(name, strategy, window, prediction, opens)
            summaries.append(summary)
            decisions.append(decision_rows)
            if not ledger.empty:
                ledgers.append(ledger)

    summary = pd.DataFrame(summaries)
    decision_log = pd.concat(decisions, ignore_index=True)
    ledger = pd.concat(ledgers, ignore_index=True) if ledgers else pd.DataFrame(columns=TRADE_COLUMNS)
    passed = summary.groupby("strategy", sort=False).failed_gates.apply(lambda gates: gates.eq("").all())

    if args.output_dir is None:
        output = Path(tempfile.mkdtemp(prefix="btc-12h-"))
    else:
        output = args.output_dir.resolve()
        output.mkdir()
    (output / "baseline.json").write_text(baseline, encoding="utf-8")
    summary.to_csv(output / "summary.csv", index=False)
    decision_log.to_csv(output / "decisions.csv", index=False)
    ledger.to_csv(output / "trade_ledger.csv", index=False)

    print(f"\nTraining rows: {len(train)} (last training exit {train.exit_at.iloc[-1].isoformat()})")
    print("Historical test is contaminated. Reserved future holdout was not accessed.")
    print(summary.to_string(index=False, float_format=lambda value: f"{value:.4f}"))
    print(f"Retrospective passes: {int(passed.sum())}/{len(passed)}")
    print(f"Reports: {output}")


if __name__ == "__main__":
    main()
