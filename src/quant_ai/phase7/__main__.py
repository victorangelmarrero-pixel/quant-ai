"""Deterministic local paper worker and same-window comparison."""

import argparse
import fcntl
import hashlib
import json
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd

from quant_ai.dashboard.sources import kill_switch_status
from quant_ai.data.models import BAR_COLUMNS, Timeframe
from quant_ai.data.store import MarketStore
from quant_ai.phase7 import engine
from quant_ai.phase7.journal import DEFAULT_ROOT as OFFICIAL
from quant_ai.phase7.journal import Journal
from quant_ai.phase7.quotes import QUOTE_DIR, CollectorRate, coinbase_close, collect
from quant_ai.phase7.reconcile import reconcile
from quant_ai.phase7.robinhood import Robinhood
from quant_ai.research.coinbase_account import _spy_path
from quant_ai.research.snapshot import verify_snapshot


def _switch(root, simulated):
    local = json.loads((root / "kill_switch.json").read_bytes())
    if local.get("state") != "clear":
        return "blocked"
    return "clear" if simulated else kill_switch_status(Path("data")).get("state")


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


def _step(args, at, *, simulated):
    try:
        markets = engine.load_markets(args.feed, at)
        return engine.tick(
            args.root,
            markets,
            args.start,
            at,
            lambda: _switch(args.root, simulated),
            simulated=simulated,
            quote_dir=None if simulated else QUOTE_DIR,
            journal_dir=args.journal_dir,
            anchors_dir=args.anchors_dir,
        )
    except Exception as exc:
        engine.write_json(
            args.root / "health.json",
            {
                "status": "blocked",
                "heartbeat": at.isoformat(),
                "reason": str(exc),
                "simulated_clock": simulated,
            },
        )
        raise


def _run(args):
    start = engine.utc(args.start)
    if start != start.floor("h"):
        raise ValueError("paper start must align to a UTC hour")
    if args.dry_run:
        if args.root.resolve() == OFFICIAL.resolve() or args.root.resolve().is_relative_to(
            OFFICIAL.resolve()
        ):
            raise ValueError("dry-run needs a separate root outside the official experiment")
        if not args.as_of:
            raise ValueError("dry-run needs at least one simulated --as-of")
        for value in args.as_of:
            at = engine.utc(value)
            _step(args, at, simulated=True)
        return
    if not args.authorize_paper or args.as_of or args.root.resolve() != OFFICIAL.resolve():
        raise ValueError(
            "official paper scheduling requires --authorize-paper, the official root and wall time"
        )
    print(f"Paper scheduler started. Window {start} to {start + engine.DURATION}.", flush=True)
    while True:
        now = pd.Timestamp(datetime.now(UTC))
        if now >= start + engine.HOUR:
            slot = min(now.floor("h"), start + engine.DURATION)
            if now < slot + engine.HOUR:
                try:
                    state = _step(args, now, simulated=False)
                    print(f"Paper heartbeat {now}. Committed through {state['as_of']}.", flush=True)
                    if engine.utc(state["as_of"]) == start + engine.DURATION:
                        return
                except Exception as exc:
                    print(f"Paper scheduler blocked at {now}. {exc}", flush=True)
            else:
                engine.write_json(
                    args.root / "health.json",
                    {
                        "status": "blocked",
                        "heartbeat": now.isoformat(),
                        "reason": "paper run expired",
                        "simulated_clock": False,
                    },
                )
                return
        else:
            engine.write_json(
                args.root / "health.json",
                {
                    "status": "waiting",
                    "heartbeat": now.isoformat(),
                    "reason": "waiting for first completed tick",
                    "simulated_clock": False,
                },
            )
        time.sleep(60)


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
            command.add_argument("--start", required=True)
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
            client = Robinhood(rate=CollectorRate(QUOTE_DIR))
            while True:
                rows = collect(
                    client,
                    engine.SYMBOLS,
                    QUOTE_DIR,
                    lambda symbol, at: coinbase_close(Path("data"), symbol, at),
                )
                for row in rows:
                    print(f"{row['symbol']} {row['bid']} {row['ask']}", flush=True)
                if args.once:
                    break
                time.sleep(25)
        elif args.command == "report":
            report = _report(args.root, args.feed, args.spy_snapshot)
            if args.save:
                engine.write_json(args.root / "report.json", report)
            print(engine._json(report))
        else:
            if args.dry_run and (
                args.root.resolve() == OFFICIAL.resolve()
                or args.root.resolve().is_relative_to(OFFICIAL.resolve())
            ):
                raise ValueError("dry-run needs a separate root outside the official experiment")
            if not args.dry_run and (not args.authorize_paper or args.root.resolve() != OFFICIAL.resolve()):
                raise ValueError("official paper scheduling requires --authorize-paper and the official root")
            args.root.mkdir(parents=True, exist_ok=True)
            with (args.root / "worker.lock").open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                _run(args)
    except KeyboardInterrupt:
        parser.exit(130)
    except (OSError, ValueError, ArithmeticError) as exc:
        parser.exit(1, f"{parser.prog}: {exc}\n")


if __name__ == "__main__":
    main()
