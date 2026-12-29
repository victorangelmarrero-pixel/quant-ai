"""Deterministic local paper worker and same-window comparison."""

import argparse
import hashlib
import json
import signal
import sys
import time
from contextlib import closing
from pathlib import Path
from threading import Event

import pandas as pd

from quant_ai.data.calendar import NY, session_bounds
from quant_ai.data.models import BAR_COLUMNS, Timeframe
from quant_ai.data.providers.base import ProviderError
from quant_ai.data.store import MarketStore
from quant_ai.phase7 import engine, equity_feed, equity_operations, feed, operations
from quant_ai.phase7.journal import DEFAULT_ROOT as OFFICIAL
from quant_ai.phase7.journal import Journal, digest
from quant_ai.phase7.profiles import (
    CATCH_UP_PATHS,
    CRYPTO,
    CRYPTO_1500,
    CRYPTO_MULTI,
    equity_paths,
    multi_paths,
)
from quant_ai.phase7.quotes import QUOTE_DIR, CoinbaseQuotes, CollectorRate, collect
from quant_ai.phase7.reconcile import reconcile
from quant_ai.phase7.robinhood import Robinhood
from quant_ai.research.coinbase_account import _spy_path
from quant_ai.research.snapshot import verify_snapshot

CRYPTO_PROFILES = {profile.name: profile for profile in (CRYPTO, CRYPTO_MULTI, CRYPTO_1500)}


def _report(root, feed, spy_snapshot, profile=CRYPTO):
    checkpoint = (root / "state.json").read_bytes()
    state = json.loads(checkpoint)
    start, end = engine.utc(state["start"]), engine.utc(state["as_of"])
    if profile.catch_up and state.get("market") != profile.name:
        raise ValueError(f"report requires a {profile.name} checkpoint")
    markets = engine.load_markets(feed, end, profile)
    if engine._prefix_id(markets, end) != state["input_sha256"]:
        raise ValueError("report feed differs from committed paper data")
    if verify_snapshot(spy_snapshot)["venue"] != "yahoo":
        raise ValueError("report requires a verified Yahoo SPY snapshot")
    spy_bars = MarketStore(spy_snapshot, read_only=True, initialize_catalog=False).read(
        "yahoo", "SPY", Timeframe.D1, columns=BAR_COLUMNS, relabel=False
    )
    clock = pd.date_range(start, end, freq="h")
    spy = _spy_path(spy_bars, clock)
    benchmarks = {
        "cash": {"net_return": 0.0},
        "SPY_total_return": {"net_return": float(spy.iloc[-1] / spy.iloc[0] - 1)}
        if spy is not None
        else {"status": "matched-period completed SPY prices unavailable"},
    }
    spot = {}
    for market in markets:
        closes = market.bars.set_index(market.bars.ts + engine.HOUR).close
        if start in closes and end in closes:
            spot[market.symbol] = float(closes.at[end] / closes.at[start] - 1)
            benchmarks[f"{market.symbol}_buy_and_hold"] = {"net_return": spot[market.symbol]}
    if len(spot) == len(markets):
        benchmarks["equal_weight_buy_and_hold"] = {"net_return": sum(spot.values()) / len(spot)}
    report = _report_summary(state, checkpoint, benchmarks) | {
        "benchmark_method": "SPY reinvests Yahoo daily dividends; crypto uses hourly closes, price-only",
    }
    if profile.catch_up:
        report.update(market=profile.name, late_hours=len(state["late_hours"]))
    return report


def _equity_report(root, directory):
    checkpoint = (root / "state.json").read_bytes()
    state = json.loads(checkpoint)
    if state.get("market") != "equity":
        raise ValueError("report requires an equity checkpoint")
    if state["journal"]["pending"] or digest(state["inputs"]) != state["input_sha256"]:
        raise ValueError("report requires a complete, intact equity checkpoint")
    start, end = engine.utc(state["start"]), engine.utc(state["as_of"])
    slots = state["slots"]
    completed_sessions = {
        engine.utc(row["at"]).tz_convert(NY).date() for row in slots if row["session_close"]
    }
    observed_sessions = {
        engine.utc(row["at"]).tz_convert(NY).date() for row in slots if row["status"] == "accepted"
    }
    benchmarks = {
        "cash": {"net_return": 0.0},
        "SPY_total_return": equity_feed.spy_total_return(directory, start, end),
        "equal_weight_buy_and_hold": {"status": "matched opening or ending mark unavailable"},
    }
    # The first accepted session bar must be the actual inception bar. Close
    # marks at a skipped end are explicitly excluded from the benchmark.
    session_open = session_bounds(start.tz_convert(NY).date())[0]
    if slots and slots[0]["status"] == slots[-1]["status"] == "accepted":
        returns = []
        for rows in state["inputs"].values():
            first = next((row for row in rows if engine.utc(row["ts"]) == session_open), None)
            if first is not None:
                returns.append(rows[-1]["close"] / first["open"] - 1)
        if len(returns) == len(state["inputs"]):
            benchmarks["equal_weight_buy_and_hold"] = {"net_return": sum(returns) / len(returns)}
    return _report_summary(state, checkpoint, benchmarks) | {
        "market": "equity",
        "window_end": state["window_end"],
        "sessions": len(completed_sessions),
        "sessions_with_observations": len(observed_sessions),
        "accepted_slots": sum(row["status"] == "accepted" for row in slots),
        "skipped_slots": sum(row["status"] == "skipped" for row in slots),
        "benchmark_method": (
            "SPY uses completed Yahoo daily dividend-reinvested closes. "
            "Equal weight uses the inception session's first open and the ending accepted hourly close."
        ),
    }


def _report_summary(state, checkpoint, benchmarks):
    portfolios = {}
    for book in state["portfolios"]:
        if book["contributions"]:
            raise ValueError("paper experiment ledger contains an unexpected contribution")
        equity = pd.Series([row["equity"] for row in book["equity_history"]], dtype=float)
        net = float(equity.iloc[-1] / book["initial_usd"] - 1)
        portfolios[book["account_id"]] = {
            "label": book["label"],
            "starting_capital": book["initial_usd"],
            "net_return": net,
            "excess_returns": {
                name: net - data["net_return"] for name, data in benchmarks.items() if "net_return" in data
            },
            "max_drawdown": float((1 - equity / equity.cummax()).max()),
            "trades": len(book["closed_trades"]),
            "fees_and_execution_cost_usd": sum(fill["cost_usd"] for fill in book["fills"]),
            "rejections": book["rejections"],
            "open_positions": sorted(book["positions"]),
        }
    return {
        "start": state["start"],
        "end": state["as_of"],
        "checkpoint_sha256": hashlib.sha256(checkpoint).hexdigest(),
        "label": "SIMULATED REHEARSAL" if state["simulated_clock"] else "PAPER EXPERIMENT",
        "cash_flows": "initial virtual balance only",
        "simulated_clock": state["simulated_clock"],
        "portfolios": portfolios,
        "benchmarks": benchmarks,
    }


def _rehearse(args, profile=CRYPTO):
    start = engine.utc(args.start)
    if start != start.floor("h"):
        raise ValueError("paper start must align to a UTC hour")
    if args.root.resolve().is_relative_to(OFFICIAL.resolve()):
        raise ValueError("dry-run needs a separate root outside the official experiment")
    if profile.catch_up and args.root.resolve().is_relative_to(CATCH_UP_PATHS[profile.name][0].resolve()):
        raise ValueError(f"dry-run needs a separate root outside the official {profile.name} experiment")
    if not args.as_of:
        raise ValueError("dry-run needs at least one simulated --as-of")
    with operations.worker_lock(args.root):
        for value in args.as_of:
            at = engine.utc(value)
            try:
                markets = engine.load_markets(args.feed, at, profile)
                engine.tick(
                    args.root,
                    markets,
                    start,
                    at,
                    lambda: "clear" if operations._local_clear(args.root) else "blocked",
                    simulated=True,
                    journal_dir=args.journal_dir,
                    anchors_dir=args.anchors_dir,
                    profile=profile,
                )
            except Exception as exc:
                engine.write_json(
                    args.root / "health.json",
                    {
                        "status": "blocked",
                        "heartbeat": at.isoformat(),
                        "reason": operations._error(exc),
                        "simulated_clock": True,
                    },
                )
                raise


def _run(args, profile=CRYPTO):
    if args.dry_run:
        if args.market == "equity":
            raise ValueError("equity uses the session scheduler")
        if args.start is None:
            raise ValueError("dry-run requires --start")
        _rehearse(args, profile)
        return
    if args.as_of:
        raise ValueError("--as-of requires --dry-run")
    stop = Event()

    def request_stop(_signum, _frame):
        stop.set()

    previous = signal.signal(signal.SIGTERM, request_stop)
    try:
        if args.market == "equity":
            equity_operations.run(args, stop=stop)
        else:
            operations.run(args, stop=stop, profile=profile)
    finally:
        signal.signal(signal.SIGTERM, previous)


def _market_option(parser, *, equity=True):
    parser.add_argument(
        "--market", choices=tuple(CRYPTO_PROFILES) + (("equity",) if equity else ()), default="crypto"
    )


def _journal_options(parser):
    _market_option(parser)
    parser.add_argument("--root", type=Path)
    parser.add_argument("--journal-dir", type=Path)
    parser.add_argument("--anchors-dir", type=Path)


def _audit_command(args):
    journal = (
        equity_operations.journal_for(args)
        if args.market == "equity"
        else Journal(args.root, args.journal_dir, args.anchors_dir)
    )
    if args.command == "reconcile":
        count, discrepancies = reconcile(args.root, journal)
        if discrepancies:
            for discrepancy in discrepancies:
                print(discrepancy, file=sys.stderr)
            raise SystemExit(1)
        print(f"Reconciled {count} portfolios.")
    elif args.action == "anchor":
        print(engine._json(journal.anchor()))
    elif args.action == "export":
        journal.export(sys.stdout, args.format)
    else:
        with journal.locked() as (_, records):
            if not records:
                raise ValueError("journal is empty")
            count = journal.check_anchors(records)
            print(engine._json(journal.head(records) | {"anchors_checked": count}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    quotes = commands.add_parser("quotes")
    quotes.add_argument("--once", action="store_true")
    quotes.add_argument("--quote-dir", type=Path, default=QUOTE_DIR)
    producer = commands.add_parser("feed")
    _market_option(producer, equity=False)
    producer.add_argument("--feed", type=Path)
    equity_producer = commands.add_parser("equity-feed")
    equity_producer.add_argument("--feed", type=Path, required=True)
    readiness = commands.add_parser("readiness")
    _journal_options(readiness)
    readiness.add_argument("--feed", type=Path)
    readiness.add_argument("--quote-dir", type=Path)
    readiness.add_argument("--skip-robinhood-probe", action="store_true")
    journal = commands.add_parser("journal")
    actions = journal.add_subparsers(dest="action", required=True)
    for name in ("verify", "anchor", "export"):
        action = actions.add_parser(name)
        _journal_options(action)
        if name == "export":
            action.add_argument("--format", choices=("csv", "json"), required=True)
    _journal_options(commands.add_parser("reconcile"))
    for name in ("run", "report"):
        command = commands.add_parser(name)
        command.add_argument("--feed", type=Path)
        if name == "run":
            _journal_options(command)
            command.add_argument("--start")
            command.add_argument("--quote-dir", type=Path)
            command.add_argument("--as-of", action="append")
            command.add_argument("--dry-run", action="store_true")
            command.add_argument("--authorize-paper", action="store_true")
            command.add_argument("--whole-shares", action="store_true")
        else:
            _journal_options(command)
            command.add_argument("--spy-snapshot", type=Path)
            command.add_argument("--save", action="store_true")
    args = parser.parse_args()
    try:
        market = getattr(args, "market", None)
        profile = CRYPTO_PROFILES.get(market, CRYPTO)
        if hasattr(args, "feed") and args.feed is None and not profile.catch_up:
            parser.error("the following arguments are required: --feed")
        if market == "equity":
            equity_paths(args)
            if getattr(args, "quote_dir", None) is not None:
                raise ValueError("equity uses the assumed cost model")
        elif market in CRYPTO_PROFILES:
            if profile.catch_up:
                multi_paths(args, profile)
            elif hasattr(args, "root"):
                args.root = args.root or OFFICIAL
            if getattr(args, "whole_shares", False):
                raise ValueError("--whole-shares applies to equity only")
        if args.command in {"journal", "reconcile"}:
            _audit_command(args)
        elif args.command == "quotes":
            client = Robinhood(rate=CollectorRate(args.quote_dir))
            with closing(CoinbaseQuotes()) as coinbase:
                while True:
                    began = time.monotonic()
                    rows = collect(client, engine.SYMBOLS, args.quote_dir, coinbase)
                    for row in rows:
                        print(f"{row['symbol']} {row['bid']} {row['ask']}", flush=True)
                    if args.once:
                        break
                    time.sleep(max(0, operations.POLL_SECONDS - (time.monotonic() - began)))
        elif args.command == "feed":
            result = feed.refresh(args.feed, profile=profile) if profile.catch_up else feed.refresh(args.feed)
            print(engine._json(result))
        elif args.command == "equity-feed":
            print(engine._json(equity_feed.refresh(args.feed)))
        elif args.command == "readiness":
            try:
                result = (
                    equity_operations.readiness(args)
                    if market == "equity"
                    else operations.readiness(args, profile=profile)
                )
            except (OSError, ValueError) as exc:
                result = {"ready": False, "checks": {"settings": {"status": "fail", "details": str(exc)}}}
            print(engine._json(result))
            if not result["ready"]:
                raise SystemExit(1)
        elif args.command == "report":
            if market == "equity":
                report = _equity_report(args.root, args.feed)
            else:
                if args.spy_snapshot is None:
                    raise ValueError("crypto report requires --spy-snapshot")
                report = _report(args.root, args.feed, args.spy_snapshot, profile)
            if args.save:
                engine.write_json(args.root / "report.json", report)
            print(engine._json(report))
        else:
            _run(args, profile)
    except KeyboardInterrupt:
        parser.exit(130)
    except (OSError, ProviderError, ValueError, ArithmeticError) as exc:
        parser.exit(1, f"{parser.prog}: {exc}\n")


if __name__ == "__main__":
    main()
