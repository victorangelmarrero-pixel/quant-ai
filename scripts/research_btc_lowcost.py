"""Run the preregistered BTC/USD low-cost family on the frozen snapshot."""

import argparse
import hashlib
import json
import math
import tempfile
from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd
import research_btc_12h as original
import research_btc_ar3 as ar3
import research_btc_trend as trend
from compare_btc_12h import SNAPSHOT_END, SNAPSHOT_HASH, TRAIN_START, chronological_rows

PREREG_HASH = "82afd53947432a519fa2921f73ef40341c6585dc640f6c446e9c11367aa053c2"
NOTIONAL_USD = 15
FEE_BPS = 25
SLIPPAGE_BPS = 5
HURDLE = 0.0060
VARIANTS = ("trend200", "trend200_band5", "momentum12h_hurdle", "ar3_hurdle")
PNL_FIELDS = ("gross_usd", "fee_usd", "slippage_usd", "cost_usd", "net_usd")
TRADE_COLUMNS = [
    "window", "strategy", "signal_at", "entered_at", "exited_at", "entry_usd", "exit_usd",
    *PNL_FIELDS, "exit_reason",
]
DECISION_COLUMNS = ["window", "variant", "decision_at", "inputs", "state_before", "action", "reason"]


def load_snapshot():
    prereg = original.ROOT / "docs/btc_lowcost_family_preregistration.md"
    if hashlib.sha256(prereg.read_bytes()).hexdigest() != PREREG_HASH:
        raise ValueError("Low-cost preregistration differs from the expected SHA-256")
    if hashlib.sha256(original.SNAPSHOT.read_bytes()).hexdigest() != SNAPSHOT_HASH:
        raise ValueError("Snapshot differs from the preregistered SHA-256")
    hourly, rows = original.load_research_rows()
    trend.assert_before_holdout(hourly.ts)
    if hourly.ts.iloc[0] != TRAIN_START or hourly.ts.iloc[-1] + original.HOUR != SNAPSHOT_END:
        raise ValueError("Unexpected snapshot boundaries")
    return hourly, rows


def exchange_cost(exit_ratio):
    raw_notional = NOTIONAL_USD * (1 + exit_ratio)
    return raw_notional * FEE_BPS / 10_000, raw_notional * SLIPPAGE_BPS / 10_000


def closed_trade(window, strategy, signal_at, entered_at, exited_at, entry, exit_, reason, cost_fn):
    ratio = exit_ / entry
    gross = NOTIONAL_USD * (ratio - 1)
    fee, slippage = cost_fn(ratio)
    cost = fee + slippage
    return dict(zip(TRADE_COLUMNS, (
        window, strategy, signal_at, entered_at, exited_at, entry, exit_,
        gross, fee, slippage, cost, gross - cost, reason,
    ), strict=True))


def hourly_drawdown(trades, opens, cost_fn):
    """Apply the comparison's hourly marking rule with the actual fill as the last mark."""
    realized = peak = drawdown = 0.0
    for trade in trades:
        first, last = trade["entered_at"], trade["exited_at"]
        start_index, end_index = opens.index.searchsorted([first, last])
        for price in opens.iloc[start_index:end_index]:
            ratio = price / trade["entry_usd"]
            equity = realized + NOTIONAL_USD * (ratio - 1) - sum(cost_fn(ratio))
            peak = max(peak, equity)
            drawdown = max(drawdown, peak - equity)
        realized += trade["net_usd"]
        peak = max(peak, realized)
        drawdown = max(drawdown, peak - realized)
    return drawdown


def decision(window, variant, at, state, action, reason, **inputs):
    values = {key: None if pd.isna(value) else float(value) for key, value in inputs.items()}
    return dict(zip(DECISION_COLUMNS, (
        window, variant, at, json.dumps(values, allow_nan=False), state, action, reason,
    ), strict=True))


def trend_target(variant, state, close, sma):
    if pd.isna(close):
        return state, "missing_bar"
    if pd.isna(sma):
        return state, "insufficient_history"
    if variant == "trend200":
        return ("LONG", "above_sma200") if close > sma else ("CASH", "at_or_below_sma200")
    if close > 1.05 * sma:
        return "LONG", "above_band"
    if close < 0.95 * sma:
        return "CASH", "below_band"
    return state, "inside_band_hold"


def trend_trades(window, variant, days, opens, cost_fn):
    final_at = opens.index.max()
    position = None
    trades, decisions = [], []

    def close_position(at, reason):
        signal_at, entered_at = position
        trades.append(closed_trade(
            window, variant, signal_at, entered_at, at, opens.at[entered_at], opens.at[at], reason, cost_fn,
        ))

    for date, close, sma in days.itertuples():
        at = date + trend.DAILY_CLOSE_OFFSET
        if position is not None and final_at <= at:
            close_position(final_at, "forced_window_close")
            position = None

        state = "LONG" if position is not None else "CASH"
        target, reason = trend_target(variant, state, close, sma)
        action = "hold_long" if position is not None else "stay_cash"
        if target != state:
            execute_at = trend.execution_at(opens, at)
            if execute_at is None:
                reason = "execution_bar_missing"
            elif position is None:
                position = at, execute_at
                action = "enter"
            else:
                close_position(execute_at, reason)
                position = None
                action = "exit"
        decisions.append(decision(window, variant, at, state, action, reason, close=close, sma200=sma))

    if position is not None:
        close_position(final_at, "forced_window_close")
    return trades, decisions


def momentum_trades(window, rows, log_forecasts, cost_fn):
    variant = "momentum12h_hurdle"
    trades, decisions = [], []
    if not np.isfinite(log_forecasts).all():
        raise ValueError(f"Nonfinite momentum forecast in {window}")
    returns = np.expm1(log_forecasts)
    for row, forecast in zip(rows.itertuples(index=False), returns, strict=True):
        state = "CASH"
        if trades and trades[-1]["entered_at"] <= row.known_at < trades[-1]["exited_at"]:
            state = "LONG"
        action = "hold_long" if state == "LONG" else "stay_cash"
        if forecast <= HURDLE:
            reason = "below_hurdle"
        elif trades and row.entry_at < trades[-1]["exited_at"]:
            reason = "overlapping_position"
        else:
            action, reason = "enter", "above_hurdle"
            trades.append(closed_trade(
                window, variant, row.known_at, row.entry_at, row.exit_at,
                row.entry, row.exit, "scheduled_exit", cost_fn,
            ))
        decisions.append(decision(
            window, variant, row.known_at, state, action, reason, forecast_bps=forecast * 10_000,
        ))
    return trades, decisions


def ar3_trades(window, start, end, bars, log_forecasts, cost_fn):
    variant = "ar3_hurdle"
    trades, decisions = [], []
    slots = pd.date_range(start.ceil(ar3.FREQUENCY), end, freq=ar3.FREQUENCY, inclusive="left")
    rows = bars[["open", "close"]].assign(forecast=log_forecasts).reindex(slots)
    if np.isinf(rows.forecast).any():
        raise ValueError(f"Nonfinite AR(3) forecast in {window}")
    for at, entry, exit_, log_forecast in rows.itertuples():
        exit_at = at + ar3.BAR_LENGTH
        forecast = math.expm1(log_forecast)
        action = "stay_cash"
        if pd.isna(exit_):
            reason = "missing_bar"
        elif exit_at >= end:
            reason = "window_end"
        elif pd.isna(forecast):
            reason = "insufficient_history"
        elif forecast <= HURDLE:
            reason = "below_hurdle"
        else:
            action, reason = "enter", "above_hurdle"
            trades.append(closed_trade(
                window, variant, at, at, exit_at, entry, exit_, "scheduled_exit", cost_fn,
            ))
        decisions.append(decision(
            window, variant, at, "CASH", action, reason, forecast_bps=forecast * 10_000,
        ))
    return trades, decisions


def buy_and_hold(window, opens, cost_fn):
    if opens.empty:
        return []
    entered_at, exited_at = opens.index[0], opens.index[-1]
    return [closed_trade(
        window, "buy_and_hold", entered_at, entered_at, exited_at,
        opens.iloc[0], opens.iloc[-1], "forced_window_close", cost_fn,
    )]


def summarize(window, strategy, trades, opens, start, end, cost_fn):
    totals = {field: math.fsum(trade[field] for trade in trades) for field in PNL_FIELDS}
    gross, net = totals["gross_usd"], totals["net_usd"]
    drawdown = hourly_drawdown(trades, opens, cost_fn)
    hours = (end - start) / original.HOUR
    held_hours = sum((trade["exited_at"] - trade["entered_at"]) / original.HOUR for trade in trades)
    return {
        "window": window,
        "strategy": strategy,
        "trades": len(trades),
        **totals,
        "cost_pct_of_abs_gross": 100 * totals["cost_usd"] / abs(gross) if gross else None,
        "max_drawdown_usd": drawdown,
        "net_to_drawdown": net / drawdown if drawdown else (math.inf if net > 0 else 0.0),
        "exposure_pct_hours": 100 * held_hours / hours,
        "trades_per_year": len(trades) * (365.25 * 24) / hours,
        "failed_gates": "",
        "passes": None,
    }


def failed_gates(stats, benchmark):
    if stats["strategy"] in VARIANTS[:2]:
        return trend.failed_gates(stats, benchmark)
    return ar3.failed_gates(stats, benchmark)


def backtest(hourly, rows, cost_fn):
    trend.assert_before_holdout(hourly.ts)
    daily = trend.daily_closes(hourly)
    ar_bars = ar3.build_bars(hourly)
    model = ar3.fit_model(ar_bars, *trend.WINDOWS["train"])
    ar_forecasts = ar_bars[ar3.LAGS].to_numpy() @ np.array(
        [model["coefficients"][lag] for lag in ar3.LAGS]
    ) + model["intercept"]
    momentum = np.log(hourly.close).diff(original.HOLD_HOURS)
    all_opens = hourly.set_index("ts").open
    daily_at = daily.index + trend.DAILY_CLOSE_OFFSET
    summaries, decisions, trades = [], [], []
    for window, (start, end) in trend.WINDOWS.items():
        opens = all_opens.loc[(all_opens.index >= start) & (all_opens.index < end)]
        days = daily.loc[(daily_at >= start) & (daily_at < end)]
        eligible = chronological_rows(rows, start, end)
        ledgers = {"cash": [], "buy_and_hold": buy_and_hold(window, opens, cost_fn)}
        for variant in VARIANTS[:2]:
            ledgers[variant], log = trend_trades(window, variant, days, opens, cost_fn)
            decisions.extend(log)
        ledgers["momentum12h_hurdle"], log = momentum_trades(
            window, eligible, momentum.loc[eligible.index].to_numpy(), cost_fn,
        )
        decisions.extend(log)
        ledgers["ar3_hurdle"], log = ar3_trades(window, start, end, ar_bars, ar_forecasts, cost_fn)
        decisions.extend(log)

        window_summary = {
            strategy: summarize(window, strategy, ledger, opens, start, end, cost_fn)
            for strategy, ledger in ledgers.items()
        }
        if window != "train":
            for variant in VARIANTS:
                stats = window_summary[variant]
                failed = failed_gates(stats, window_summary["buy_and_hold"])
                stats.update(failed_gates=", ".join(failed), passes=not failed)
        summaries.extend(window_summary.values())
        trades.extend(trade for ledger in ledgers.values() for trade in ledger)
    return pd.DataFrame(summaries), decisions, trades, model


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, help="Create a new directory for the report files")
    args = parser.parse_args()
    run_at = pd.Timestamp.now(tz="UTC")
    if args.output_dir is None:
        output = Path(tempfile.mkdtemp(prefix="btc-lowcost-"))
    else:
        output = args.output_dir
        output.mkdir()

    hourly, rows = load_snapshot()
    print("Reserved future holdout was not accessed.")
    summary, decisions, trades, model = backtest(hourly, rows, exchange_cost)
    summary.to_csv(output / "summary.csv", index=False)
    pd.DataFrame(decisions, columns=DECISION_COLUMNS).to_csv(output / "decisions.csv", index=False)
    pd.DataFrame(trades, columns=TRADE_COLUMNS).to_csv(output / "trade_ledger.csv", index=False)

    screened = summary.loc[summary.passes.notna()]
    passes = screened.groupby("strategy", sort=False).passes.all().to_dict()
    cash_counts = {window: {variant: Counter() for variant in VARIANTS} for window in trend.WINDOWS}
    for row in decisions:
        if row["action"] == "stay_cash":
            cash_counts[row["window"]][row["variant"]][row["reason"]] += 1
    manifest = {
        "snapshot_sha256": SNAPSHOT_HASH,
        "preregistration_sha256": PREREG_HASH,
        "window_bounds": {
            name: {"start_inclusive": start.isoformat(), "end_exclusive": end.isoformat()}
            for name, (start, end) in {
                **trend.WINDOWS, "future_holdout": (SNAPSHOT_END, trend.HOLDOUT_END),
            }.items()
        },
        "max_bar_timestamp_read": hourly.ts.max().isoformat(),
        "bars_read": len(hourly),
        "run_at_utc": run_at.isoformat(),
        "notional_usd": NOTIONAL_USD,
        "fee_bps_per_side": FEE_BPS,
        "slippage_bps_per_side": SLIPPAGE_BPS,
        "forecast_hurdle_bps": HURDLE * 10_000,
        "ar3_model": model,
        "cash_decision_reason_counts": cash_counts,
        "passes_both_windows": passes,
    }
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2, allow_nan=False) + "\n")
    columns = [
        "window", "strategy", "trades", "gross_usd", "cost_usd", "net_usd",
        "max_drawdown_usd", "net_to_drawdown", "exposure_pct_hours",
    ]
    print(summary[columns].to_string(index=False, float_format=lambda value: f"{value:.4f}"))
    print("\nGates (train is informational, historical test was previously viewed)")
    for variant in VARIANTS:
        print(f"  {variant}")
        for row in screened.loc[screened.strategy.eq(variant)].itertuples(index=False):
            print(f"    {row.window}: {'PASS' if row.passes else 'FAIL — ' + row.failed_gates}")
    print(f"Pre-registered passes: {sum(passes.values())}/{len(VARIANTS)}")
    print(f"Reports: {output.resolve()}")


if __name__ == "__main__":
    main()
