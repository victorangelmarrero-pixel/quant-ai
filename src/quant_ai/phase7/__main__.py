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

from quant_ai.data.models import BAR_COLUMNS, Timeframe
from quant_ai.data.providers.base import ProviderError
from quant_ai.data.store import MarketStore
from quant_ai.phase7 import engine, feed, operations
from quant_ai.phase7.journal import DEFAULT_ROOT as OFFICIAL
from quant_ai.phase7.journal import Journal
from quant_ai.phase7.quotes import QUOTE_DIR, CoinbaseQuotes, CollectorRate, collect
from quant_ai.phase7.reconcile import reconcile
from quant_ai.phase7.robinhood import Robinhood
from quant_ai.research.coinbase_account import _spy_path
from quant_ai.research.snapshot import verify_snapshot


def _report(root, feed, spy_snapshot):
    checkpoint = (root / "state.json").read_bytes()
    state = json.loads(checkpoint)
    start, end = engine.utc(state["start"]), engine.utc(state["as_of"])
    markets = engine.load_markets(feed, end)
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
        "benchmark_method": "SPY reinvests Yahoo daily dividends; crypto uses hourly closes, price-only",
    }


def _rehearse(args):
    start = engine.utc(args.start)
    if start != start.floor("h"):
        raise ValueError("paper start must align to a UTC hour")
    if args.root.resolve().is_relative_to(OFFICIAL.resolve()):
        raise ValueError("dry-run needs a separate root outside the official experiment")
    if not args.as_of:
        raise ValueError("dry-run needs at least one simulated --as-of")
    with operations.worker_lock(args.root):
        for value in args.as_of:
            at = engine.utc(value)
            try:
                markets = engine.load_markets(args.feed, at)
                engine.tick(
                    args.root,
                    markets,
                    start,
                    at,
                    lambda: "clear" if operations._local_clear(args.root) else "blocked",
                    simulated=True,
                    journal_dir=args.journal_dir,
                    anchors_dir=args.anchors_dir,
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


def _run(args):
    if args.dry_run:
        if args.start is None:
            raise ValueError("dry-run requires --start")
        _rehearse(args)
        return
    if args.as_of:
        raise ValueError("--as-of requires --dry-run")
    stop = Event()

    def request_stop(_signum, _frame):
        stop.set()

    previous = signal.signal(signal.SIGTERM, request_stop)
    try:
        operations.run(args, stop=stop)
    finally:
        signal.signal(signal.SIGTERM, previous)


def _journal_options(parser):
    parser.add_argument("--root", type=Path, default=OFFICIAL)
    parser.add_argument("--journal-dir", type=Path)
    parser.add_argument("--anchors-dir", type=Path)


def _audit_command(args):
    journal = Journal(args.root, args.journal_dir, args.anchors_dir)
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
    producer.add_argument("--feed", type=Path, required=True)
    readiness = commands.add_parser("readiness")
    _journal_options(readiness)
    readiness.add_argument("--feed", type=Path, required=True)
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
        command.add_argument("--feed", type=Path, required=True)
        if name == "run":
            _journal_options(command)
            command.add_argument("--start")
            command.add_argument("--quote-dir", type=Path)
            command.add_argument("--as-of", action="append")
            command.add_argument("--dry-run", action="store_true")
            command.add_argument("--authorize-paper", action="store_true")
        else:
            command.add_argument("--root", type=Path, default=OFFICIAL)
            command.add_argument("--spy-snapshot", type=Path, required=True)
            command.add_argument("--save", action="store_true")
    args = parser.parse_args()
    try:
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
            print(engine._json(feed.refresh(args.feed)))
        elif args.command == "readiness":
            try:
                result = operations.readiness(args)
            except (OSError, ValueError) as exc:
                result = {"ready": False, "checks": {"settings": {"status": "fail", "details": str(exc)}}}
            print(engine._json(result))
            if not result["ready"]:
                raise SystemExit(1)
        elif args.command == "report":
            report = _report(args.root, args.feed, args.spy_snapshot)
            if args.save:
                engine.write_json(args.root / "report.json", report)
            print(engine._json(report))
        else:
            _run(args)
    except KeyboardInterrupt:
        parser.exit(130)
    except (OSError, ProviderError, ValueError, ArithmeticError) as exc:
        parser.exit(1, f"{parser.prog}: {exc}\n")


if __name__ == "__main__":
    main()
