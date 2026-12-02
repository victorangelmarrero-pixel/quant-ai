"""Inspectable historical BTC experiment. Reads a frozen snapshot and prints JSON."""

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

from quant_ai.phase7.profiles import CRYPTO

ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT = ROOT / "data/snapshots/coinbase-phase6d/ohlcv/id-636f696e62617365/id-4254432f555344/1h.parquet"
SYMBOL = "BTC/USD"
HOUR = pd.Timedelta(hours=1)
ENTRY_OFFSET = 2
HOLD_HOURS = 12
EXIT_OFFSET = ENTRY_OFFSET + HOLD_HOURS
NOTIONAL_USD = 15
COST = CRYPTO.asset_costs(SYMBOL)
THRESHOLD = COST.round_trip_fraction(NOTIONAL_USD)


def load_research_rows():
    bars = pd.read_parquet(SNAPSHOT)
    if (
        not bars.ts.is_monotonic_increasing
        or bars.ts.duplicated().any()
        or not bars.venue.eq("coinbase").all()
        or not bars.symbol.eq(SYMBOL).all()
        or not bars.timeframe.eq("1h").all()
        or not bars.data_class.isin(("historical", "realtime")).all()
        or not np.isfinite(bars[["open", "close", "volume"]]).all().all()
        or not bars[["open", "close"]].gt(0).all().all()
        or not bars.volume.ge(0).all()
    ):
        raise ValueError("Unexpected snapshot identity, prices, volume or timestamps")

    blocks = bars.ts.diff().ne(HOUR).cumsum()
    close = np.log(bars.close)
    volume = np.log1p(bars.volume)
    returns = close.groupby(blocks).diff()
    rows = pd.DataFrame(
        {
            "known_at": bars.ts + HOUR,
            "return_6h": close.groupby(blocks).diff(6),
            "return_24h": close.groupby(blocks).diff(24),
            "volatility_24h": returns.rolling(24).std(),
            "volume_vs_24h": volume - volume.rolling(24).mean(),
            "entry_at": bars.ts.shift(-ENTRY_OFFSET),
            "exit_at": bars.ts.shift(-EXIT_OFFSET),
            "entry": bars.open.shift(-ENTRY_OFFSET),
            "exit": bars.open.shift(-EXIT_OFFSET),
        }
    )
    contiguous = blocks.eq(blocks.shift(24)) & blocks.eq(blocks.shift(-EXIT_OFFSET))
    return bars, rows.loc[contiguous].assign(log_return=np.log(rows.exit / rows.entry))


FEATURES = ["return_6h", "return_24h", "volatility_24h", "volume_vs_24h"]


def evaluate(window, prediction, *, allow_shorts, include_trades=False):
    trades = []
    next_entry = window.entry_at.iloc[0]
    for row, expected_log in zip(window.itertuples(index=False), prediction, strict=True):
        expected = float(np.expm1(expected_log))
        side = 1 if expected > THRESHOLD else -1 if allow_shorts and expected < -THRESHOLD else 0
        if not side or row.entry_at < next_entry:
            continue
        exit_ratio = row.exit / row.entry
        gross = NOTIONAL_USD * side * (exit_ratio - 1)
        cost = NOTIONAL_USD * COST.round_trip_fraction(NOTIONAL_USD, side, exit_ratio)
        trades.append(
            {
                "signal_at": row.known_at.isoformat(),
                "entered_at": row.entry_at.isoformat(),
                "exited_at": row.exit_at.isoformat(),
                "side": "LONG" if side > 0 else "SHORT",
                "predicted_return_bps": round(expected * 10_000, 2),
                "entry_usd": row.entry,
                "exit_usd": row.exit,
                "gross_usd": gross,
                "modeled_cost_usd": cost,
                "net_usd": gross - cost,
            }
        )
        next_entry = row.exit_at

    return {
        "trades": len(trades),
        "shorts": sum(trade["side"] == "SHORT" for trade in trades),
        "gross_usd": round(sum(trade["gross_usd"] for trade in trades), 4),
        "modeled_cost_usd": round(sum(trade["modeled_cost_usd"] for trade in trades), 4),
        "net_usd": round(sum(trade["net_usd"] for trade in trades), 4),
        "ledger": trades if include_trades else trades[-3:],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ledger", action="store_true", help="Include all simulated trades in JSON")
    args = parser.parse_args()
    bars, rows = load_research_rows()
    start_validation = bars.ts.iloc[len(bars) * 3 // 5]
    start_test = bars.ts.iloc[len(bars) * 4 // 5]
    train = rows.loc[rows.exit_at < start_validation]
    validation = rows.loc[(rows.known_at >= start_validation) & (rows.exit_at < start_test)]
    test = rows.loc[rows.known_at >= start_test]

    average, scale = train[FEATURES].mean(), train[FEATURES].std()
    train_x = (train[FEATURES] - average) / scale
    target_average = train.log_return.mean()
    coefficients = np.linalg.lstsq(train_x, train.log_return - target_average, rcond=None)[0]

    results = {}
    for name, window in (("validation", validation), ("test", test)):
        prediction = ((window[FEATURES] - average) / scale).to_numpy() @ coefficients + target_average
        actual = window.log_return.to_numpy()
        results[name] = {
            "samples": len(window),
            "first_signal_at": window.known_at.iloc[0].isoformat(),
            "last_exit_at": window.exit_at.iloc[-1].isoformat(),
            "rmse_log_bps": round(float(np.sqrt(np.mean((actual - prediction) ** 2)) * 10_000), 3),
            "zero_forecast_rmse_log_bps": round(float(np.sqrt(np.mean(actual**2)) * 10_000), 3),
            "prediction_range_bps": [
                round(float(np.expm1(prediction.min()) * 10_000), 2),
                round(float(np.expm1(prediction.max()) * 10_000), 2),
            ],
            "cash_baseline_usd": 0,
            "spot_long_only": evaluate(window, prediction, allow_shorts=False, include_trades=args.ledger),
            "directional_hypothesis": evaluate(
                window, prediction, allow_shorts=True, include_trades=args.ledger
            ),
        }

    report = {
        "symbol": SYMBOL,
        "source": str(SNAPSHOT),
        "sha256": hashlib.sha256(SNAPSHOT.read_bytes()).hexdigest(),
        "bars": len(bars),
        "bars_with_close_open_ratio_outside_half_to_double": int(
            (~(bars.close / bars.open).between(0.5, 2)).sum()
        ),
        "excluded_rows_warmup_gaps_or_missing_exit": len(bars) - len(rows),
        "train_samples": len(train),
        "model": "OLS, fit only on first chronological block; standardized coefficients",
        "intercept": target_average,
        "coefficients": dict(zip(FEATURES, coefficients.tolist(), strict=True)),
        "entry": "hourly open 1h after decision; one position per simulation",
        "hold_hours": HOLD_HOURS,
        "trade_notional_usd": NOTIONAL_USD,
        "round_trip_threshold_bps": round(THRESHOLD * 10_000, 4),
        "limits": "Exploratory on an existing snapshot. Costs use Phase 7 indicative spot assumptions. "
        "Short uses spot price as a directional proxy, without funding, margin or borrow.",
        "results": results,
    }
    print(json.dumps(report, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
