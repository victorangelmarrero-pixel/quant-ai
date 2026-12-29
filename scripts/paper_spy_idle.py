"""Paper test: SPY with a stop loss while crypto has no signal, next to T4. Fictitious money only.

Rules: docs/crypto_spy_idle_preregistration.md. It reads what the T4 paper run saved and never writes there.
Every run replays from the start and stops if anything already saved would change. It cannot place orders.
"""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import urllib.request
from datetime import UTC, datetime, timedelta
from math import isclose
from pathlib import Path

import numpy as np
import pandas as pd

from quant_ai.data.calendar import NY, session_bounds
from quant_ai.phase7.engine import utc, write_json

REPO = Path(__file__).resolve().parents[1]
ROOT = REPO / "data/paper/crypto-spy-idle"
T4_ROOT = REPO / "data/paper/crypto-trend-week"
PREREG = REPO / "docs/crypto_spy_idle_preregistration.md"
CAPITAL = 10_000.0
SIDE_COST = 0.0005
STOP = 0.15
TRANSFER_SESSIONS = 5
SPY_SMA = 200
COIN_SMA_BARS = 200 * 24
MIN_SESSIONS_IN_SPY = 30
SETTLE = pd.Timedelta(hours=2)  # Let Yahoo finish the daily bar after the close.
HOUR = pd.Timedelta(hours=1)
# name: (most SPY dollars, share of equity, sessions a transfer takes, T4 loses trades meanwhile)
VERSIONS = {"S1": (9_000.0, 0.9, TRANSFER_SESSIONS, True), "S2": (4_000.0, 0.4, 0, False)}
YAHOO = "https://query1.finance.yahoo.com/v8/finance/chart/SPY?period1={}&period2={}&interval=1d&events=div%2Csplit"


class NotReady(Exception):
    """Data that is expected but not published yet."""


def bounds(day):
    opened, closed = session_bounds(day)
    return pd.Timestamp(opened), pd.Timestamp(closed)


def later_session(day, count):
    while count:
        day += timedelta(days=1)
        count -= session_bounds(day) is not None
    return day


def last_of_week(day):
    return later_session(day, 1).isocalendar()[:2] != day.isocalendar()[:2]


# --- Inputs -------------------------------------------------------------------------------------------------

def download_spy(first, last):
    """Daily SPY bars for session dates first..last, split-adjusted, with dividends apart."""
    start = int(datetime(first.year, first.month, first.day, tzinfo=UTC).timestamp())
    end = int(datetime(last.year, last.month, last.day, tzinfo=UTC).timestamp()) + 2 * 86_400
    request = urllib.request.Request(YAHOO.format(start, end), headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(request, timeout=40) as response:
        result = json.load(response)["chart"]["result"][0]
    quote, events = result["indicators"]["quote"][0], result.get("events", {})

    def day(seconds):
        return datetime.fromtimestamp(seconds, UTC).astimezone(NY).date()

    if any(first <= day(s["date"]) <= last for s in events.get("splits", {}).values()):
        raise ValueError("SPY split: review the saved prices by hand")
    paid = {day(d["date"]): d["amount"] for d in events.get("dividends", {}).values()}
    bars = pd.DataFrame({k: quote[k] for k in ("open", "high", "low", "close")})
    bars.insert(0, "date", [day(s) for s in result["timestamp"]])
    bars["dividend"] = [float(paid.get(d, 0.0)) for d in bars.date]
    return bars[(bars.date >= first) & (bars.date <= last)].dropna().reset_index(drop=True)


def check_spy(bars):
    prices = bars[["open", "high", "low", "close"]]
    if bars.date.duplicated().any() or not bars.date.is_monotonic_increasing or (prices <= 0).any().any():
        raise ValueError("invalid SPY bars")
    if (bars.high < prices.max(axis=1) - 0.01).any() or (bars.low > prices.min(axis=1) + 0.01).any():
        raise ValueError("invalid SPY high or low")
    if (bars.close.pct_change().abs() > 0.25).any():
        raise ValueError("SPY jump over 25%: review the prices")
    expected, day = [], bars.date.iloc[0]
    while day <= bars.date.iloc[-1]:
        if session_bounds(day):
            expected.append(day)
        day += timedelta(days=1)
    if expected != list(bars.date):
        raise ValueError("SPY bars do not match the market calendar")


def update_spy(root, begin, last, download):
    """Append finished sessions without changing accepted ones."""
    path = root / "spy.parquet"
    old = None
    if path.exists():
        old = pd.read_parquet(path)
        old["date"] = pd.to_datetime(old.date).dt.date
        if old.date.iloc[-1] >= last:
            return old
    first = begin - timedelta(days=330) if old is None else later_session(old.date.iloc[-1], 1)
    fresh = download(first, last)
    if fresh.empty or fresh.date.iloc[-1] != last:
        raise NotReady("SPY is missing the latest session")
    bars = fresh if old is None else pd.concat([old, fresh], ignore_index=True)
    check_spy(bars)
    temporary = path.with_suffix(".pending")
    bars.assign(date=pd.to_datetime(bars.date)).to_parquet(temporary, index=False)
    temporary.replace(path)
    return bars


def load_t4(root):
    """T4's saved trades, open positions and hourly closes. Read only."""
    state = json.loads((root / "state.json").read_bytes())
    schedule = json.loads((root / "schedule.json").read_bytes())
    book = next(p for p in state["portfolios"] if p["account_id"] == "T4")
    buys = {(f["symbol"], f["at"]): f for f in book["fills"] if f["side"] == "buy"}
    rows = []
    for t in book["trades"]:
        buy = buys[t["symbol"], t["entry_at"]]
        rows.append((t["symbol"], utc(t["entry_at"]), utc(t["exit_at"]), buy["raw_price"], buy["shares"],
                     buy["costs"], t["net"]))
    for p in book["positions"]:
        rows.append((p["symbol"], utc(p["at"]), pd.NaT, p["raw_price"], p["shares"], p["costs"], np.nan))
    closes = {}
    for symbol in schedule["symbols"]:
        bars = pd.read_parquet(root / "bars" / f"{symbol.replace('/', '-')}.parquet", columns=["ts", "close"])
        closes[symbol] = bars.set_index("ts").close
    return trades_frame(rows), closes, utc(state["as_of"]), schedule


def trades_frame(rows):
    columns = ["symbol", "entry_at", "exit_at", "price", "shares", "entry_costs", "net"]
    frame = pd.DataFrame(rows, columns=columns)
    for column in ("entry_at", "exit_at"):
        frame[column] = pd.to_datetime(frame[column], utc=True)
    return frame.sort_values(["entry_at", "symbol"]).reset_index(drop=True)


def coins_at(closes, stamps):
    """Per stamp: coins above their 200-day average, and each coin's last finished hourly close."""
    marks, above = {}, np.zeros(len(stamps), int)
    for symbol, close in closes.items():
        average = close.rolling(COIN_SMA_BARS).mean()
        known = close.index + HOUR  # A bar is known only when its hour ends.
        at = known.searchsorted(stamps, side="right") - 1
        valid = at >= 0
        price = np.where(valid, close.to_numpy()[np.maximum(at, 0)], np.nan)
        above += valid & (close > average).to_numpy()[np.maximum(at, 0)]
        marks[symbol] = price
    return above, marks


# --- The rule -----------------------------------------------------------------------------------------------

def crypto_profit(trades, marks, i, now):
    """Profit of these trades at a close: finished ones net, open ones at the last hourly price."""
    total = 0.0
    for t in trades:
        if t.entry_at >= now:
            continue
        if pd.notna(t.exit_at) and t.exit_at <= now:
            total += t.net
        else:
            total += t.shares * (marks[t.symbol][i] - t.price) - t.entry_costs
    return total


def play(name, spy, trades, above, marks, begin):
    """One account from the first session whose close is after `begin`."""
    limit, share, delay, loses = VERSIONS[name]
    trades = [t for t in trades.itertuples() if t.entry_at >= begin]
    average = spy.close.rolling(SPY_SMA).mean().to_numpy()
    place = "crypto" if loses else "broker"
    arrives = position = None
    order, wait_above = None, False
    kept, missed, days, buys, sells = [], [], [], [], []
    spy_profit, waiting, equity, away_from = 0.0, 0, CAPITAL, None

    def close_position(price, day, reason):
        nonlocal position, spy_profit
        proceeds = position["shares"] * price
        cost = proceeds * SIDE_COST
        gross = proceeds - position["shares"] * position["price"] + position["dividends"]
        spy_profit += gross - cost - position["cost"]
        sells.append({
            "buy_date": position["date"], "sell_date": day.isoformat(), "buy_price": position["price"],
            "sell_price": price, "stop": position["stop"], "dollars": position["shares"] * position["price"],
            "gross": gross, "costs": cost + position["cost"], "net": gross - cost - position["cost"],
            "reason": reason,
        })
        position = None

    for i, bar in enumerate(spy.itertuples()):
        opened, closed = bounds(bar.date)
        if closed <= begin:
            continue
        # 1. Money that arrives and orders decided at the previous close, all at the open.
        if position:
            position["dividends"] += position["shares"] * bar.dividend
        returned = None
        if arrives and bar.date >= arrives:
            arrives = None
            if place == "to_crypto":
                place, away_from, returned = "crypto", None, opened
            else:
                place = "broker"
                if above[i - 1] == 0:
                    order = "buy"
                else:  # A coin recovered on the way: send it back.
                    place, arrives = "to_crypto", later_session(bar.date, delay)
        if order == "sell" and position:
            close_position(bar.open, bar.date, "crypto_signal")
        bought_today = False
        if order == "buy":
            dollars = min(limit, share * equity)
            position = {"date": bar.date.isoformat(), "price": bar.open, "shares": dollars / bar.open,
                        "stop": bar.open * (1 - STOP), "cost": dollars * SIDE_COST, "dividends": 0.0}
            buys.append(dict(position))
            bought_today = True
        order = None
        # 2. The stop, during the session.
        if position and bar.low <= position["stop"]:
            close_position(position["stop"] if bought_today else min(bar.open, position["stop"]), bar.date,
                           "stop")
            wait_above = True
        # 3. T4 trades opened since the last close. They are lost while the money is away.
        while waiting < len(trades) and trades[waiting].entry_at < closed:
            t = trades[waiting]
            here = away_from is None and (returned is None or t.entry_at >= returned)
            (kept if here else missed).append(t)
            waiting += 1
        held = position is not None
        if held:
            open_value = position["shares"] * (bar.close * (1 - SIDE_COST) - position["price"])
            open_value += position["dividends"] - position["cost"]
        equity = CAPITAL + spy_profit + (open_value if held else 0.0) + crypto_profit(kept, marks, i, closed)
        # 4. Decisions at the close.
        t4_open = any(pd.isna(t.exit_at) or t.exit_at > closed for t in kept)
        spy_ok = not wait_above or bar.close > average[i]
        week_end = last_of_week(bar.date)
        action = None
        if above[i] and place == "broker":
            if held:
                order, action = "sell", "sell_spy"
            if loses:
                place, action = "to_crypto", action or "return_to_crypto"
                arrives = later_session(bar.date, 1 + delay)
        elif not above[i] and week_end and not held and not arrives and spy_ok:
            if place == "crypto" and not t4_open:
                place, arrives, away_from = "to_broker", later_session(bar.date, delay), closed
                action = "move_to_spy"
            elif place == "broker":
                order, action = "buy", "buy_spy"
        if action in ("move_to_spy", "buy_spy"):
            wait_above = False
        days.append({"date": bar.date.isoformat(), "coins_above": int(above[i]), "place": place,
                     "in_spy": held, "action": action, "equity": equity})
    last = {"position": position, "missed": [{"symbol": t.symbol, "entry_at": t.entry_at.isoformat()}
                                             for t in missed], "kept_trades": len(kept)}
    return {"account_id": name, "days": days, "buys": buys, "trades": sells, **last,
            "summary": summary(days, sells, position, spy)}


def summary(days, trades, position, spy):
    if not days:
        return {"net": 0.0, "max_drawdown_usd": 0.0, "sessions": 0, "sessions_in_spy": 0,
                "spy_net": 0.0, "spy_gross": 0.0, "spy_costs": 0.0, "stops": 0}
    equity = np.array([CAPITAL, *(d["equity"] for d in days)])
    gross, costs = sum(t["gross"] for t in trades), sum(t["costs"] for t in trades)
    if position:  # Valued as if sold at the last close.
        price = float(spy.close.iloc[-1])
        gross += position["shares"] * (price - position["price"]) + position["dividends"]
        costs += position["cost"] + position["shares"] * price * SIDE_COST
    return {
        "net": float(equity[-1] - CAPITAL),
        "max_drawdown_usd": float((np.maximum.accumulate(equity) - equity).max()),
        "sessions": len(days), "sessions_in_spy": sum(d["in_spy"] for d in days),
        "spy_net": float(gross - costs), "spy_gross": float(gross), "spy_costs": float(costs),
        "stops": sum(t["reason"] == "stop" for t in trades),
    }


def t4_alone(spy, trades, marks, begin):
    own = [t for t in trades.itertuples() if t.entry_at >= begin]
    days = []
    for i, day in enumerate(spy.date):
        closed = bounds(day)[1]
        if closed > begin:
            days.append({"date": day.isoformat(), "in_spy": False,
                         "equity": CAPITAL + crypto_profit(own, marks, i, closed)})
    return {"account_id": "T4", "days": days, "summary": summary(days, [], None, spy)}


def verdict(portfolios):
    rows = {p["account_id"]: p["summary"] for p in portfolios}
    row, base = rows["S1"], rows["T4"]
    if row["sessions_in_spy"] < MIN_SESSIONS_IN_SPY:
        return {"result": "inconclusive", "fails": ["sessions_in_spy"]}
    drop = row["max_drawdown_usd"]
    checks = {
        "beats_t4": row["net"] > base["net"], "spy_net": row["spy_net"] > 0,
        "drawdown": drop <= base["max_drawdown_usd"] or (drop > 0 and row["net"] / drop > 1),
        "cost": row["spy_gross"] > 0 and row["spy_costs"] <= 0.5 * row["spy_gross"],
    }
    fails = [name for name, passed in checks.items() if not passed]
    return {"result": "fail" if fails else "pass", "fails": fails}


def replay(spy, trades, closes, begin):
    stamps = pd.DatetimeIndex([bounds(day)[1] for day in spy.date])
    above, marks = coins_at(closes, stamps)
    return [t4_alone(spy, trades, marks, begin),
            *(play(name, spy, trades, above, marks, begin) for name in VERSIONS)]


# --- The paper run ------------------------------------------------------------------------------------------

def same(saved, new):
    """Equal, allowing the last decimals to differ between processors (the run may move to a server)."""
    if isinstance(saved, dict):
        return saved.keys() == new.keys() and all(same(saved[k], new[k]) for k in saved)
    if isinstance(saved, float) or isinstance(new, float):
        return isclose(saved, new, rel_tol=1e-9, abs_tol=1e-6)
    return saved == new


def check_history(before, after):
    for old, new in zip(before["portfolios"], after["portfolios"], strict=True):
        for field in ("days", "trades", "buys"):
            saved, fresh = old.get(field, []), new.get(field, [])
            if len(fresh) < len(saved) or not all(map(same, saved, fresh)):
                raise ValueError(f"replay rewrote saved {field} in {old['account_id']}")


def last_finished_session(now):
    day = now.tz_convert(NY).date()
    while not session_bounds(day) or bounds(day)[1] + SETTLE > now:
        day -= timedelta(days=1)
    return day


def run_once(root=ROOT, *, t4_root=T4_ROOT, start=None, now=None, download=download_spy):
    now = utc(now if now is not None else datetime.now(UTC))
    root.mkdir(parents=True, exist_ok=True)
    with (root / "worker.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            return _run_locked(root, t4_root, start, now, download)
        except NotReady as exc:  # Data not there yet: try again later.
            write_json(root / "health.json",
                       {"status": "waiting", "heartbeat": now.isoformat(), "reason": str(exc)})
            return None
        except Exception as exc:
            reason = str(exc) if isinstance(exc, (ValueError, AssertionError)) else type(exc).__name__
            write_json(root / "health.json",
                       {"status": "blocked", "heartbeat": now.isoformat(), "reason": reason})
            raise


def _run_locked(root, t4_root, start, now, download):
    if not (t4_root / "state.json").exists():
        raise NotReady("T4 has no results yet")
    trades, closes, as_of, t4_schedule = load_t4(t4_root)
    finish = utc(t4_schedule["start"]) + pd.Timedelta(days=t4_schedule["duration_days"])
    policy = {
        "market": "crypto-spy-idle", "capital_usd": CAPITAL,
        "versions": {k: list(v) for k, v in VERSIONS.items()},
        "stop": STOP, "spy_side_cost": SIDE_COST, "t4_start": t4_schedule["start"], "end": finish.isoformat(),
        "preregistration_sha256": hashlib.sha256(PREREG.read_bytes()).hexdigest(),
    }
    schedule = root / "schedule.json"
    if schedule.exists():
        saved = json.loads(schedule.read_bytes())
        begin = utc(saved["start"])
        if saved != policy | {"start": begin.isoformat()} or (start is not None and utc(start) != begin):
            raise ValueError("settings differ from the saved schedule")
    else:
        if start is None or (begin := utc(start)) <= now or begin >= finish:
            raise ValueError("first run needs a future --start before T4 ends")
        write_json(schedule, policy | {"start": begin.isoformat()})
    # The last session that closes before T4 ends.
    last = min(last_finished_session(now), last_finished_session(finish + SETTLE))
    if bounds(last)[1] <= begin:
        raise NotReady("waiting for the first session")
    if as_of < bounds(last)[1].floor("h"):
        raise NotReady("waiting for T4 to save this session")
    spy = update_spy(root, begin.tz_convert(NY).date(), last, download)
    spy = spy[spy.date <= last].reset_index(drop=True)
    portfolios = replay(spy, trades, closes, begin)
    done = last == last_finished_session(finish + SETTLE)
    state = {
        "market": "crypto-spy-idle", "label": "PAPER EXPERIMENT", "start": begin.isoformat(),
        "as_of": bounds(last)[1].isoformat(), "window_end": finish.isoformat(), "portfolios": portfolios,
        "verdict": verdict(portfolios) if done else None,
    }
    path = root / "state.json"
    if path.exists():
        check_history(json.loads(path.read_bytes()), state)
    write_json(path, state)
    write_json(root / "health.json", {
        "status": "complete" if done else "healthy", "heartbeat": now.isoformat(),
        "as_of": state["as_of"], "session": last.isoformat(),
    })
    return state


def due(root, now):
    try:
        health = json.loads((root / "health.json").read_bytes())
    except FileNotFoundError:
        return True
    done = health["status"] == "healthy" and health["session"] == last_finished_session(now).isoformat()
    return health["status"] != "complete" and not done


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("start").add_argument("--start", required=True)
    commands.add_parser("run-if-due")
    args = parser.parse_args()
    if args.command == "start":
        run_once(start=args.start)
    elif (ROOT / "schedule.json").exists() and due(ROOT, utc(datetime.now(UTC))):
        run_once()


if __name__ == "__main__":
    main()
