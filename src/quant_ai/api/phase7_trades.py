"""Read-only trade views over the verified Phase 7 journal."""

import csv
import io
import json
import os
from collections import defaultdict
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, time
from math import fsum
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import JSONResponse, Response
from pydantic import AwareDatetime, BaseModel, Field, model_validator

from quant_ai.api.phase7 import _root
from quant_ai.phase7.journal import Journal
from quant_ai.phase7.reconcile import reconcile

router = APIRouter(prefix="/api/phase7")

Source = Literal["forward", "rehearsal", "backtest"]
Outcome = Literal["win", "loss", "breakeven", "open"]
Sort = Literal[
    "entry_ts", "exit_ts", "portfolio", "capital", "strategy", "asset", "direction",
    "outcome", "source", "net_pnl_usd", "cost_usd",
]
SOURCES = ("forward", "rehearsal", "backtest")
LABELS = {
    "forward": "Forward paper",
    "rehearsal": "Simulated rehearsal",
    "backtest": "Historical backtest",
}
COST_FIELDS = ("spread_usd", "slippage_usd", "fee_usd", "funding_usd", "borrow_usd")


class Filters(BaseModel):
    portfolio: str | None = None
    capital: float | None = Field(None, gt=0, allow_inf_nan=False)
    strategy: str | None = None
    asset: str | None = None
    start: AwareDatetime | date | None = None
    end: AwareDatetime | date | None = None
    direction: Literal["long", "short"] | None = None
    outcome: Outcome | None = None
    source: Source | None = None
    q: str = Field("", max_length=200)
    sort: Sort = "entry_ts"
    order: Literal["asc", "desc"] = "desc"

    @model_validator(mode="after")
    def date_order(self):
        if self.start and self.end and _bound(self.start) > _bound(self.end, end=True):
            raise ValueError("start must be at or before end")
        return self


def _bound(value, *, end=False):
    if isinstance(value, datetime):
        return value
    return datetime.combine(value, time.max if end else time.min, UTC)


def _stamp(value):
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("journal timestamp must include an offset")
    return parsed


def _journal(root):
    return Journal(root, os.getenv("QUANT_AI_PHASE7_JOURNAL_DIR"), os.getenv("QUANT_AI_PHASE7_ANCHORS_DIR"))


def _state(root):
    try:
        value = json.loads((root / "state.json").read_bytes())
    except FileNotFoundError:
        return None
    if not isinstance(value, dict):
        raise ValueError("checkpoint must be a JSON object")
    return value


def _check_commit(journal, records, state):
    checkpoint = state["journal"]
    if checkpoint["pending"] is not False:
        raise ValueError("journal commit is pending")
    if journal.checkpoint_suffix(records, checkpoint):
        raise ValueError("journal truncated after a completed checkpoint")


def _record_source(row, state):
    explicit = row.get("source")
    digest = row.get("config_digest")
    if state and isinstance(digest, str) and digest == state.get("configuration"):
        clock = state.get("simulated_clock")
        if type(clock) is not bool:
            raise ValueError("worker source unavailable")
        source = "rehearsal" if clock else "forward"
        if explicit is not None and explicit != source:
            raise ValueError("trade source conflicts with the worker checkpoint")
        return source
    if explicit in SOURCES:
        return explicit
    raise ValueError("trade source unavailable")


def _scope(row):
    return row.get("config_digest"), row.get("portfolio")


def _index(records, state):
    """Join fills by trade ID and accounting by the following snapshot in the same book."""
    events = {record["event_id"]: record for record in records}
    openings, pending, active = {}, defaultdict(list), {}
    trades = {}
    fill_sources = {}
    book_sources = defaultdict(set)
    for record in records:
        if record["kind"] == "fill":
            row = record["payload"]
            source = _record_source(row, state)
            fill_sources[record["event_id"]] = source
            book_sources[_scope(row)].add(source)

    for record in records:
        kind, row = record["kind"], record["payload"]
        scope = _scope(row)
        source = fill_sources.get(record["event_id"], row.get("source"))
        if source is None and len(book_sources[scope]) == 1:
            source = next(iter(book_sources[scope]))
        account = (*scope, source)
        if kind == "accounting" and row["action"] == "opening":
            openings[account] = record
        elif kind == "accounting" and row["action"] == "snapshot":
            for leg in pending.pop(account, []):
                leg["accounting"] = record
        elif kind == "signal" and row["reason"] == "adaptive_bracket":
            for trade in active.get((*scope, row["asset"]), {}).values():
                if source == trade["source"]:
                    trade["bracket_updates"].append(record)
        elif kind == "fill":
            identifier = row["trade_id"]
            asset_scope = (*scope, row["asset"])
            order_record = events[row["order_id"]]
            if order_record["kind"] != "order" or order_record["payload"].get("trade_id") != identifier:
                raise ValueError("fill references an inconsistent order")
            signal = _reference(events, row.get("signal_id"), "signal")
            leg = {
                "observation": _reference(events, row.get("observation_id"), "observation"),
                "signal_observation": _reference(
                    events, signal["payload"].get("observation_id") if signal else None, "observation"
                ),
                "signal": signal,
                "order": order_record,
                "fill": record,
                "accounting": None,
            }
            pending[account].append(leg)
            side = row["side"]
            direction = row["direction"]
            if side not in {"buy", "sell"} or direction not in {"long", "short"}:
                raise ValueError("invalid fill side or trade direction")
            if (side, direction) in {("buy", "long"), ("sell", "short")}:
                if identifier in trades:
                    raise ValueError("duplicate trade entry")
                trades[identifier] = {
                    "source": source, "opening": openings.get(account), "entry": leg,
                    "exit": None, "bracket_updates": [],
                }
                active.setdefault(asset_scope, {})[identifier] = trades[identifier]
            else:
                trade = active[asset_scope].pop(identifier)
                entry = trade["entry"]["fill"]["payload"]
                if trade["source"] != source or row.get("entry_fill_id") != entry["fill_id"]:
                    raise ValueError("exit references an inconsistent trade entry")
                trade["exit"] = leg
    return trades, events


def _reference(events, identifier, kind):
    if identifier is None:
        return None
    record = events.get(identifier)
    if record is None or record["kind"] != kind:
        raise ValueError(f"unavailable linked {kind} record")
    return record


def _cost(row):
    return fsum((row["cost_usd"], row.get("funding_usd", 0), row.get("borrow_usd", 0)))


def _trade_row(identifier, trade):
    entry = trade["entry"]["fill"]["payload"]
    exit_fill = trade["exit"]["fill"]["payload"] if trade["exit"] else None
    gross = exit_fill["gross_pnl_usd"] if exit_fill else None
    net = exit_fill["net_pnl_usd"] if exit_fill else None
    opening = trade["opening"]["payload"] if trade["opening"] else {}
    source = trade["source"]
    return {
        "trade_id": identifier,
        "portfolio": entry["portfolio"],
        "capital": opening.get("initial_cash", entry.get("starting_capital_usd")),
        "strategy": entry["strategy"],
        "asset": entry["asset"],
        "direction": entry["direction"],
        "source": source,
        "source_label": LABELS[source],
        "outcome": "open" if net is None else "win" if net > 0 else "loss" if net < 0 else "breakeven",
        "entry_ts": _stamp(entry["fill_ts"]).astimezone(UTC).isoformat(),
        "exit_ts": _stamp(exit_fill["fill_ts"]).astimezone(UTC).isoformat() if exit_fill else None,
        "entry_price": entry["simulated_price"],
        "exit_price": exit_fill["simulated_price"] if exit_fill else None,
        "entry_reason": entry["reason"],
        "exit_reason": exit_fill["reason"] if exit_fill else None,
        "gross_pnl_usd": gross,
        "net_pnl_usd": net,
        "cost_usd": fsum(_cost(leg) for leg in (entry, exit_fill) if leg),
        "entry_price_basis": entry["price_basis"],
        "exit_price_basis": exit_fill["price_basis"] if exit_fill else None,
    }


@contextmanager
def _verified_records() -> Iterator:
    root = _root()
    journal = _journal(root)
    try:
        with journal.locked() as (_, records):
            yield root, journal, records, journal.check_anchors(records)
    except FileNotFoundError:
        journal.check_anchors([])
        if "journal" in (_state(root) or {}):
            raise ValueError("journal missing after a worker commit") from None
        raise


def _dataset():
    try:
        with _verified_records() as (root, journal, records, _):
            state = _state(root)
            if state is not None:
                _check_commit(journal, records, state)
            trades, events = _index(records, state)
            rows = [_trade_row(identifier, trade) for identifier, trade in trades.items()]
            return journal.head(records), rows, trades, events
    except FileNotFoundError:
        return None, [], {}, {}
    except (OSError, ValueError, KeyError, TypeError, OverflowError):
        raise HTTPException(503, "Phase 7 trade journal could not be verified or read") from None


def _select(rows, filters):
    start = _bound(filters.start) if filters.start else None
    end = _bound(filters.end, end=True) if filters.end else None
    fields = ("portfolio", "capital", "strategy", "asset", "direction", "outcome", "source")
    terms = filters.q.casefold().split()
    matches = []
    for row in rows:
        if any(
            (row[key].casefold() if isinstance(row[key], str) else row[key])
            != (value.casefold() if isinstance(value, str) else value)
            for key in fields
            if (value := getattr(filters, key)) is not None
        ):
            continue
        stamp = _stamp(row["entry_ts"])
        if (start and stamp < start) or (end and stamp > end):
            continue
        haystack = " ".join(str(value) for value in row.values() if value is not None).casefold()
        if all(term in haystack for term in terms) or all(term in haystack.replace("_", " ") for term in terms):
            matches.append(row)

    matches.sort(key=lambda row: row["trade_id"])
    present = [row for row in matches if row[filters.sort] is not None]
    present.sort(
        key=lambda row: _stamp(row[filters.sort]) if filters.sort.endswith("_ts") else row[filters.sort],
        reverse=filters.order == "desc",
    )
    return present + [row for row in matches if row[filters.sort] is None]


def _summary(rows):
    summaries = {}
    for source in SOURCES:
        group = [row for row in rows if row["source"] == source]
        closed = [row for row in group if row["outcome"] != "open"]
        wins = sum(row["outcome"] == "win" for row in closed)
        summaries[source] = {
            "count": len(group),
            "closed": len(closed),
            "open": len(group) - len(closed),
            "wins": wins,
            "losses": sum(row["outcome"] == "loss" for row in closed),
            "breakeven": sum(row["outcome"] == "breakeven" for row in closed),
            "win_rate": wins / len(closed) if closed else None,
            "net_pnl_usd": fsum(row["net_pnl_usd"] for row in closed),
            "cost_usd": fsum(row["cost_usd"] for row in group),
        }
    return summaries


class PageQuery(Filters):
    page: int = Field(1, ge=1)
    limit: int = Field(50, ge=1, le=250)


class ExportQuery(Filters):
    format: Literal["csv", "json"] = "csv"


@router.get("/trades")
def list_trades(filters: Annotated[PageQuery, Query()]):
    journal, rows, _, _ = _dataset()
    matches = _select(rows, filters)
    options = {
        key: sorted({row[key] for row in rows if row[key] is not None})
        for key in ("portfolio", "capital", "strategy", "asset")
    }
    offset = (filters.page - 1) * filters.limit
    return {
        "available": journal is not None, "journal": journal, "items": matches[offset:offset + filters.limit],
        "total": len(matches), "page": filters.page, "limit": filters.limit, "options": options,
        "summaries": _summary(matches),
    }


def _csv_cell(value):
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


@router.get("/trades/export")
def export_trades(filters: Annotated[ExportQuery, Query()]):
    journal, rows, _, _ = _dataset()
    matches = _select(rows, filters)
    headers = {"Content-Disposition": f'attachment; filename="phase7-trades.{filters.format}"'}
    if filters.format == "json":
        return JSONResponse({"journal": journal, "items": matches, "summaries": _summary(matches)}, headers=headers)
    fields = (
        "trade_id", "portfolio", "capital", "strategy", "asset", "direction", "source", "source_label",
        "outcome", "entry_ts", "exit_ts", "entry_price", "exit_price", "entry_reason", "exit_reason",
        "gross_pnl_usd", "net_pnl_usd", "cost_usd", "entry_price_basis", "exit_price_basis",
    )
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(fields)
    writer.writerows([_csv_cell(row[field]) for field in fields] for row in matches)
    return Response(stream.getvalue(), media_type="text/csv", headers=headers)


@router.get("/trades/markers")
def trade_markers(asset: str, portfolio: str | None = None, source: Source | None = None):
    _, rows, trades, _ = _dataset()
    markers = []
    choices = set()
    for row in rows:
        if row["asset"].casefold() != asset.casefold():
            continue
        choices.add((row["source"], row["portfolio"]))
        if (portfolio is not None and row["portfolio"] != portfolio) or (source and row["source"] != source):
            continue
        for name in ("entry", "exit"):
            leg = trades[row["trade_id"]][name]
            if leg is None:
                continue
            fill = leg["fill"]["payload"]
            reason = fill["reason"]
            kind = (
                "stop" if reason in {"stop", "stop_gap", "stop_loss"}
                else "take-profit" if reason in {"target", "target_gap", "take_profit"}
                else fill["side"].upper()
            )
            markers.append({
                "trade_id": row["trade_id"], "asset": row["asset"], "portfolio": row["portfolio"],
                "source": row["source"], "source_label": row["source_label"], "leg": name,
                "kind": kind, "side": fill["side"].upper(), "timestamp": row[f"{name}_ts"],
                "price": fill["simulated_price"], "reason": reason, "net_pnl_usd": row["net_pnl_usd"],
                "price_basis": fill["price_basis"],
            })
    markers.sort(key=lambda marker: (_stamp(marker["timestamp"]), marker["trade_id"], marker["leg"]))
    return {
        "asset": asset,
        "portfolios": [
            {"source": fixture_source, "source_label": LABELS[fixture_source], "portfolio": identifier}
            for fixture_source, identifier in sorted(choices, key=lambda key: (SOURCES.index(key[0]), key[1]))
        ],
        "markers": markers,
    }


@router.get("/trades/{trade_id}")
def trade_detail(trade_id: str):
    _, rows, trades, events = _dataset()
    if trade_id not in trades:
        raise HTTPException(404, "Phase 7 trade unavailable")
    trade = trades[trade_id]
    updates = [
        {"signal": signal, "observation": events.get(signal["payload"].get("observation_id"))}
        for signal in trade["bracket_updates"]
    ]
    return next(row for row in rows if row["trade_id"] == trade_id) | {
        "opening": trade["opening"], "entry": trade["entry"], "exit": trade["exit"],
        "bracket_updates": updates,
        "costs": {
            field: fsum(trade[leg]["fill"]["payload"][field] for leg in ("entry", "exit") if trade[leg])
            for field in COST_FIELDS
        },
    }


@router.get("/verify")
def verify():
    chain = {"status": "unavailable", "count": None, "head": None, "anchors_checked": None}
    reconciliation = {"status": "unavailable", "portfolios": None, "error_count": None, "errors": []}
    try:
        with _verified_records() as (root, journal, records, anchors):
            chain = {"status": "verified", "anchors_checked": anchors} | journal.head(records)
            try:
                if _state(root) is not None:
                    # Hold the same shared lock while the reconciler reopens the journal and checks mirrors.
                    count, errors = reconcile(root, journal)
                    reconciliation = {
                        "status": "failed" if errors else "passed", "portfolios": count,
                        "error_count": len(errors), "errors": errors[:20],
                    }
            except (OSError, ValueError, KeyError, TypeError):
                reconciliation |= {"status": "failed", "error_count": 1, "errors": ["Reconciliation unavailable"]}
    except FileNotFoundError:
        pass
    except (OSError, ValueError):
        chain["status"] = "failed"
    return {"chain": chain, "reconciliation": reconciliation}
