"""Read-only CLI for local cached research."""

import argparse
import json
import os
from dataclasses import asdict
from pathlib import Path

import pandas as pd
from pydantic import ValidationError

from quant_ai.backtest import HISTORICAL, NO_CLAIM, SYNTHETIC
from quant_ai.backtest.anomaly_validation import validate_anomalies
from quant_ai.backtest.engine import MarketSeries, run_backtest
from quant_ai.backtest.metrics import summarize
from quant_ai.backtest.smallaccount import small_account_study
from quant_ai.backtest.validation import validate_strategy
from quant_ai.config import CapitalConfig
from quant_ai.data.models import DataClass, Timeframe, load_watchlist
from quant_ai.data.store import MarketStore
from quant_ai.strategies import default_strategies


def _load(store, item, timeframe, as_of):
    bars = store.read(item.provider, item.symbol, timeframe, end=as_of, relabel=False)
    daily = None
    if item.asset_class.is_us_session and timeframe is not Timeframe.D1:
        if len(bars):
            dates = bars["ts"].dt.tz_convert("America/New_York").dt.normalize()
            daily = store.read(
                item.provider,
                item.symbol,
                Timeframe.D1,
                start=dates.iloc[0].to_pydatetime(),
                end=as_of,
                relabel=False,
            )
    return MarketSeries(item.symbol, item.asset_class, timeframe, bars, daily).snapshot(as_of)


def _synthetic(market):
    return any(
        frame is not None and "data_class" in frame and frame["data_class"].eq(DataClass.SIMULATED).any()
        for frame in (market.bars, market.daily_actions)
    )


def _brief(command, report):
    print(report["label"])
    print(f"survivorship_bias: {report['survivorship_bias']}")
    claim = report["claim"]
    print(claim["verdict"] if isinstance(claim, dict) else claim)
    if isinstance(claim, dict):
        for reason in claim["failed_gates"]:
            print(f"  {reason}")
    print(f"{'Series':<18} {'Bars':>6}  {'First open (UTC)':<25} Last close (UTC)")
    data = report["data"]
    lines = data if isinstance(data, list) else [dict(symbol=name, **row) for name, row in data.items()]
    for row in lines:
        name = row["symbol"] + (f" {row['timeframe']}" if "timeframe" in row else "")
        print(f"{name:<18} {row['bars']:>6}  {str(row['start']):<25} {row['end']}")
    if command == "anomalies":
        rows = report["hypotheses"]
        supported = [row for row in rows if row["verdict"] == "candidate evidence"]
        print(f"{len(rows)} hypotheses · {len(supported)} candidates · {len(report['artefacts'])} artefacts")
        small = sum(row["n_independent"] < report["min_events"] for row in rows)
        if small or not rows:
            print(f"Insufficient sample for {small} hypotheses (minimum {report['min_events']} events).")
        if not rows:
            print("No series met the replay quality gate.")
        print(f"{'Detector':<24} {'Symbol':<14} {'Horizon':>7} {'N':>5} {'BH p':>9}")
        for row in supported:
            print(
                f"{row['detector']:<24} {row['symbol']:<14} {row['horizon']:>7} "
                f"{row['n_independent']:>5} {row['bh_adjusted']:>9.4f}"
            )
        return
    if command == "smallaccount":
        print(
            f"{'Capital':>8} {'Position':>10} {'Net USD':>10} {'Drawdown':>10} {'Taken':>6} {'Rejected':>8}"
        )
        for row in report["rows"]:
            position = row["position_usd"] or "cash"
            print(
                f"{row['account_usd']:>8.0f} {position:>10} {row['net_profit_usd']:>10.2f} "
                f"{row['max_drawdown']:>10.2%} {row['trades_taken']:>6} {row['trades_rejected']:>8}"
            )
        if any(r.get("insufficient_sample") for r in report["rows"]):
            print("Insufficient sample in one or more simulations. Treat outcomes as descriptive.")
        return
    print(f"{'Window':<14} {'Trades':>6} {'Net USD':>10} {'Drawdown':>10}  Sample")
    metrics = (
        {"replay": report["metrics"]}
        if command == "run"
        else {name: report.get(name, {}).get("metrics") for name in ("train", "validation", "test")}
    )
    for name, row in metrics.items():
        if row is None:
            print(f"{name:<14} {'—':>6} {'—':>10} {'—':>10}  Insufficient sample")
            continue
        sample = "Insufficient sample" if row["insufficient_sample"] else "Meets minimum counts"
        print(
            f"{name:<14} {row['trade_count']:>6} {row['net_profit_usd']:>10.2f} "
            f"{row['max_drawdown']:>10.2%}  {sample}"
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("run", "validate", "anomalies", "smallaccount"))
    parser.add_argument("--symbols", nargs="+", help="space- or comma-separated watchlist symbols")
    parser.add_argument("--timeframe", choices=[*(tf.value for tf in Timeframe), "all"], default="1d")
    strategies = {s.name: s for s in default_strategies()}
    parser.add_argument("--strategy", choices=list(strategies), default="trend_following")
    parser.add_argument("--capital", type=float, default=100)
    parser.add_argument("--position-usd", type=float)
    parser.add_argument("--as-of", help="ISO 8601 cutoff. Dates or timestamps without offsets use UTC.")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--data-dir", type=Path, default=Path(os.getenv("QUANT_AI_DATA_DIR", "./data")))
    parser.add_argument("--watchlist", type=Path, default=Path("config/watchlist.toml"))
    args = parser.parse_args()
    try:
        as_of = pd.to_datetime(args.as_of, utc=True) if args.as_of else None
        if as_of is not None and pd.isna(as_of):
            raise ValueError("invalid cutoff")
        items = {item.symbol: item for item in load_watchlist(args.watchlist)}
        symbols = (
            sorted({s.strip().upper() for group in args.symbols for s in group.split(",") if s.strip()})
            if args.symbols
            else sorted(items)
        )
        if not symbols or any(symbol not in items for symbol in symbols):
            raise ValueError("symbols must be present in the current watchlist")
        if args.timeframe == "all" and args.command != "anomalies":
            raise ValueError("--timeframe all is available for anomalies")
        timeframe = None if args.timeframe == "all" else Timeframe(args.timeframe)
        if (
            timeframe is not None
            and args.symbols
            and any(timeframe not in items[s].timeframes for s in symbols)
        ):
            raise ValueError("the selected timeframe must be listed for each requested symbol")
        store = MarketStore(args.data_dir, read_only=True)
        markets = [
            _load(store, items[symbol], tf, as_of)
            for symbol in symbols
            for tf in items[symbol].timeframes
            if timeframe is None or tf == timeframe
        ]
        if not markets:
            raise ValueError("no watchlist series on the selected timeframe")
        spy = (
            _load(store, items["SPY"], timeframe, as_of)
            if args.command == "validate" and "SPY" in items and timeframe in items["SPY"].timeframes
            else None
        )
        label = SYNTHETIC if any(_synthetic(m) for m in markets + ([spy] if spy else [])) else HISTORICAL
        capital = CapitalConfig(starting_capital_usd=args.capital)
        strategy = strategies[args.strategy]
        options = {"label": label, "position_usd": args.position_usd}
        if args.command == "anomalies":
            report = validate_anomalies(
                markets, label=label, position_usd=args.position_usd if args.position_usd is not None else 15
            )
        elif args.command == "validate":
            report = validate_strategy(markets, strategy, capital=capital, spy=spy, **options)
        elif args.command == "smallaccount":
            if args.capital not in capital.account_sizes_usd:
                capital = CapitalConfig(
                    starting_capital_usd=args.capital,
                    account_sizes_usd=(*capital.account_sizes_usd, args.capital),
                )
            report = small_account_study(markets, strategy, capital=capital, **options)
        else:
            result = run_backtest(markets, strategy, capital=capital, **options)
            report = asdict(result)
            report["rejections"] = dict(result.rejections)
            report.update(claim=NO_CLAIM, data=report.pop("span"), metrics=summarize(result))
        if args.json:
            print(json.dumps(report, default=str, allow_nan=False))
        else:
            _brief(args.command, report)
    except (ValueError, OSError, ValidationError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
