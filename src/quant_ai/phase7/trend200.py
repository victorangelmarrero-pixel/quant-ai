"""BTC 200-day trend rule, with and without a stop: one historical check and a daily paper run."""

import argparse
import fcntl
import hashlib
import json
import math
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd

from quant_ai.data.models import BAR_COLUMNS, Timeframe
from quant_ai.data.providers.coinbase import CoinbaseProvider
from quant_ai.data.validation import row_integrity_mask, utc_timestamps
from quant_ai.phase7.engine import utc, write_json
from quant_ai.phase7.journal import PROJECT_DATA

ROOT = PROJECT_DATA / "paper/btc-trend200"
PREREG = PROJECT_DATA.parent / "docs/btc_trend200_live_preregistration.md"
SNAPSHOT = PROJECT_DATA / (
    f"snapshots/coinbase-phase6d/ohlcv/id-{b'coinbase'.hex()}/id-{b'BTC/USD'.hex()}/1h.parquet"
)
SNAPSHOT_HASH = "ae0b0c7c0f67a1a98122f02d47cc23b122bb4fa613617aea6931c440a00d91a9"
SYMBOL = "BTC/USD"
HOUR, DAY = pd.Timedelta(hours=1), pd.Timedelta(days=1)
CLOSE_OFFSET, MAX_DELAY = pd.Timedelta(hours=23), pd.Timedelta(hours=6)
NOTIONAL = 1500.0
CAPITAL = 10_000.0
STOPS = {"trend200": None, "trend200_stop15": 0.15}
# One-way basis points on raw executed notional.
COSTS = {"binance_us": 12.0, "exchange_average": 77.33, "robinhood": 110.0}
END = pd.Timestamp("2027-11-29 21:00", tz="UTC")
WINDOWS = {
    "train": ("2015-07-08 09:00", "2022-05-10 05:00"),
    "validation": ("2022-05-10 05:00", "2024-08-19 08:00"),
    "historical_test": ("2024-08-19 08:00", "2026-11-29 21:00"),
}


def daily_closes(bars):
    dates = pd.date_range(bars.ts.min().normalize(), bars.ts.max().normalize(), freq="D")
    closes = bars.loc[bars.ts.eq(bars.ts.dt.normalize() + CLOSE_OFFSET)].set_index("ts").close
    closes.index = closes.index.normalize()
    closes = closes.reindex(dates)
    return pd.DataFrame({"close": closes, "sma200": closes.rolling(200, min_periods=200).mean()})


def simulate(bars, start, end, stop_fraction):
    """Walk completed hourly bars once. Only bars opening in [start, end) can trade."""
    daily = daily_closes(bars)
    previous = bars.close.shift(1)
    inside = (bars.ts >= start) & (bars.ts < end)
    position = pending = None
    waiting = False
    trades, decisions, flags = [], [], []

    def leave(at, price, reason):
        trades.append(position | {"exited_at": at, "exit_usd": float(price), "reason": reason})

    for row, prior in zip(bars[inside].itertuples(index=False), previous[inside], strict=True):
        if pending is not None:
            target, due = pending
            pending = None
            if row.ts - due > MAX_DELAY:
                flags.append({"at": row.ts, "flag": "execution_bar_missing"})
            elif target == "enter":
                position = {"entered_at": row.ts, "entry_usd": float(row.open)}
            else:
                leave(row.ts, row.open, "trend")
                position = None
        if position is not None and stop_fraction is not None:
            stop = position["entry_usd"] * (1 - stop_fraction)
            if row.low < prior / 2:
                flags.append({"at": row.ts, "flag": "bad_print_ignored"})
            elif row.low <= stop:
                leave(row.ts, min(row.open, stop), "stop")
                position, waiting = None, True
        if row.ts != row.ts.normalize() + CLOSE_OFFSET:
            continue
        close, sma = daily.loc[row.ts.normalize()]
        action = "hold" if position is not None else "cash"
        if math.isnan(sma):
            reason = "insufficient_history"
        else:
            above = close > sma
            reason = "above_sma200" if above else "at_or_below_sma200"
            waiting = waiting and above
            if above and position is None:
                if waiting:
                    reason = "waiting_after_stop"
                else:
                    action = "enter"
            elif not above and position is not None:
                action = "exit"
        if action in {"enter", "exit"}:
            pending = action, row.ts.normalize() + DAY
        decisions.append(
            {
                "at": row.ts,
                "close": float(close),
                "sma200": None if math.isnan(sma) else float(sma),
                "action": action,
                "reason": reason,
            }
        )
    return {"trades": trades, "open": position, "decisions": decisions, "flags": flags}


def net(entry, exit_, cost_bps):
    ratio = exit_ / entry
    return NOTIONAL * (ratio - 1) - NOTIONAL * (1 + ratio) * cost_bps / 10_000


def close_open(run, at, price):
    """Treat an open position as sold now, as the preregistration does at a window's end."""
    if run["open"] is None:
        return run["trades"]
    return [*run["trades"], run["open"] | {"exited_at": at, "exit_usd": float(price), "reason": "mark"}]


def summarize(trades, opens, cost_bps):
    previous = None
    realized = peak = drawdown = 0.0
    results = []
    for trade in trades:
        if previous is not None and trade["entered_at"] < previous:
            raise ValueError("overlapping positions in the trend ledger")
        previous = trade["exited_at"]
        held = opens[(opens.index >= trade["entered_at"]) & (opens.index < trade["exited_at"])]
        final = net(trade["entry_usd"], trade["exit_usd"], cost_bps)
        for value in [*(net(trade["entry_usd"], price, cost_bps) for price in held), final]:
            peak = max(peak, realized + value)
            drawdown = max(drawdown, peak - realized - value)
        realized += final
        results.append(final)
    wins, losses = [x for x in results if x > 0], [x for x in results if x <= 0]
    gross = sum(NOTIONAL * (t["exit_usd"] / t["entry_usd"] - 1) for t in trades)
    return {
        "trades": len(trades),
        "stops": sum(t["reason"] == "stop" for t in trades),
        "gross_usd": gross,
        "cost_usd": gross - realized,
        "net_usd": realized,
        "max_drawdown_usd": drawdown,
        "net_to_drawdown": realized / drawdown if drawdown else 0.0,
        "profit_factor": sum(wins) / -sum(losses) if sum(losses) else None,
        "win_rate": len(wins) / len(results) if results else None,
        "average_win_usd": sum(wins) / len(wins) if wins else None,
        "average_loss_usd": sum(losses) / len(losses) if losses else None,
    }


def report(bars, start, end):
    span = bars[(bars.ts >= start) & (bars.ts < end)]
    opens = span.set_index("ts").open
    runs = {name: simulate(bars, start, end, stop) for name, stop in STOPS.items()}
    ledgers = {name: close_open(run, opens.index[-1], opens.iloc[-1]) for name, run in runs.items()}
    ledgers["buy_and_hold"] = [
        {
            "entered_at": opens.index[0],
            "entry_usd": float(opens.iloc[0]),
            "exited_at": opens.index[-1],
            "exit_usd": float(opens.iloc[-1]),
            "reason": "mark",
        }
    ]
    return (
        runs,
        ledgers,
        {
            name: {cost: summarize(ledger, opens, bps) for cost, bps in COSTS.items()}
            for name, ledger in ledgers.items()
        },
    )


def history():
    if hashlib.sha256(SNAPSHOT.read_bytes()).hexdigest() != SNAPSHOT_HASH:
        raise ValueError("snapshot differs from the preregistered SHA-256")
    bars = pd.read_parquet(SNAPSHOT, columns=BAR_COLUMNS)
    if bars.ts.iloc[-1] >= pd.Timestamp(WINDOWS["historical_test"][1], tz="UTC"):
        raise ValueError("snapshot reaches the reserved period")
    result = {}
    for name, (start, end) in WINDOWS.items():
        runs, ledgers, summary = report(bars, pd.Timestamp(start, tz="UTC"), pd.Timestamp(end, tz="UTC"))
        result[name] = {
            "summary": summary,
            "ledgers": ledgers,
            "flags": {key: run["flags"] for key, run in runs.items()},
        }
    return result


def update_bars(path, start, now, provider):
    """Append completed bars without changing accepted ones."""
    old = pd.read_parquet(path) if path.exists() else None
    first = start - 201 * DAY if old is None else old.ts.iloc[-1] + HOUR
    last = min(now.floor("h"), END)
    if first >= last:
        return old
    fresh = provider.fetch_ohlcv(SYMBOL, Timeframe.H1, first, last)[BAR_COLUMNS].reset_index(drop=True)
    # Wait for the newest hour instead of accepting a gap that may still be filled.
    if fresh.empty or fresh.ts.iloc[-1] != last - HOUR:
        raise ValueError("Coinbase response is missing the latest completed hour")
    if (
        not utc_timestamps(fresh.ts)
        or not fresh.ts.is_monotonic_increasing
        or fresh.ts.duplicated().any()
        or fresh.ts.iloc[0] < first
        or not row_integrity_mask(fresh).all()
    ):
        raise ValueError("invalid Coinbase bars")
    bars = fresh if old is None else pd.concat([old, fresh], ignore_index=True)
    temporary = path.with_suffix(".pending")
    bars.to_parquet(temporary, index=False)
    temporary.replace(path)
    return bars


def missing_closes(bars, end):
    """Days without a 23:00 UTC bar. Each one stops the rule from deciding for 200 days."""
    expected = pd.date_range(bars.ts.iloc[0].ceil("D") + CLOSE_OFFSET, end - HOUR, freq="D")
    return [str(day.date()) for day in expected.difference(pd.DatetimeIndex(bars.ts))]


def _plain(value):
    return json.loads(json.dumps(value, default=lambda item: item.isoformat(), allow_nan=False))


def run_once(root=ROOT, *, start=None, now=None, provider=None):
    now = utc(now if now is not None else datetime.now(UTC))
    root.mkdir(parents=True, exist_ok=True)
    with (root / "worker.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            return _run_locked(root, start, now, provider)
        except Exception as exc:
            reason = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
            write_json(
                root / "health.json", {"status": "blocked", "heartbeat": now.isoformat(), "reason": reason}
            )
            raise


def _run_locked(root, start, now, provider):
    schedule = root / "schedule.json"
    policy = {
        "market": "btc-trend200",
        "notional_usd": NOTIONAL,
        "stops": STOPS,
        "cost_bps_per_side": COSTS,
        "end": END.isoformat(),
        "preregistration_sha256": hashlib.sha256(PREREG.read_bytes()).hexdigest(),
    }
    if schedule.exists():
        saved = json.loads(schedule.read_bytes())
        begin = utc(saved["start"])
        if saved != policy | {"start": begin.isoformat()} or (start is not None and utc(start) != begin):
            raise ValueError("trend settings differ from the saved schedule")
    else:
        if start is None or (begin := utc(start)) != begin.normalize() or begin <= now:
            raise ValueError("first run needs a future --start at 00:00 UTC")
        write_json(schedule, policy | {"start": begin.isoformat()})
    if now < begin + HOUR:
        write_json(
            root / "health.json",
            {"status": "waiting", "heartbeat": now.isoformat(), "reason": "waiting for the start"},
        )
        return None
    if provider is None:
        with closing(CoinbaseProvider()) as client:
            bars = update_bars(root / "bars.parquet", begin, now, client)
    else:
        bars = update_bars(root / "bars.parquet", begin, now, provider)
    end = min(now.floor("h"), END)
    runs, _, summary = report(bars, begin, end)
    state = _plain(
        {
            "market": "btc-trend200",
            "label": "PAPER EXPERIMENT",
            "start": begin,
            "as_of": end,
            "price_usd": float(bars.close.iloc[-1]),
            "portfolios": [
                {
                    "account_id": name,
                    "initial_usd": CAPITAL,
                    "equity_usd": CAPITAL + summary[name]["binance_us"]["net_usd"],
                    "stop_usd": run["open"]["entry_usd"] * (1 - STOPS[name])
                    if run["open"] and STOPS[name]
                    else None,
                    **run,
                }
                for name, run in runs.items()
            ],
            "summary_if_closed_now": summary,
        }
    )
    path = root / "state.json"
    if path.exists():
        before = json.loads(path.read_bytes())
        for old, new in zip(before["portfolios"], state["portfolios"], strict=True):
            for field in ("trades", "decisions", "flags"):
                if new[field][: len(old[field])] != old[field]:
                    raise ValueError(f"replay rewrote saved {field}")
    write_json(path, state)
    write_json(
        root / "health.json",
        {
            "status": "complete" if end == END else "healthy",
            "heartbeat": now.isoformat(),
            "as_of": end.isoformat(),
            "portfolio_count": len(runs),
            "missing_daily_closes": missing_closes(bars, end),
        },
    )
    return state


def due(root, now):
    """Two runs a day, after 00:00 and 12:00 UTC. The hourly agent retries until each one succeeds."""
    try:
        health = json.loads((root / "health.json").read_bytes())
    except FileNotFoundError:
        return True
    return health["status"] != "complete" and not (
        health["status"] == "healthy" and utc(health["as_of"]) >= now.floor("12h")
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("history").add_argument("--output", type=Path, required=True)
    commands.add_parser("run").add_argument("--start")
    commands.add_parser("run-if-due")
    args = parser.parse_args()
    if args.command == "history":
        if args.output.exists():
            raise SystemExit("the historical check runs once; choose a new output only for an audit")
        write_json(args.output, _plain(history()))
    elif args.command == "run":
        run_once(start=args.start)
    elif due(ROOT, utc(datetime.now(UTC))):
        run_once()


if __name__ == "__main__":
    main()
