"""Read-only price bars and simulated fills of the crypto paper run, for the Vela chart page.

Reads the atomically replaced checkpoint and feed files. It never opens the journal, so it takes no lock
that the running worker could wait on.
"""

import re
from pathlib import Path

import pandas as pd
from fastapi import APIRouter, HTTPException

from quant_ai.api.phase7 import _label, _read, _root

router = APIRouter(prefix="/api/coin-charts")


def _run():
    root = _root()
    state, _ = _read(root / "state.json")
    schedule, _ = _read(root / "schedule.json")
    if state is None or not schedule or "feed" not in schedule:
        return None, None
    return state, Path(schedule["feed"])


def _symbols(feed):
    return sorted(path.stem.replace("-", "/") for path in feed.glob("*-USD.parquet"))


def _fills(state):
    rows = []
    for book in state["portfolios"]:
        closed = {(trade["symbol"], trade["closed_at"]): trade for trade in book["closed_trades"]}
        for index, fill in enumerate(book["fills"]):
            trade = closed.get((fill["symbol"], fill["ts"])) if fill["kind"] == "close" else None
            rows.append(
                {
                    "id": f"{book['account_id']}:{index}",
                    "symbol": fill["symbol"],
                    "ts": fill["ts"],
                    "side": "buy" if fill["kind"] == "open" else "sell",
                    "price": fill["fill_price"],
                    "qty": fill["qty"],
                    "cost_usd": fill["cost_usd"],
                    "reason": fill["reason"],
                    "version": book["strategy"],
                    "capital": book["initial_usd"],
                    "net_pnl_usd": trade["net_pnl_usd"] if trade else None,
                }
            )
    return sorted(rows, key=lambda row: (pd.Timestamp(row["ts"]), row["id"]))


@router.get("")
def overview():
    state, feed = _run()
    if state is None:
        return {"available": False}
    return {
        "available": True,
        "label": _label(state),
        "simulated_clock": bool(state.get("simulated_clock")),
        "start": state["start"],
        "as_of": state["as_of"],
        "symbols": _symbols(feed),
        "versions": sorted({book["strategy"] for book in state["portfolios"]}),
        "capitals": sorted({book["initial_usd"] for book in state["portfolios"]}),
        "fills": _fills(state),
    }


@router.get("/bars")
def bars(symbol: str):
    return read_bars(_run()[1], symbol)


def read_bars(feed, symbol):
    if feed is None or not re.fullmatch(r"[A-Z0-9]{1,10}/USD", symbol):
        raise HTTPException(404, "Coin unavailable")
    return bar_rows(feed / f"{symbol.replace('/', '-')}.parquet", symbol)


def bar_rows(path, symbol):
    try:
        frame = pd.read_parquet(path)
    except FileNotFoundError:
        raise HTTPException(404, "Coin unavailable") from None
    except (OSError, ValueError):
        raise HTTPException(503, "Price feed unavailable") from None
    stamps = pd.to_datetime(frame["ts"], utc=True)
    return {
        "symbol": symbol,
        "bars": [
            {"time": int(ts.timestamp() * 1000), "open": o, "high": h, "low": lo, "close": c, "volume": v}
            for ts, o, h, lo, c, v in zip(
                stamps,
                *(frame[name].astype(float) for name in ("open", "high", "low", "close", "volume")),
                strict=True,
            )
        ],
    }
