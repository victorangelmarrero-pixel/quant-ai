"""The daily BTC 200-day trend run (quant_ai.phase7.trend200) in the shape the live dashboard reads.

Unlike the hourly runs, this one saves every daily decision with its numbers, so nothing is replayed.
"""

from datetime import timedelta

import pandas as pd

from quant_ai.phase7.trend200 import COSTS, NOTIONAL, SYMBOL, net

MARKET = "btc-trend200"
COST_BPS = COSTS["binance_us"]
SILENT_AFTER = timedelta(hours=14)  # it reports at least every 12 hours
HISTORY = 48
KINDS = {"enter": "signal", "exit": "exit_order", "hold": "stay", "cash": "stay"}
VERDICTS = {"enter": "buy", "exit": "sell", "hold": "hold", "cash": "wait"}


def _cost(entry, price):
    """Every order is sized as $1,500 at the entry price."""
    return NOTIONAL * price / entry * COST_BPS / 10_000


def _fill(kind, trade):
    side = "entered_at" if kind == "open" else "exited_at"
    entry, price = trade["entry_usd"], trade["entry_usd" if kind == "open" else "exit_usd"]
    return {
        "symbol": SYMBOL,
        "ts": trade[side],
        "kind": kind,
        "fill_price": price,
        "qty": NOTIONAL / entry,
        "cost_usd": _cost(entry, price),
        "reason": "above_sma200" if kind == "open" else trade["reason"],
    }


def _book(book, state, bars):
    trades, held = book["trades"], book["open"]
    fills = [_fill(kind, trade) for trade in trades for kind in ("open", "close")]
    closed = [
        {
            "symbol": SYMBOL,
            "closed_at": trade["exited_at"],
            "net_pnl_usd": net(trade["entry_usd"], trade["exit_usd"], COST_BPS),
        }
        for trade in trades
    ]
    capital, price = book["initial_usd"], state["price_usd"]
    # One mark per completed hour: closed results plus the open position as if it were sold then.
    span = bars[(bars.ts >= pd.Timestamp(state["start"])) & (bars.ts < pd.Timestamp(state["as_of"]))]
    ends = span.ts + pd.Timedelta(hours=1)
    equity = pd.Series(float(capital), index=span.index)
    for trade in trades:
        entered, exited = pd.Timestamp(trade["entered_at"]), pd.Timestamp(trade["exited_at"])
        inside = (span.ts >= entered) & (span.ts < exited)
        equity[inside] += net(trade["entry_usd"], span.close[inside], COST_BPS)
        # A sale happens at the open of its bar, or inside it for a stop, so that bar already ends in cash.
        equity[span.ts >= exited] += net(trade["entry_usd"], trade["exit_usd"], COST_BPS)
    positions, pending = {}, 0.0
    if held:
        fills.append(_fill("open", held))
        inside = span.ts >= pd.Timestamp(held["entered_at"])
        equity[inside] += net(held["entry_usd"], span.close[inside], COST_BPS)
        pending = _cost(held["entry_usd"], price)
        positions[SYMBOL] = {
            "opened_at": held["entered_at"],
            "qty": NOTIONAL / held["entry_usd"],
            "avg_price": held["entry_usd"],
            "last_price": price,
        }
    marks = [{"ts": state["start"], "equity": capital}]
    marks += [{"ts": at.isoformat(), "equity": float(value)} for at, value in zip(ends, equity, strict=True)]
    return {
        "account_id": book["account_id"],
        "strategy": book["account_id"],
        "initial_usd": capital,
        "equity_history": marks,
        "fills": fills,
        "closed_trades": closed,
        "positions": positions,
        "rejections": {},
        "exit_cost_usd": pending,
        "cost_bps_per_side": COST_BPS,
    }


def adapt(state, bars):
    return state | {"portfolios": [_book(book, state, bars) for book in state["portfolios"]]}


def _check(decision):
    return {
        "id": "price",
        "label": "Bitcoin cerró el día por encima de su promedio de 200 días",
        "value": decision["close"],
        "target": decision["sma200"],
        "op": ">",
        "pass": decision["sma200"] is not None and decision["close"] > decision["sma200"],
    }


def _closed_at(decision):
    """A decision is stamped with the opening of the day's last hourly bar."""
    return (pd.Timestamp(decision["at"]) + pd.Timedelta(hours=1)).isoformat()


def reasoning(state):
    board, groups = [], {}
    for book in state["portfolios"]:
        name = book["account_id"]
        history = [
            {
                "at": _closed_at(row),
                "passed": int(_check(row)["pass"]),
                "verdict": "no_data" if row["sma200"] is None else VERDICTS[row["action"]],
            }
            for row in book["decisions"][-HISTORY:]
        ]
        if history:
            last = history[-1]
            board.append(
                {
                    "family": name,
                    "symbol": SYMBOL,
                    "at": last["at"],
                    "verdict": last["verdict"],
                    "checks": [_check(book["decisions"][-1])],
                    "history": history,
                }
            )
        rows = [(_closed_at(row), KINDS[row["action"]], row["reason"], None) for row in book["decisions"]]
        rows += [(trade["entered_at"], "buy", "above_sma200", None) for trade in book["trades"]]
        rows += [(trade["exited_at"], "sell", trade["reason"], None) for trade in book["trades"]]
        if book["open"]:
            rows.append((book["open"]["entered_at"], "buy", "above_sma200", book["stop_usd"]))
        for row in rows:
            groups.setdefault(row, []).append(name)
    events = [
        {
            "id": "|".join(map(str, key)),
            "at": key[0],
            "symbol": SYMBOL,
            "kind": key[1],
            "reason": key[2],
            "stop": key[3],
            "target": None,
            "versions": versions,
        }
        for key, versions in groups.items()
    ]
    events.sort(key=lambda row: (row["at"], row["id"]), reverse=True)
    return {
        "state": "ready",
        "detail": None,
        "as_of": state["as_of"],
        "verified": None,
        "board": board,
        "events": events,
        "events_total": len(events),
        "stale": False,
    }
