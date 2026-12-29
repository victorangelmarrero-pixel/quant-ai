"""Read committed paper artifacts and local quote comparisons."""

import hashlib
import json
import os
from datetime import UTC, datetime
from pathlib import Path

from fastapi import APIRouter, HTTPException

from quant_ai.dashboard.sources import data_dir
from quant_ai.phase7.profiles import CRYPTO, CRYPTO_MULTI, MULTI_ROOT
from quant_ai.phase7.quotes import summary

router = APIRouter(prefix="/api/phase7")


def _root():
    configured = os.environ.get("QUANT_AI_PHASE7_ROOT")
    if configured:
        return Path(configured)
    paper = data_dir() / "paper"
    multi = paper / MULTI_ROOT.name
    return multi if (multi / "state.json").is_file() else paper / "phase7"


def _read(path):
    try:
        payload = path.read_bytes()
        return json.loads(payload), hashlib.sha256(payload).hexdigest()
    except FileNotFoundError:
        return None, None
    except (ValueError, OSError):
        raise HTTPException(503, "Phase 7 artifact unavailable") from None


def _label(state):
    return "SIMULATED REHEARSAL" if state.get("simulated_clock") else "PAPER EXPERIMENT"


def _portfolio(book, health):
    curve = book["equity_history"]
    peak, drawdown = book["initial_usd"], 0.0
    for row in curve:
        peak = max(peak, row["equity"])
        drawdown = max(drawdown, 1 - row["equity"] / peak)
    equity = curve[-1]["equity"]
    return {
        "id": book["account_id"],
        "capital": book["initial_usd"],
        "variant": book["strategy"],
        "classification": "VALIDATED GATE" if book["strategy"] == "validated" else "EXPERIMENTAL",
        "status": "halted" if book.get("halted") else health.get("status", "unavailable"),
        "equity": equity,
        "net_return": equity / book["initial_usd"] - 1,
        "max_drawdown": drawdown,
        "trades": len(book["closed_trades"]),
    }


@router.get("/portfolios")
def portfolios():
    root = _root()
    state, _ = _read(root / "state.json")
    if state is None:
        return {"available": False, "portfolios": []}
    health, _ = _read(root / "health.json")
    return {
        "available": True,
        "label": _label(state),
        "as_of": state["as_of"],
        "portfolios": [_portfolio(book, health or {}) for book in state["portfolios"]],
    }


@router.get("/portfolios/{identifier}")
def portfolio(identifier: str):
    root = _root()
    state, _ = _read(root / "state.json")
    if state:
        for book in state["portfolios"]:
            if book["account_id"] == identifier:
                health, _ = _read(root / "health.json")
                return _portfolio(book, health or {}) | {
                    "label": _label(state),
                    "equity_curve": book["equity_history"],
                    "ledger": [{"quote_source": "ASSUMED"} | fill for fill in book["fills"]],
                    "closed_trades": book["closed_trades"],
                    "rejections": book["rejections"],
                }
    raise HTTPException(404, "Phase 7 portfolio unavailable")


@router.get("/benchmarks")
def benchmarks():
    root = _root()
    state, checkpoint = _read(root / "state.json")
    report, _ = _read(root / "report.json")
    if state is None or report is None or report.get("checkpoint_sha256") != checkpoint:
        return {"available": False}
    return {
        "available": True,
        "label": _label(state),
        "start": report["start"],
        "end": report["end"],
        "method": report["benchmark_method"],
        "benchmarks": report["benchmarks"],
        "portfolios": {key: row["excess_returns"] for key, row in report["portfolios"].items()},
    }


@router.get("/quotes")
def quote_comparison():
    root = _root()
    multi = root.name == MULTI_ROOT.name
    if not multi and root.resolve() != (data_dir() / "paper/phase7").resolve():
        state, _ = _read(root / "state.json")
        multi = (state or {}).get("market") == CRYPTO_MULTI.name
    if multi:
        schedule, _ = _read(root / "schedule.json")
        directory = Path(schedule["quote_dir"]) if schedule and "quote_dir" in schedule else root / "quotes"
        symbols = CRYPTO_MULTI.symbols
    else:
        directory, symbols = data_dir() / "quotes", CRYPTO.symbols
    rows = summary(directory, symbols, datetime.now(UTC))
    return {"available": bool(rows), "quotes": rows}


@router.get("/health")
def health():
    payload, _ = _read(_root() / "health.json")
    if payload is None:
        return {"available": False, "status": "unavailable"}
    return payload | {"available": True, "label": _label(payload)}
