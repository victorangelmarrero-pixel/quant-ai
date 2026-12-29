"""Watch prices with fictitious money (docs/trigger_live_preregistration.md). Never sends orders."""

from __future__ import annotations

import argparse
import fcntl
import json
import signal
import threading
from contextlib import closing
from datetime import UTC, datetime, timedelta

import pandas as pd
import paper_trend_week as pw
import shadow_candidates as sc
import shadow_log as sl
import trigger_study as ts

from quant_ai.data.models import BAR_COLUMNS, Timeframe
from quant_ai.data.providers.coinbase import CoinbaseProvider
from quant_ai.data.validation import row_integrity_mask, utc_timestamps
from quant_ai.phase7 import engine
from quant_ai.phase7.engine import utc, write_json

ROOT = sl.ROOT / "data/paper/crypto-trigger"
PREREG = sl.ROOT / "docs/trigger_live_preregistration.md"
SYMBOLS = tuple(f"{coin}/USD" for coin in ts.COINS)
DURATION = pd.Timedelta(days=28)
SETTLE = pd.Timedelta(seconds=20)
LATE = pd.Timedelta(minutes=2)
TAIL = pd.Timedelta(days=10)
SHOWN = ("ema_fast", "ema_slow", "adx", "plus_di", "minus_di", "mom_z", "macd", "rsi", "lower", "mid")


def new_provider():
    # A clock 5 minutes ahead also returns the unfinished bar, whose close is the latest price.
    return CoinbaseProvider(clock=lambda: datetime.now(UTC) + timedelta(minutes=5))


def path_of(root, symbol):
    return root / "five-minute" / f"{symbol.replace('/', '-')}.parquet"


def update(root, symbol, start, slot, provider):
    """Append bars finished by `slot`, never changing accepted ones. Also the price seen now, if any."""
    path = path_of(root, symbol)
    old = pd.read_parquet(path) if path.exists() else None
    first = start - ts.WARMUP if old is None else old.ts.iloc[-1] + ts.STEP
    fresh = provider.fetch_ohlcv(symbol, Timeframe.M5, first, slot + ts.STEP)[BAR_COLUMNS]
    fresh = fresh.reset_index(drop=True)
    seen = float(fresh.close.iloc[-1]) if len(fresh) and fresh.ts.iloc[-1] == slot else None
    fresh = fresh[fresh.ts < slot].reset_index(drop=True)
    if len(fresh) and (
        not utc_timestamps(fresh.ts) or not fresh.ts.is_monotonic_increasing or fresh.ts.duplicated().any()
        or fresh.ts.iloc[0] < first or not row_integrity_mask(fresh).all()
    ):
        raise ValueError(f"invalid {symbol} bars")
    if old is None and fresh.empty:
        raise ValueError(f"{symbol} has no bars")
    bars = fresh if old is None else pd.concat([old, fresh], ignore_index=True) if len(fresh) else old
    if len(fresh):
        path.parent.mkdir(parents=True, exist_ok=True)
        pending = path.with_suffix(".pending")
        bars.to_parquet(pending, index=False)
        pending.replace(path)
    return bars, seen


def mean_of(bars):
    average = bars.close.rolling(sc.SMA_BARS).mean()
    return pd.Series(average.to_numpy(), bars.ts + sl.HOUR)


def conditions(frames, means, slot):
    """Each rule and coin at one moment: met or not, and the numbers behind it. None without the last bar."""
    base = {v.name: v.strategy for v in engine.variants()}
    found = {}
    for symbol, bars in frames.items():
        known = bars[(bars.ts < slot) & (bars.ts >= slot - TAIL)].reset_index(drop=True)
        if known.empty or known.ts.iloc[-1] != slot - ts.STEP:
            continue
        known.attrs["backtest_symbol"] = symbol
        for rule, (variant, _, above) in ts.RULES.items():
            watcher = ts.Watcher(base[variant], f"clock{slot.minute:02d}", means if above else None)
            row = watcher.compute(known).iloc[-1]
            values = {name: float(row[name]) for name in SHOWN if name in row and pd.notna(row[name])}
            if above:
                values["average_200_days"] = float(means[symbol].get(slot.floor("h"), float("nan")))
            close = float(known.close.iloc[-1])
            found[f"{rule}|{symbol}"] = {
                "met": bool(row.long_entry), "price": close, "conditions": values,
                "stop": close - float(row.stop_dist) if row.long_entry else None,
            }
    return found


def record_alerts(root, frames, means, start, slot, prices, now, state):
    """One line when the conditions start and one when they end, for every moment since the last check."""
    first = max(start, utc(state["watched"]) + ts.STEP) if "watched" in state else start
    lines = []
    for moment in pd.date_range(first, slot, freq=ts.STEP):
        for key, item in conditions(frames, means, moment).items():
            if item["met"] == state["met"].get(key, False):
                continue
            state["met"][key] = item["met"]
            rule, symbol = key.split("|")
            lines.append(pw.plain({
                "event": "conditions_met" if item["met"] else "conditions_ended",
                "rule": rule, "symbol": symbol, "at": moment, "seen_at": now, "late": now - moment > LATE,
                "seen_price": prices.get(symbol) if moment == slot else None,
            } | {k: v for k, v in item.items() if k != "met"}))
    if lines:
        with (root / "alerts.jsonl").open("a") as stream:
            stream.writelines(json.dumps(line, allow_nan=False) + "\n" for line in lines)
    state["watched"] = slot.isoformat()
    return lines


def book(rule, mode, markets, means, start, end):
    result = ts.run(rule, mode, markets, start, end, means)
    row, trades = sc.summarize(rule, 1, result, markets, start, end)
    stops = {(a.symbol, a.at): a.stop for a in result.audit if a.action == "order" and a.reason == "entry"}
    fills = [{"symbol": f.symbol, "at": f.at, "side": f.side, "shares": f.shares, "raw_price": f.raw_price,
              "costs": f.costs, "reason": f.reason,
              "stop": stops[f.symbol, f.at] if f.side == "buy" else None} for f in result.fills]
    if any(f["side"] == "buy" and not f["stop"] for f in fills):
        raise AssertionError("a purchase without a stop loss")
    return pw.plain({"account_id": f"{rule}-{'trigger' if mode == 'trigger' else 'hour'}", "summary": row,
                     "trades": trades.to_dict("records"), "fills": fills})


def verdict(portfolios):
    """The preregistered conditions, read once at the end."""
    rows = {p["account_id"]: {"max_drawdown_usd": 0.0} | p["summary"] for p in portfolios}
    fields = ("final_equity", "max_drawdown_usd", "trades")
    total = {mode: {field: sum(rows[f"{rule}-{mode}"][field] for rule in ts.RULES) for field in fields}
             for mode in ("trigger", "hour")}
    if total["trigger"]["trades"] < 30:
        return {"result": "inconclusive", "fails": ["trades"]}
    wins = sum(rows[f"{r}-trigger"]["final_equity"] > rows[f"{r}-hour"]["final_equity"] for r in ts.RULES)
    checks = {
        "profit": total["trigger"]["final_equity"] > len(ts.RULES) * sl.CAPITAL,
        "beats_hour": total["trigger"]["final_equity"] > total["hour"]["final_equity"],
        "rules": wins >= 3,
        "drawdown": total["trigger"]["max_drawdown_usd"] <= total["hour"]["max_drawdown_usd"],
    }
    fails = [name for name, ok in checks.items() if not ok]
    return {"result": "fail" if fails else "pass", "fails": fails}


def accounts(root, frames, means, start, end, now, simulated):
    markets = [ts.market(symbol.split("/")[0], bars[bars.ts < end]) for symbol, bars in frames.items()]
    portfolios = [book(rule, mode, markets, means, start, end)
                  for rule in ts.RULES for mode in ("trigger", "clock00")]
    finish = start + DURATION
    state = {"market": "crypto-trigger", "label": "SIMULATED REHEARSAL" if simulated else "PAPER EXPERIMENT",
             "start": start.isoformat(), "as_of": end.isoformat(), "computed_at": now.isoformat(),
             "window_end": finish.isoformat(), "portfolios": portfolios,
             "verdict": verdict(portfolios) if end == finish else None}
    path = root / "state.json"
    if path.exists():
        for old, new in zip(json.loads(path.read_bytes())["portfolios"], portfolios, strict=True):
            for field in ("trades", "fills"):
                if new[field][: len(old[field])] != old[field]:
                    raise ValueError(f"replay rewrote saved {field} in {old['account_id']}")
    write_json(path, state)
    return state


def schedule(root, start, now, simulated):
    path = root / "schedule.json"
    policy = {"market": "crypto-trigger", "symbols": list(SYMBOLS), "capital_usd": sl.CAPITAL,
              "duration_days": DURATION.days, "simulated_clock": simulated,
              "round_trip_cost_pct": 100 * sl.PROFILE.costs.crypto.round_trip_fraction(1),
              "preregistration_sha256": sl.digest(PREREG)}
    if path.exists():
        saved = json.loads(path.read_bytes())
        begin = utc(saved["start"])
        if saved != policy | {"start": begin.isoformat()} or (start is not None and utc(start) != begin):
            raise ValueError("settings differ from the saved schedule")
        return begin
    if start is None or (begin := utc(start)) != begin.floor("h") or begin <= now:
        raise ValueError("first run needs a future --start on the hour")
    write_json(path, policy | {"start": begin.isoformat()})
    return begin


def step(root, start, now, provider, simulated=False):
    """Everything due at `now`: alerts every 5 minutes, accounts once an hour. Returns the health status."""
    finish = start + DURATION
    slot = min((now - SETTLE).floor("5min"), finish)
    health = {"heartbeat": now.isoformat(), "simulated_clock": simulated, "status": "waiting"}
    if slot >= start:
        memory = root / "watch.json"
        state = json.loads(memory.read_bytes()) if memory.exists() else {"met": {}}
        frames, prices, means = {}, {}, {}
        for symbol in SYMBOLS:
            frames[symbol], prices[symbol] = update(root, symbol, start, slot, provider)
            means[symbol] = mean_of(hourly(root, symbol, start, slot.floor("h"), provider))
        record_alerts(root, frames, means, start, slot, prices, now, state)
        end = slot.floor("h")
        # Five minutes past the hour, when the other tests have finished; at once if it is the last hour.
        if end > start and state.get("accounts") != end.isoformat() and (slot > end or slot == finish):
            accounts(root, frames, means, start, end, now, simulated)
            state["accounts"] = end.isoformat()
        write_json(memory, state)
        done = slot == finish and state.get("accounts") == finish.isoformat()
        health |= {"status": "complete" if done else "healthy", "watched": slot.isoformat(),
                   "accounts": state.get("accounts")}
    write_json(root / "health.json", health)
    return health["status"]


def hourly(root, symbol, start, end, provider):
    """Hours for the 200-day average. They are asked for only when a new hour has closed."""
    path = pw.bars_path(root, symbol)
    if path.exists():
        bars = pd.read_parquet(path)
        if bars.ts.iloc[-1] >= end - sl.HOUR:
            return bars
    try:
        return pw.update_bars(root, symbol, start, end, provider)
    except ValueError:
        if not path.exists():
            raise
        return bars  # The exchange has not published the hour yet: that coin has no T4 signal until it does.


def watch(root, start=None):
    stop = threading.Event()
    for name in (signal.SIGTERM, signal.SIGINT):
        signal.signal(name, lambda *_: stop.set())
    root.mkdir(parents=True, exist_ok=True)
    with (root / "worker.lock").open("a") as lock, closing(new_provider()) as provider:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        begin = schedule(root, start, utc(datetime.now(UTC)), False)
        while not stop.is_set():
            now = utc(datetime.now(UTC))
            try:
                if step(root, begin, now, provider) == "complete":
                    return
            except Exception as exc:
                reason = str(exc) if isinstance(exc, (ValueError, AssertionError)) else type(exc).__name__
                write_json(root / "health.json", {"status": "blocked", "heartbeat": now.isoformat(),
                                                  "reason": reason, "simulated_clock": False})
            now = utc(datetime.now(UTC))
            stop.wait(((now - SETTLE).floor("5min") + ts.STEP + SETTLE - now).total_seconds())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("start").add_argument("--start", required=True)
    commands.add_parser("watch")
    args = parser.parse_args()
    if args.command == "start":
        ROOT.mkdir(parents=True, exist_ok=True)
        schedule(ROOT, args.start, utc(datetime.now(UTC)), False)
    elif (ROOT / "schedule.json").exists():
        watch(ROOT)


if __name__ == "__main__":
    main()
