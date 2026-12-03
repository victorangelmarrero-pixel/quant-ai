"""Read cache status or acquire historical market data."""

from __future__ import annotations

import argparse
import json
import sys
from contextlib import ExitStack
from datetime import UTC, date, datetime

from quant_ai.config import load_settings
from quant_ai.data.acquire import (
    LICENSE_NOTES,
    DiskBudget,
    RequestMeter,
    acquire,
    coverage,
    create_plan,
    plan_summary,
)
from quant_ai.data.models import Timeframe, load_watchlist
from quant_ai.data.providers.alpaca import AlpacaProvider
from quant_ai.data.providers.base import ProviderError
from quant_ai.data.providers.ccxt_provider import CcxtProvider
from quant_ai.data.providers.coinbase import DEFAULT_WORKERS, MAX_RATE, CoinbaseProvider
from quant_ai.data.providers.yahoo import YahooProvider
from quant_ai.data.service import DataService
from quant_ai.data.store import MarketStore


def _acquire_command(args, settings, now):
    items = [item for item in load_watchlist(args.universe) if args.symbol in (None, item.symbol)]
    plan = create_plan(items, tier=args.tier, start=args.start, now=now)
    if args.timeframe:
        plan = [entry for entry in plan if entry.tf is args.timeframe]
    meter = RequestMeter(args.max_requests)
    budget = DiskBudget(settings.data_dir, args.budget_gb)
    print("HISTORICAL acquisition")
    for provider in dict.fromkeys(entry.item.provider for entry in plan):
        print(LICENSE_NOTES[provider])
    summary = plan_summary(plan)
    print(
        json.dumps(
            {
                "estimate": summary,
                "as_of": now.isoformat(),
                "notes": "Calendar ceiling at 40 bytes per row. Excludes retries and temporary rewrites.",
                "max_requests": meter.maximum,
                "hard_stop_bytes": budget.hard_cap,
            },
            sort_keys=True,
        )
    )
    if args.dry_run:
        return 0
    with ExitStack() as resources:
        configured = {}
        for provider in dict.fromkeys(entry.item.provider for entry in plan):
            if provider == "yahoo":
                configured[provider] = YahooProvider()
            elif provider == "coinbase":
                configured[provider] = _coinbase_provider(args, settings.data, resources)
        outcome = acquire(
            settings.data_dir,
            plan,
            configured,
            meter,
            budget_gb=args.budget_gb,
            resume=args.resume,
            config=settings.data,
        )
    print(json.dumps(outcome, sort_keys=True))
    return {"complete": 0, "interrupted": 130}.get(outcome["status"], 1)


def _coinbase_provider(args, config, resources):
    rate = args.coinbase_rate if args.coinbase_rate is not None else 1 / config.min_interval_s["coinbase"]
    provider = CoinbaseProvider(
        requests_per_second=rate,
        workers=args.coinbase_workers,
        attempts=config.max_attempts,
        backoff_seconds=config.backoff_seconds,
    )
    resources.callback(provider.close)
    return provider


def _coverage_command(root):
    print("HISTORICAL acquisition coverage")
    print(
        f"{'Provider':<10} {'Symbol':<10} {'Bar':<4} {'Rows':>10} {'Bytes':>12} {'Missing':>10} "
        f"{'Requests':>9} {'Status':<9} First / last UTC"
    )
    for _, row in coverage(root):
        print(
            f"{row['provider']:<10} {row['symbol']:<10} {row['timeframe']:<4} {row['rows']:>10,} "
            f"{row['bytes']:>12,} {row['gaps']['missing_bars']:>10,} {row['request_count']:>9,} "
            f"{row['status']:<9} {row['first_timestamp'] or '-'} / {row['last_timestamp'] or '-'}"
        )
    return 0


def _external_command(argv: list[str]) -> int:
    from quant_ai.data import external

    parser = argparse.ArgumentParser(prog="quant_ai.data external")
    commands = parser.add_subparsers(dest="action", required=True)
    refresh_parser = commands.add_parser("refresh")
    refresh_parser.add_argument("--dataset", choices=external.DATASETS)
    refresh_parser.add_argument("--force", action="store_true")
    commands.add_parser("status")
    args = parser.parse_args(argv)
    ok = True
    try:
        if args.action == "refresh":
            names = [args.dataset] if args.dataset else external.DATASETS
            for name in names:
                if not external.refresh(name, root=external.DEFAULT_ROOT, force=args.force):
                    ok = False
        print(json.dumps(external.health(root=external.DEFAULT_ROOT), indent=2, default=str))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["external"]:
        return _external_command(argv[1:])
    parser = argparse.ArgumentParser(
        prog="quant_ai.data", epilog="Run quant_ai.data external --help for OpenBB cache commands."
    )
    parser.add_argument("command", choices=["update", "status", "acquire", "coverage"])
    parser.add_argument("--watchlist", default="config/watchlist.toml")
    parser.add_argument("--universe", default="config/universe.toml")
    parser.add_argument("--symbol")
    parser.add_argument("--timeframe", type=Timeframe, help="only this timeframe, e.g. 1d")
    parser.add_argument("--days", type=int)
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--tier", choices=["0", "1", "all"], default="all")
    parser.add_argument("--budget-gb", type=float, default=2)
    parser.add_argument("--max-requests", type=int)
    parser.add_argument("--start", type=date.fromisoformat)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--allow-alpaca", action="store_true")
    parser.add_argument("--coinbase-rate", type=float, help="total requests per second (default 5, max 8)")
    parser.add_argument("--coinbase-workers", type=int, choices=range(1, 9), default=DEFAULT_WORKERS)
    args = parser.parse_args(argv)
    if args.coinbase_rate is not None and not 0 < args.coinbase_rate <= MAX_RATE:
        parser.error(f"--coinbase-rate must be above zero and at most {MAX_RATE}")
    try:
        settings = load_settings()
        if args.command == "acquire":
            return _acquire_command(args, settings, datetime.now(UTC))
        if args.command == "coverage":
            return _coverage_command(settings.data_dir)
        if args.dry_run or args.resume:
            parser.error("--dry-run and --resume apply to acquire")
        if args.command == "status":
            store = MarketStore(settings.data_dir)
            print(
                store.sql(
                    "SELECT venue, symbol, timeframe, max(fetched_at) last, "
                    "arg_max(status, fetched_at) status, arg_max(total_rows, fetched_at) rows "
                    "FROM fetch_log GROUP BY ALL ORDER BY 1,2,3"
                ).to_string(index=False)
            )
            return 0
        items = [i for i in load_watchlist(args.watchlist) if args.symbol in (None, i.symbol)]
        with ExitStack() as resources:
            providers = {"yahoo": YahooProvider(), "ccxt:kraken": CcxtProvider("kraken")}
            if any(item.provider == "coinbase" for item in items):
                providers["coinbase"] = _coinbase_provider(args, settings.data, resources)
            if any(item.provider == "alpaca" for item in items):
                providers["alpaca"] = AlpacaProvider(
                    enabled=settings.data.alpaca_data_enabled,
                    allowed=args.allow_alpaca,
                )
            service = DataService(MarketStore(settings.data_dir), providers, settings.data)
            for item in items:
                for tf in item.timeframes:
                    if args.timeframe and tf is not args.timeframe:
                        continue
                    result = service.update(item, tf, lookback_days=args.days, force=args.force)
                    print(
                        f"{item.symbol:8} {tf.value:4} {result.status:13} new={result.new_rows:<5} "
                        f"rej={result.rejected_rows:<3} total={result.total_rows:<5} {result.message}"
                    )
        return 0
    except (OSError, ValueError, ProviderError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())
