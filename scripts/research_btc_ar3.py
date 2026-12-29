"""Run the preregistered BTC/USD 12-hour AR(3) backtest on the frozen snapshot."""

import argparse
import hashlib
import json
import math
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd
import research_btc_12h as original
from compare_btc_12h import (
    MAX_DRAWDOWN_USD,
    MIN_TRADES,
    SNAPSHOT_END,
    SNAPSHOT_HASH,
    TEST_START,
    TRAIN_START,
    VALIDATION_START,
)

PREREG_HASH = "a75d8c19f25ab955970f2541446fb42c306a5ea3417c3839e2d35e61834fede9"
WINDOWS = {
    "train": (TRAIN_START, VALIDATION_START),
    "validation": (VALIDATION_START, TEST_START),
    "historical_test": (TEST_START, SNAPSHOT_END),
}
HOURS_PER_BAR = 12
BAR_LENGTH = HOURS_PER_BAR * original.HOUR
FREQUENCY = "12h"
LAGS = ["r1", "r2", "r3"]
NOTIONAL_USD = 15
COST_BPS = {"futures": (5, 5, 0, 1.5), "robinhood": (0, 15, 95, 0)}
PRIMARY = "ar3_long_short_futures"
BENCHMARKS = {
    "buy_and_hold_futures": "futures",
    "buy_and_hold_robinhood": "robinhood",
}
VARIANTS = {
    PRIMARY: "futures",
    "ar3_long_only_futures": "futures",
    "ar3_long_only_robinhood": "robinhood",
}
COST_FIELDS = ["fee_usd", "slippage_usd", "spread_usd", "funding_usd"]
PNL_FIELDS = ["gross_usd", *COST_FIELDS, "cost_usd", "net_usd"]
TRADE_COLUMNS = [
    "window", "strategy", "signal_at", "entered_at", "exited_at", "side", "forecast_bps",
    "entry_usd", "exit_usd", *PNL_FIELDS,
]
DECISION_COLUMNS = [
    "window", "bar_open", *LAGS, "forecast", "reason",
    *(column for strategy in VARIANTS for column in (f"action_{strategy}", f"reason_{strategy}")),
]


def assert_before_holdout(timestamps):
    if not (timestamps < SNAPSHOT_END).all():
        raise ValueError("Bars must precede the reserved future holdout boundary")


def load_snapshot():
    prereg = original.ROOT / "docs/btc_ar3_preregistration.md"
    if hashlib.sha256(prereg.read_bytes()).hexdigest() != PREREG_HASH:
        raise ValueError("AR(3) preregistration differs from the expected SHA-256")
    # Validate the frozen file before the parquet loader can consume any records.
    if hashlib.sha256(original.SNAPSHOT.read_bytes()).hexdigest() != SNAPSHOT_HASH:
        raise ValueError("Snapshot differs from the preregistered SHA-256")
    bars, _ = original.load_research_rows()
    assert_before_holdout(bars.ts)
    if bars.ts.iloc[0] != TRAIN_START or bars.ts.iloc[-1] + original.HOUR != SNAPSHOT_END:
        raise ValueError("Unexpected snapshot boundaries")
    return bars


def build_bars(hourly):
    """Represent incomplete UTC slots with NaNs so a lag cannot skip a gap."""
    assert_before_holdout(hourly.ts)
    timestamps = pd.DatetimeIndex(hourly.ts).tz_convert("UTC")
    if timestamps.has_duplicates or not (timestamps == timestamps.floor("h")).all():
        raise ValueError("Expected distinct timestamps on the UTC hourly grid")
    hourly = hourly.set_index(timestamps).sort_index()
    groups = hourly.resample(FREQUENCY, origin="start_day", closed="left", label="left")
    bars = groups.agg(open=("open", "first"), close=("close", "last"))
    bars.loc[groups.size().ne(HOURS_PER_BAR), ["open", "close"]] = np.nan
    bars.index.name = "bar_open"
    bars["log_return"] = np.log(bars.close / bars.open)
    for lag, field in enumerate(LAGS, start=1):
        bars[field] = bars.log_return.shift(lag)
    return bars


def fit_model(bars, start, end):
    assert_before_holdout(bars.index)
    train = bars.loc[(bars.index >= start) & (bars.index + BAR_LENGTH < end)]
    train = train.dropna(subset=[*LAGS, "log_return"])
    if train.empty:
        raise ValueError("No complete AR(3) training rows")
    design = np.column_stack((np.ones(len(train)), train[LAGS]))
    actual = train.log_return.to_numpy()
    coefficients = np.linalg.lstsq(design, actual, rcond=None)[0]
    residuals = actual - design @ coefficients
    centered = actual - actual.mean()
    total_squares = centered @ centered
    return {
        "coefficients": dict(zip(LAGS, coefficients[1:].tolist(), strict=True)),
        "intercept": float(coefficients[0]),
        "train_rows": len(train),
        "train_r2": float(1 - (residuals @ residuals) / total_squares) if total_squares else None,
    }


def closed_trade(window, strategy, scenario, entered_at, exited_at, side, forecast, entry, exit_):
    ratio = exit_ / entry
    gross = NOTIONAL_USD * (ratio - 1) if side == "LONG" else NOTIONAL_USD * (1 - ratio)
    raw_notional = NOTIONAL_USD * (1 + ratio)
    fee_bps, slippage_bps, spread_bps, funding_bps = COST_BPS[scenario]
    fee = raw_notional * fee_bps / 10_000
    slippage = raw_notional * slippage_bps / 10_000
    spread = raw_notional * spread_bps / 10_000
    periods_held = (exited_at - entered_at) / BAR_LENGTH
    funding = NOTIONAL_USD * funding_bps * periods_held / 10_000
    cost = math.fsum((fee, slippage, spread, funding))
    return {
        "window": window,
        "strategy": strategy,
        "signal_at": entered_at,
        "entered_at": entered_at,
        "exited_at": exited_at,
        "side": side,
        "forecast_bps": forecast * 10_000 if forecast is not None else None,
        "entry_usd": entry,
        "exit_usd": exit_,
        "gross_usd": gross,
        "fee_usd": fee,
        "slippage_usd": slippage,
        "spread_usd": spread,
        "funding_usd": funding,
        "cost_usd": cost,
        "net_usd": gross - cost,
    }


def trade_drawdown(trades):
    equity = peak = drawdown = 0.0
    for trade in trades:
        equity += trade["net_usd"]
        peak = max(peak, equity)
        drawdown = max(drawdown, peak - equity)
    return drawdown


def summarize(window, strategy, trades):
    totals = {field: math.fsum(trade[field] for trade in trades) for field in PNL_FIELDS}
    gross, net = totals["gross_usd"], totals["net_usd"]
    drawdown = trade_drawdown(trades)
    # A profitable series with no loss from the running peak has an unbounded ratio.
    ratio = net / drawdown if drawdown else (math.inf if net > 0 else 0.0)
    return {
        "window": window,
        "strategy": strategy,
        "trades": len(trades),
        "longs": sum(trade["side"] == "LONG" for trade in trades),
        "shorts": sum(trade["side"] == "SHORT" for trade in trades),
        "hit_rate": sum(trade["gross_usd"] > 0 for trade in trades) / len(trades) if trades else None,
        **totals,
        "cost_pct_of_abs_gross": 100 * totals["cost_usd"] / abs(gross) if gross else None,
        "max_drawdown_usd": drawdown,
        "net_to_drawdown": ratio,
        "failed_gates": "",
        "passes": None,
    }


def failed_gates(primary, benchmark):
    failed = []
    if primary["trades"] < MIN_TRADES:
        failed.append("trades < 30")
    if primary["net_usd"] <= 0:
        failed.append("net P&L <= $0")
    if primary["max_drawdown_usd"] > MAX_DRAWDOWN_USD:
        failed.append("drawdown > $15")
    if benchmark["net_usd"] <= 0:
        if primary["net_to_drawdown"] <= 0:
            failed.append("net/drawdown <= 0")
    elif primary["net_to_drawdown"] <= benchmark["net_to_drawdown"]:
        failed.append("net/drawdown <= buy-and-hold")
    return failed


def evaluate_window(window, start, end, bars, model):
    assert_before_holdout(bars.index)
    if end > SNAPSHOT_END:
        raise ValueError("Window extends into the reserved future holdout")
    slots = pd.date_range(start.floor(FREQUENCY), end, freq=FREQUENCY, inclusive="left")
    rows = bars.reindex(slots[slots >= start])
    rows["forecast"] = rows[LAGS].to_numpy() @ np.array(
        [model["coefficients"][lag] for lag in LAGS]
    ) + model["intercept"]
    if np.isinf(rows.forecast).any():
        raise ValueError("Nonfinite AR(3) forecast")

    trades = {strategy: [] for strategy in ("cash", *BENCHMARKS, *VARIANTS)}
    decisions = []
    eligible = []
    for bar_open, entry, exit_, bar_return, r1, r2, r3, forecast in rows.itertuples():
        bar_close = bar_open + BAR_LENGTH
        if pd.isna(bar_return):
            reason = "missing_bar"
        elif bar_close >= end:
            reason = "window_end"
        elif pd.isna(forecast):
            reason = "missing_lag"
        else:
            eligible.append((bar_open, entry, exit_))
            reason = "long" if forecast > 0 else "short" if forecast < 0 else "zero_forecast"

        decision = {
            "window": window, "bar_open": bar_open, "r1": r1, "r2": r2, "r3": r3,
            "forecast": forecast, "reason": reason,
        }
        for strategy, scenario in VARIANTS.items():
            variant_reason = "cash_long_only" if reason == "short" and strategy != PRIMARY else reason
            action = variant_reason.upper() if variant_reason in ("long", "short") else "CASH"
            decision[f"action_{strategy}"] = action
            decision[f"reason_{strategy}"] = variant_reason
            if action != "CASH":
                trades[strategy].append(closed_trade(
                    window, strategy, scenario, bar_open, bar_close, action, forecast, entry, exit_,
                ))
        decisions.append(decision)

    if eligible:
        first_open, entry, _ = eligible[0]
        last_open, _, exit_ = eligible[-1]
        for strategy, scenario in BENCHMARKS.items():
            trades[strategy].append(closed_trade(
                window, strategy, scenario, first_open, last_open + BAR_LENGTH, "LONG", None, entry, exit_,
            ))

    summaries = {strategy: summarize(window, strategy, ledger) for strategy, ledger in trades.items()}
    if window in ("validation", "historical_test"):
        primary = summaries[PRIMARY]
        failed = failed_gates(primary, summaries["buy_and_hold_futures"])
        primary.update(failed_gates=", ".join(failed), passes=not failed)
    return list(summaries.values()), decisions, [trade for ledger in trades.values() for trade in ledger]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, help="Create a new directory for the report files")
    args = parser.parse_args()
    run_at = pd.Timestamp.now(tz="UTC")
    if args.output_dir is None:
        output = Path(tempfile.mkdtemp(prefix="btc-ar3-"))
    else:
        output = args.output_dir
        output.mkdir()

    hourly = load_snapshot()
    print("Reserved future holdout was not accessed.")
    bars = build_bars(hourly)
    model = fit_model(bars, *WINDOWS["train"])
    summaries, decisions, trades = [], [], []
    for window, (start, end) in WINDOWS.items():
        window_summary, window_decisions, window_trades = evaluate_window(window, start, end, bars, model)
        summaries.extend(window_summary)
        decisions.extend(window_decisions)
        trades.extend(window_trades)

    summary = pd.DataFrame(summaries)
    summary.to_csv(output / "summary.csv", index=False)
    pd.DataFrame(decisions, columns=DECISION_COLUMNS).to_csv(output / "decisions.csv", index=False)
    pd.DataFrame(trades, columns=TRADE_COLUMNS).to_csv(output / "trade_ledger.csv", index=False)
    (output / "model.json").write_text(json.dumps(model, indent=2, allow_nan=False) + "\n", encoding="utf-8")

    bounds = {**WINDOWS, "future_holdout": (SNAPSHOT_END, None)}
    manifest = {
        "snapshot_sha256": SNAPSHOT_HASH,
        "preregistration_sha256": PREREG_HASH,
        "window_bounds": {
            name: {"start_inclusive": start.isoformat(), "end_exclusive": end.isoformat() if end else None}
            for name, (start, end) in bounds.items()
        },
        "max_bar_timestamp_read": hourly.ts.max().isoformat(),
        "run_at_utc": run_at.isoformat(),
        "runtime_seconds": (pd.Timestamp.now(tz="UTC") - run_at).total_seconds(),
    }
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    train_r2 = model["train_r2"]
    r2_display = f"{train_r2:.6f}" if train_r2 is not None else "undefined"
    print(f"OLS (train rows={model['train_rows']}, R²={r2_display})")
    coefficients = ", ".join(f"{lag}={value:.8g}" for lag, value in model["coefficients"].items())
    print(f"Intercept={model['intercept']:.8g}, {coefficients}")
    columns = [
        "window", "strategy", "trades", "longs", "shorts", "hit_rate", "gross_usd", "cost_usd",
        "net_usd", "max_drawdown_usd", "net_to_drawdown",
    ]
    print(summary[columns].to_string(index=False, float_format=lambda value: f"{value:.4f}"))
    print("\nGates (train is informational, historical test was previously viewed)")
    screened = summary.loc[summary.passes.notna()]
    for row in screened.itertuples(index=False):
        print(f"  {row.window}: {'PASS' if row.passes else 'FAIL — ' + row.failed_gates}")
    print(f"Pre-registered passes: {int(screened.passes.all())}/1")
    print(f"Reports: {output.resolve()}")


if __name__ == "__main__":
    main()
