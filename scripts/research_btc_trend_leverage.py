"""Run the preregistered BTC/USD trend leverage study on the frozen snapshot."""

import argparse
import hashlib
import json
import math
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd
import research_btc_lowcost as lowcost
import research_btc_trend as trend

PREREG_HASH = "6f89be8745265bd7b46b1af70af987c988e599ff011c3e8c31e0ff9283d2b8bb"
RULES = ("trend200", "trend200_band5")
LEVERAGES = (1, 2, 3)
PERIODS = {**trend.WINDOWS, "full_history": (trend.TRAIN_START, trend.SNAPSHOT_END)}
GATE_PERIODS = ("validation", "historical_test")
MARGIN_USD = 15
MAINTENANCE_RATE = 0.005
FINANCING_RATE = 0.10
HOURS_PER_YEAR = 365 * 24
TRADE_COLUMNS = [
    "rule", "leverage", "period", "signal_at", "entered_at", "exited_at", "entry_usd",
    "exit_usd", "notional_usd", "gross_usd", "fee_slippage_usd", "financing_usd",
    "net_usd", "exit_reason",
]


def load_snapshot():
    prereg = Path(__file__).resolve().parents[1] / "docs/btc_trend_leverage_preregistration.md"
    if hashlib.sha256(prereg.read_bytes()).hexdigest() != PREREG_HASH:
        raise ValueError("Leverage preregistration differs from the expected SHA-256")
    hourly, _ = lowcost.load_snapshot()
    return hourly


def simulate(period, rule, leverage, bars, decisions):
    """Simulate in hourly order. Bars and decision timestamps are already windowed."""
    if bars.empty:
        return [], 0.0

    opens = bars.open
    final_at = opens.index[-1]
    notional = leverage * MARGIN_USD
    hourly_interest = (notional - MARGIN_USD) * FINANCING_RATE / HOURS_PER_YEAR
    side_rate = (lowcost.FEE_BPS + lowcost.SLIPPAGE_BPS) / 10_000

    trades = []
    realized = peak = drawdown = 0.0
    position = pending = None
    for at, open_, low in bars[["open", "low"]].itertuples(name=None):
        exit_reason = None
        if pending is not None and pending[0] == at:
            _, signal_at, target, reason = pending
            if target == "LONG":
                position = signal_at, at, open_
            else:
                exit_reason = reason
            pending = None

        if position is not None:
            signal_at, entered_at, entry = position
            financing = hourly_interest * ((at - entered_at) / lowcost.original.HOUR)
            if at == final_at and exit_reason is None:
                exit_reason = "forced_window_close"
            price = open_ if exit_reason is not None else low
            ratio = price / entry
            gross = notional * (ratio - 1)
            cost = leverage * sum(lowcost.exchange_cost(ratio))
            net = gross - cost - financing
            if exit_reason is None:
                marked_notional = notional * ratio
                equity = MARGIN_USD + gross - financing - marked_notional * side_rate
                if equity <= MAINTENANCE_RATE * marked_notional:
                    exit_reason = "liquidated"
                    net = -MARGIN_USD
                    pending = None

            marked_total = realized + net
            peak = max(peak, marked_total)
            drawdown = max(drawdown, peak - marked_total)
            if exit_reason is not None:
                trades.append(dict(zip(TRADE_COLUMNS, (
                    rule, leverage, period, signal_at, entered_at, at, entry, price,
                    notional, gross, cost, financing, net, exit_reason,
                ), strict=True)))
                realized = marked_total
                position = None

        if at in decisions.index:
            close, sma = decisions.loc[at]
            state = "CASH" if position is None else "LONG"
            target, reason = lowcost.trend_target(rule, state, close, sma)
            if target != state:
                execute_at = trend.execution_at(opens, at)
                if execute_at is not None:
                    pending = execute_at, at, target, reason

    return trades, drawdown


def exit_years(trades):
    by_year = {}
    for trade in trades:
        by_year.setdefault(trade["exited_at"].year, []).append(trade["net_usd"])
    return {year: (len(nets), math.fsum(nets)) for year, nets in by_year.items()}


def summarize(rule, leverage, period, trades, drawdown):
    totals = {
        field: math.fsum(trade[field] for trade in trades)
        for field in ("gross_usd", "fee_slippage_usd", "financing_usd", "net_usd")
    }
    gross = totals["gross_usd"]
    net = totals["net_usd"]
    cost = totals["fee_slippage_usd"] + totals["financing_usd"]
    count = len(trades)
    wins = math.fsum(trade["net_usd"] for trade in trades if trade["net_usd"] > 0)
    losses = -math.fsum(trade["net_usd"] for trade in trades if trade["net_usd"] < 0)
    years = exit_years(trades)
    return {
        "rule": rule,
        "leverage": leverage,
        "period": period,
        "trades": count,
        "liquidations": sum(trade["exit_reason"] == "liquidated" for trade in trades),
        **totals,
        "profit_factor": wins / losses if losses else (math.inf if wins else 0.0),
        "max_drawdown_usd": drawdown,
        "net_to_drawdown": net / drawdown if drawdown else (math.inf if net > 0 else 0.0),
        "avg_gross_per_trade": gross / count if count else 0.0,
        "avg_cost_per_trade": cost / count if count else 0.0,
        "cost_to_gross": cost / gross if gross else None,
        "fragile": cost > 0.5 * gross,
        "positive_years": sum(year_net > 0 for _, year_net in years.values()),
        "years_with_trades": len(years),
    }


def leverage_gates(summary):
    metrics = summary.set_index(["rule", "leverage", "period"])
    gates = []
    for rule in RULES:
        for leverage in LEVERAGES[1:]:
            failed = []
            for period in GATE_PERIODS:
                row = metrics.loc[(rule, leverage, period)]
                baseline = metrics.loc[(rule, 1, period)]
                checks = (
                    (row.liquidations == 0, "liquidations != 0"),
                    (row.max_drawdown_usd <= MARGIN_USD, "drawdown > $15"),
                    (row.net_usd > baseline.net_usd, "net <= 1x"),
                    (row.net_to_drawdown >= baseline.net_to_drawdown, "net/drawdown < 1x"),
                )
                failed.extend(f"{period}: {label}" for passes, label in checks if not passes)
            gates.append({
                "rule": rule, "leverage": leverage, "passes": not failed,
                "failed_gates": " | ".join(failed),
            })
    return pd.DataFrame(gates)


def backtest(hourly):
    trend.assert_before_holdout(hourly.ts)
    if not np.isfinite(hourly.low).all() or not hourly.low.gt(0).all():
        raise ValueError("Hourly lows must be finite and positive")
    daily = trend.daily_closes(hourly)
    daily.index += trend.DAILY_CLOSE_OFFSET
    all_bars = hourly.set_index("ts")

    summary, yearly, ledger = [], [], []
    for period, (start, end) in PERIODS.items():
        bars = all_bars.loc[(all_bars.index >= start) & (all_bars.index < end)]
        decisions = daily.loc[(daily.index >= start) & (daily.index < end)]
        for rule in RULES:
            for leverage in LEVERAGES:
                trades, drawdown = simulate(period, rule, leverage, bars, decisions)
                ledger.extend(trades)
                summary.append(summarize(rule, leverage, period, trades, drawdown))
                if period == "full_history":
                    years = exit_years(trades)
                    for year in range(start.year, (end - pd.Timedelta(nanoseconds=1)).year + 1):
                        count, net = years.get(year, (0, 0.0))
                        yearly.append({
                            "rule": rule, "leverage": leverage, "year": year, "trades": count, "net_usd": net,
                        })
    summary = pd.DataFrame(summary)
    return summary, pd.DataFrame(yearly), pd.DataFrame(ledger, columns=TRADE_COLUMNS), leverage_gates(summary)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, help="Create a new directory for the report files")
    args = parser.parse_args()
    if args.output_dir is None:
        output = Path(tempfile.mkdtemp(prefix="btc-trend-lev-"))
    else:
        output = args.output_dir
        output.mkdir()

    run_at = pd.Timestamp.now(tz="UTC")
    hourly = load_snapshot()
    print("Reserved future holdout was not accessed.")
    summary, yearly, ledger, gates = backtest(hourly)
    for name, frame in (
        ("summary", summary), ("yearly", yearly), ("trade_ledger", ledger), ("gates", gates),
    ):
        frame.to_csv(output / f"{name}.csv", index=False)

    manifest = {
        "snapshot_sha256": trend.SNAPSHOT_HASH,
        "preregistration_sha256": PREREG_HASH,
        "lowcost_preregistration_sha256": lowcost.PREREG_HASH,
        "window_bounds": {
            period: {"start_inclusive": start.isoformat(), "end_exclusive": end.isoformat()}
            for period, (start, end) in PERIODS.items()
        },
        "future_holdout_start": trend.SNAPSHOT_END.isoformat(),
        "max_bar_timestamp_read": hourly.ts.max().isoformat(),
        "bars_read": len(hourly),
        "run_at_utc": run_at.isoformat(),
        "rules": RULES,
        "leverages": LEVERAGES,
        "margin_usd": MARGIN_USD,
        "fee_bps_per_side": lowcost.FEE_BPS,
        "slippage_bps_per_side": lowcost.SLIPPAGE_BPS,
        "annual_financing_rate": FINANCING_RATE,
        "hours_per_year": HOURS_PER_YEAR,
        "maintenance_margin_rate": MAINTENANCE_RATE,
        "liquidation_net_usd": -MARGIN_USD,
    }
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2, allow_nan=False) + "\n")

    def print_table(frame):
        print(frame.to_string(index=False, float_format=lambda value: f"{value:.4f}", na_rep="—"))

    print("\nSummary")
    print_table(summary)
    print("\nYearly (full history, by exit year)")
    year_table = yearly.pivot(index="year", columns=["rule", "leverage"], values=["trades", "net_usd"])
    year_table = year_table.swaplevel(0, 2, axis=1).swaplevel(0, 1, axis=1)
    year_table = year_table.reindex(
        columns=pd.MultiIndex.from_product([RULES, LEVERAGES, ["trades", "net_usd"]]),
    )
    print(year_table.to_string(float_format=lambda value: f"{value:.4f}"))
    print("\nGates")
    print_table(gates)
    for rule in RULES:
        passing = gates.loc[gates.rule.eq(rule) & gates.passes, "leverage"]
        preferred = ", ".join(f"{level}x" for level in passing) or "1x"
        print(f"Leverage preferred: {rule} {preferred}")
    print(f"Reports: {output.resolve()}")


if __name__ == "__main__":
    main()
