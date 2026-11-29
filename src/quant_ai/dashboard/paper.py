"""Isolated SIMULATED paper account (JSON ledger under data/paper/).

Shares nothing with research databases or any broker. Real-money execution does not exist
in this module: there is no network code, no credentials, and `LIVE_ENABLED` is a constant False.
Deposits are only ever recorded manually by the user; nothing here initiates a transfer.
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

LIVE_ENABLED = False  # visibly disabled until explicit authorisation (Phase 7+)
MIN_ORDER_USD = 1.0
DEFAULT_COST_BPS = 8.0  # ASSUMPTION: spread+slippage per side, not measured
STALE_BLOCKS = {"stale", "unavailable"}


class PaperError(ValueError):
    """An order or action was refused (fail closed)."""


@dataclass
class Order:
    symbol: str
    side: str  # "long" | "short"
    notional_usd: float
    price: float
    price_ts: str
    strategy: str = "manual"
    rationale: str = "manual order entered by the user"
    stop: float | None = None
    target: float | None = None
    leverage: int = 1


def _now() -> str:
    return datetime.now(UTC).isoformat()


def new_account(initial: float = 100.0, account_id: str = "paper-main") -> dict:
    if not initial > 0:
        raise PaperError("initial balance must be positive")
    now = _now()
    return {
        "schema": 1,
        "account_id": account_id,
        "mode": "paper",
        "label": "SIMULATED - not real money",
        "created_at": now,
        "initial_usd": float(initial),
        "cost_bps_per_side": DEFAULT_COST_BPS,
        "cash": float(initial),
        "contributions": [],  # manual deposits only
        "positions": {},
        "orders": [],
        "fills": [],
        "closed_trades": [],
        "activity": [{"ts": now, "event": "account_created", "detail": f"${initial:,.2f} simulated"}],
        "equity_history": [{"ts": now, "equity": float(initial), "deposited": float(initial)}],
    }


def path_for(root: Path, account_id: str = "paper-main") -> Path:
    return Path(root) / "paper" / f"{account_id}.json"


def load(root: Path, account_id: str = "paper-main") -> dict | None:
    try:
        return json.loads(path_for(root, account_id).read_text())
    except (OSError, ValueError):
        return None


def save(root: Path, acct: dict) -> None:
    p = path_for(root, acct["account_id"])
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=p.parent, suffix=".tmp")
    with os.fdopen(fd, "w") as fh:
        json.dump(acct, fh, indent=1)
    os.replace(tmp, p)


def total_deposited(acct: dict) -> float:
    return acct["initial_usd"] + sum(c["amount"] for c in acct["contributions"])


def deposit(acct: dict, amount: float, note: str = "manual contribution") -> None:
    if not (amount > 0):
        raise PaperError("deposit must be positive")
    acct["cash"] += float(amount)
    acct["contributions"].append({"ts": _now(), "amount": float(amount), "note": note})
    acct["activity"].append({"ts": _now(), "event": "deposit", "detail": f"${amount:,.2f} (manual)"})


def mark(acct: dict, prices: dict[str, float]) -> dict:
    """Mark to market. A position with no price keeps its entry value and is flagged."""
    upnl, exposure, missing = 0.0, 0.0, []
    for sym, p in acct["positions"].items():
        px = prices.get(sym)
        if px is None or not px > 0:
            missing.append(sym)
            px = p["avg_price"]
        sign = 1 if p["side"] == "long" else -1
        p["last_price"] = px
        p["unrealized_usd"] = sign * p["qty"] * (px - p["avg_price"])
        upnl += p["unrealized_usd"]
        exposure += p["qty"] * px
    committed = sum(p["margin_usd"] for p in acct["positions"].values())
    equity = acct["cash"] + committed + upnl
    realized = sum(t["net_pnl_usd"] for t in acct["closed_trades"])
    return {
        "equity": equity,
        "cash": acct["cash"],
        "committed": committed,
        "buying_power": acct["cash"],  # 1x only: leverage orders are refused in paper v1
        "unrealized": upnl,
        "realized": realized,
        "exposure": exposure,
        "deposited": total_deposited(acct),
        "net_trading_pnl": equity - total_deposited(acct),
        "missing_prices": missing,
    }


def record_equity(acct: dict, prices: dict[str, float]) -> dict:
    m = mark(acct, prices)
    acct["equity_history"].append({"ts": _now(), "equity": m["equity"], "deposited": m["deposited"]})
    return m


def check_order(acct: dict, o: Order, *, freshness: str, kill_switch: str) -> list[str]:
    """Fail-closed pre-trade checks. Returns the list of refusal reasons (empty = acceptable)."""
    why = []
    if LIVE_ENABLED:  # pragma: no cover - constant
        why.append("live_flag_must_be_false")
    if kill_switch != "clear":
        why.append(f"kill_switch_{kill_switch.lower()}")
    if freshness in STALE_BLOCKS:
        why.append(f"data_{freshness}")
    if o.side not in ("long", "short"):
        why.append("invalid_side")
    if o.side == "short":
        why.append("short_not_supported")  # ASSUMPTION: shorts unavailable until broker verified
    if o.leverage != 1:
        why.append("leverage_not_enabled_in_paper_v1")
    if not (o.price > 0) or o.price != o.price:
        why.append("invalid_price")
    if o.notional_usd < MIN_ORDER_USD:
        why.append("below_min_order")
    if o.symbol in acct["positions"]:
        why.append("position_already_open")
    cost = o.notional_usd * acct["cost_bps_per_side"] / 1e4
    if o.notional_usd + cost > acct["cash"] + 1e-9:
        why.append("insufficient_cash")
    if o.stop is not None and o.side == "long" and not 0 < o.stop < o.price:
        why.append("stop_must_be_below_entry")
    if o.target is not None and o.side == "long" and not o.target > o.price:
        why.append("target_must_be_above_entry")
    return why


def submit(acct: dict, o: Order, *, freshness: str, kill_switch: str) -> dict:
    """Simulated market fill at the supplied price plus the assumed per-side cost."""
    reasons = check_order(acct, o, freshness=freshness, kill_switch=kill_switch)
    ts = _now()
    base = {
        "ts": ts,
        "symbol": o.symbol,
        "side": o.side,
        "notional_usd": o.notional_usd,
        "strategy": o.strategy,
    }
    if reasons:
        acct["orders"].append({**base, "status": "rejected", "reasons": reasons, "rationale": o.rationale})
        acct["activity"].append(
            {"ts": ts, "event": "order_rejected", "detail": f"{o.symbol}: {', '.join(reasons)}"}
        )
        raise PaperError(", ".join(reasons))
    bps = acct["cost_bps_per_side"]
    fill_price = o.price * (1 + bps / 1e4)
    cost = o.notional_usd * bps / 1e4
    qty = o.notional_usd / fill_price
    acct["cash"] -= o.notional_usd + 0.0  # cost is embedded in the worse fill price
    acct["positions"][o.symbol] = {
        "side": o.side,
        "qty": qty,
        "avg_price": fill_price,
        "margin_usd": o.notional_usd,
        "leverage": o.leverage,
        "stop": o.stop,
        "target": o.target,
        "liquidation_price": None,  # 1x long: no liquidation price
        "opened_at": ts,
        "price_ts": o.price_ts,
        "strategy": o.strategy,
        "rationale": o.rationale,
        "entry_cost_usd": cost,
        "financing_usd": 0.0,
    }
    acct["orders"].append({**base, "status": "filled", "fill_price": fill_price, "rationale": o.rationale})
    acct["fills"].append({**base, "fill_price": fill_price, "qty": qty, "cost_usd": cost, "kind": "open"})
    acct["activity"].append(
        {"ts": ts, "event": "fill", "detail": f"BUY {o.symbol} ${o.notional_usd:,.2f} @ {fill_price:,.4f}"}
    )
    return acct["positions"][o.symbol]


def close(acct: dict, symbol: str, price: float, reason: str) -> dict:
    p = acct["positions"].get(symbol)
    if p is None:
        raise PaperError("no such position")
    if not price > 0:
        raise PaperError("invalid price")
    bps = acct["cost_bps_per_side"]
    exit_px = price * (1 - bps / 1e4)
    proceeds = p["qty"] * exit_px
    exit_cost = p["qty"] * price * bps / 1e4
    gross = p["qty"] * (price - p["avg_price"])
    net = proceeds - p["margin_usd"]
    ts = _now()
    trade = {
        "symbol": symbol,
        "side": p["side"],
        "opened_at": p["opened_at"],
        "closed_at": ts,
        "entry_price": p["avg_price"],
        "exit_price": exit_px,
        "qty": p["qty"],
        "strategy": p["strategy"],
        "open_rationale": p["rationale"],
        "close_reason": reason,
        "leverage": p["leverage"],
        "expected_entry_cost_usd": p["entry_cost_usd"],
        "actual_exit_cost_usd": exit_cost,
        "financing_usd": p["financing_usd"],
        "gross_pnl_usd": gross,
        "net_pnl_usd": net,
    }
    acct["cash"] += proceeds
    del acct["positions"][symbol]
    acct["closed_trades"].append(trade)
    acct["fills"].append(
        {
            "ts": ts,
            "symbol": symbol,
            "side": "sell",
            "fill_price": exit_px,
            "qty": trade["qty"],
            "kind": "close",
            "reason": reason,
        }
    )
    acct["activity"].append({"ts": ts, "event": "close", "detail": f"{symbol} {reason}: net ${net:+,.2f}"})
    return trade


def apply_bar(acct: dict, symbol: str, high: float, low: float) -> str | None:
    """Trigger a stop/target from a completed bar. Stop wins when both are touched (conservative)."""
    p = acct["positions"].get(symbol)
    if p is None or p["side"] != "long":
        return None
    if p["stop"] is not None and low <= p["stop"]:
        close(acct, symbol, p["stop"], "stop_loss")
        return "stop_loss"
    if p["target"] is not None and high >= p["target"]:
        close(acct, symbol, p["target"], "take_profit")
        return "take_profit"
    return None
