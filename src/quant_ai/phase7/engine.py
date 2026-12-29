"""Replay immutable, completed hourly bars into isolated simulated accounts."""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile

import pandas as pd

from quant_ai.backtest import HISTORICAL
from quant_ai.backtest.adaptive_exits import TrailingATR
from quant_ai.backtest.engine import RAW, ExecutionQuote, MarketSeries, run_backtest
from quant_ai.backtest.validation import parameter_grid
from quant_ai.config import CapitalConfig, PortfolioConfig
from quant_ai.data.models import BAR_COLUMNS, Timeframe
from quant_ai.data.validation import row_integrity_mask
from quant_ai.modes import TradingMode
from quant_ai.phase7 import audit
from quant_ai.phase7.journal import Journal, sync_directory
from quant_ai.phase7.profiles import CRYPTO
from quant_ai.phase7.quotes import event_quotes
from quant_ai.risk import RiskEngine
from quant_ai.strategies import default_strategies

CONFIG_VERSION = 3
COST_VERSION = CRYPTO.cost_version
FEE_FLAG = CRYPTO.flags[0]
CAPITALS = (100, 250, 500, 1000, 5000)
SYMBOLS = CRYPTO.symbols
HOUR = pd.Timedelta(hours=1)
DURATION = 7 * pd.Timedelta(days=1)
MAX_FEED_DELAY = pd.Timedelta(minutes=10)
ASSUMED_EDGE_BPS = 500
POSITION_FRACTION = 0.15
HOLD = 7
COSTS = CRYPTO.costs
RISK_CONFIG = PortfolioConfig(profile="aggressive")


@dataclass(frozen=True)
class Variant:
    name: str
    strategy: object
    trailing: bool = False


def variants():
    yield Variant("validated", None)
    for strategy in default_strategies():
        for number, candidate in enumerate(parameter_grid(strategy)[:2], start=1):
            for trailing in (False, True):
                exit_name = "trailing-atr" if trailing else "fixed"
                yield Variant(f"{candidate.name}-{number}-{exit_name}", candidate, trailing)


def warmup_bars(policies=None):
    lookbacks = (v.strategy.warmup_bars for v in (variants() if policies is None else policies) if v.strategy)
    return max(30, max(lookbacks, default=0))


def _json(value):
    return json.dumps(value, sort_keys=True, allow_nan=False, default=lambda item: item.isoformat())


def write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        try:
            stream.write(_json(payload) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
            stream.close()
            os.replace(temp, path)
            sync_directory(path.parent)
        finally:
            temp.unlink(missing_ok=True)


def utc(value):
    stamp = pd.Timestamp(value)
    if stamp.tzinfo is None or pd.isna(stamp):
        raise ValueError("paper clock requires timezone-aware timestamps")
    return stamp.tz_convert("UTC")


def load_markets(feed: Path, at, profile=CRYPTO):
    sources = []
    for symbol, asset in profile.universe:
        bars = pd.read_parquet(feed / f"{symbol.replace('/', '-')}.parquet", columns=BAR_COLUMNS)
        if not isinstance(bars.ts.dtype, pd.DatetimeTZDtype) or str(bars.ts.dt.tz) != "UTC":
            raise ValueError(f"{symbol} feed needs UTC bar starts")
        if bars.ts.isna().any():
            raise ValueError(f"{symbol} feed contains a null timestamp")
        visible = bars.loc[bars.ts + HOUR <= at].reset_index(drop=True)
        sources.append(MarketSeries(symbol, asset, Timeframe.H1, visible, price_basis=RAW))
    return sources


def _prefix_id(markets, through):
    digest = hashlib.sha256()
    for market in markets:
        frame = market.bars.loc[market.bars.ts + HOUR <= through, BAR_COLUMNS]
        digest.update(market.symbol.encode())
        digest.update(pd.util.hash_pandas_object(frame, index=False).to_numpy().tobytes())
    return digest.hexdigest()


def _empty_book(identifier, capital, start, label):
    timestamp = start.isoformat()
    return {
        "schema": 1,
        "account_id": identifier,
        "mode": "paper",
        "label": label,
        "created_at": timestamp,
        "initial_usd": float(capital),
        "cash": float(capital),
        "cost_bps_per_side": COSTS.crypto.half_spread_bps + COSTS.crypto.slippage_bps,
        "fixed_commission_usd_per_side": COSTS.crypto.commission_usd,
        "contributions": [],
        "positions": {},
        "orders": [],
        "fills": [],
        "closed_trades": [],
        "activity": [{"ts": timestamp, "event": "account_created", "detail": f"${capital} simulated"}],
        "equity_history": [{"ts": timestamp, "equity": float(capital), "deposited": float(capital)}],
    }


def _paper_book(result, markets, book, profile=CRYPTO):
    opened, pairs, fills = {}, {}, []
    for fill in result.fills:
        row = {
            "ts": fill.at.isoformat(),
            "symbol": fill.symbol,
            "side": "long",
            "qty": fill.shares,
            "fill_price": fill.price,
            "fee_usd": fill.fee,
            "cost_usd": fill.costs,
            "notional_usd": fill.shares * fill.raw_price,
            "kind": "open" if fill.side == "buy" else "close",
            "reason": fill.reason,
            "phase": fill.phase,
            "quote_source": "ROBINHOOD" if fill.quote_received_at else "ASSUMED",
            "price_basis": "QUOTE_BACKED" if fill.quote_received_at else "ASSUMED",
            "quote_received_at": fill.quote_received_at.isoformat() if fill.quote_received_at else None,
            "cost_version": profile.cost_version,
            "flags": list(profile.flags),
        }
        if profile.session_based:
            cost = profile.asset_costs(fill.symbol)
            notional = row["notional_usd"]
            row.update(
                spread_usd=notional * cost.half_spread_bps / 10_000,
                slippage_usd=notional * cost.slippage_bps / 10_000,
            )
        fills.append(row)
        if fill.side == "buy":
            opened[fill.symbol] = fill
        else:
            entry = opened.pop(fill.symbol)
            pairs[fill.symbol, entry.at, fill.at] = (entry, fill)
    for trade in result.trades:
        entry, exit_fill = pairs[trade.symbol, trade.entry_at, trade.exit_at]
        book["closed_trades"].append(
            {
                "symbol": trade.symbol,
                "side": "long",
                "opened_at": trade.entry_at.isoformat(),
                "closed_at": trade.exit_at.isoformat(),
                "entry_price": entry.price,
                "exit_price": exit_fill.price,
                "qty": entry.shares,
                "strategy": trade.strategy,
                "open_rationale": entry.reason,
                "close_reason": trade.exit_reason,
                "entry_quote_source": "ROBINHOOD" if entry.quote_received_at else "ASSUMED",
                "exit_quote_source": "ROBINHOOD" if exit_fill.quote_received_at else "ASSUMED",
                "leverage": 1,
                "expected_entry_cost_usd": entry.costs,
                "actual_exit_cost_usd": exit_fill.costs,
                "financing_usd": 0.0,
                "gross_pnl_usd": trade.gross_pnl,
                "net_pnl_usd": trade.net_pnl,
            }
        )
    close = {market.symbol: market.bars.close.iloc[-1] for market in markets}
    for symbol, fill in opened.items():
        book["positions"][symbol] = {
            "side": "long",
            "qty": fill.shares,
            "avg_price": fill.price,
            "margin_usd": fill.shares * fill.price,
            "leverage": 1,
            "stop": None,
            "target": None,
            "liquidation_price": None,
            "opened_at": fill.at.isoformat(),
            "price_ts": fill.at.isoformat(),
            "strategy": book["strategy"],
            "rationale": fill.reason,
            "entry_cost_usd": fill.costs,
            "financing_usd": 0.0,
            "last_price": float(close[symbol]),
        }
    book["fills"] = fills
    book["orders"] = [fill | {"status": "filled", "strategy": book["strategy"]} for fill in fills]
    book["rejections"] = dict(result.rejections)
    book["halted"] = result.halted
    book["pending_symbols"] = list(result.pending_orders)
    if result.ledger:
        book["cash"] = result.ledger[-1].cash
        history = {item["ts"]: item for item in book["equity_history"]}
        for mark in result.ledger:
            timestamp = mark.at.isoformat()
            history[timestamp] = {"ts": timestamp, "equity": mark.equity, "deposited": book["initial_usd"]}
        book["equity_history"] = list(history.values())
    return book


def _portfolio(
    market_data, variant, capital, start, at, execution_quotes, simulated, results, profile=CRYPTO
):
    label = "VALIDATED GATE / SIMULATED" if variant.strategy is None else "EXPERIMENTAL / SIMULATED"
    if simulated:
        label += " REHEARSAL"
    book = _empty_book(f"{variant.name}-{capital}", capital, start, label)
    book["strategy"] = variant.name
    if profile.session_based:
        del book["cost_bps_per_side"]
        book["cost_bps_per_side_by_symbol"] = {
            symbol: (cost := profile.asset_costs(symbol)).half_spread_bps + cost.slippage_bps
            for symbol in profile.symbols
        }
    elif not profile.live_quotes:
        cost = profile.costs.crypto
        book["cost_bps_per_side"] = cost.half_spread_bps + cost.slippage_bps + cost.fee_bps
        book["fixed_commission_usd_per_side"] = cost.commission_usd
    if variant.strategy is None:
        book["rejections"] = {"no_qualifying_validation_evidence": 1}
        if not profile.session_based:
            book["equity_history"] = [
                {"ts": time.isoformat(), "equity": capital, "deposited": capital}
                for time in pd.date_range(start, at, freq="h")
            ]
        return book
    if profile.session_based and at == start:
        book.update(rejections={}, halted=False, pending_symbols=[])
        return book
    strategy = variant.strategy
    risk = RiskEngine(
        None,
        config=RISK_CONFIG,
        costs=profile.costs,
        mode=TradingMode.PAPER,
        net_gain_over_loss=profile.net_gain_over_loss,
        spread_reference_bps=profile.spread_reference_bps,
    )
    result = run_backtest(
        market_data,
        strategy,
        as_of=at,
        trade_start=start,
        costs=profile.costs,
        capital=CapitalConfig(
            starting_capital_usd=capital, max_position_pct_of_equity=15, fractional_assumed=profile.fractional
        ),
        flat_by_session_close=profile.session_based,
        defer_session_signals=profile.session_based,
        risk_engine=risk,
        position_usd=capital * POSITION_FRACTION,
        max_holding_bars=HOLD,
        risk_candidate_assumptions={
            (strategy.name, m.symbol, m.timeframe): ASSUMED_EDGE_BPS for m in market_data
        },
        exit_policy=TrailingATR() if variant.trailing else None,
        label=HISTORICAL,
        execution_quotes=execution_quotes if profile.live_quotes else {},
    )
    if result.rejections.get("risk_journal_unavailable") or (not profile.session_based and not result.ledger):
        raise ValueError("risk journal or completed portfolio ledger unavailable")
    results[book["account_id"]] = result
    return _paper_book(result, market_data, book, profile)


def _configuration(start, policies, simulations, profile=CRYPTO):
    ids = {
        "version": CONFIG_VERSION,
        "cost_version": profile.cost_version,
        "start": start.isoformat(),
        "symbols": profile.symbols,
        "capitals": CAPITALS if profile.capitals is None else profile.capitals,
        "hold": HOLD,
        "position_fraction": POSITION_FRACTION,
        "assumed_experimental_edge_bps": ASSUMED_EDGE_BPS,
        "costs": profile.costs.model_dump(),
        "risk": RISK_CONFIG.model_dump(mode="json"),
        "variants": [
            (v.name, v.trailing, v.strategy.params_dict() if v.strategy else None) for v in policies
        ],
        "simulated_clock": simulations,
    }
    if profile.session_based:
        ids.update(market=profile.name, fractional=profile.fractional, universe=profile.universe)
    if profile.catch_up:
        ids.update(market=profile.name, duration_hours=profile.duration // HOUR, catch_up=True)
    if profile.capitals is not None or not profile.live_quotes or profile.net_gain_over_loss:
        ids.update(
            market=profile.name,
            duration_ns=profile.duration.value,
            catch_up=profile.catch_up,
            live_quotes=profile.live_quotes,
            net_gain_over_loss=profile.net_gain_over_loss,
            spread_reference_bps=profile.spread_reference_bps,
            flags=profile.flags,
        )
    return hashlib.sha256(_json(ids).encode()).hexdigest()


def _check_markets(markets, start, at, warmup, profile=CRYPTO):
    if tuple(market.symbol for market in markets) != profile.symbols:
        raise ValueError("shared market universe differs from policy")
    first = start - warmup * HOUR
    required = pd.date_range(first, at - HOUR, freq="h")
    for market in markets:
        bars = market.bars
        if bars.empty or bars.ts.iloc[-1] != at - HOUR:
            raise ValueError(f"stale data for {market.symbol}")
        if not required.isin(bars.ts).all():
            raise ValueError(f"missing shared hourly coverage for {market.symbol}")
        if not bars.ts.is_monotonic_increasing or bars.ts.duplicated().any():
            raise ValueError(f"invalid timestamp ordering for {market.symbol}")
        if not bars.ts.eq(bars.ts.dt.floor("h")).all() or not row_integrity_mask(bars).all():
            raise ValueError(f"invalid OHLCV for {market.symbol}")


def tick(
    root,
    markets,
    start,
    observed,
    switch,
    *,
    simulated=False,
    quote_dir=None,
    journal_dir=None,
    anchors_dir=None,
    profile=CRYPTO,
    slot=None,
):
    """Advance exactly one completed tick and commit all portfolios together."""
    start, observed = utc(start), utc(observed)
    at = observed.floor("h") if slot is None else utc(slot)
    if slot is not None and (not profile.catch_up or at != at.floor("h") or at > observed):
        raise ValueError("paper tick requires a completed hour")
    try:
        journal = Journal(root, journal_dir, anchors_dir)
        with journal.locked(write=True) as (stream, records):
            journal.check_anchors(records)
            state = _commit_tick(
                root,
                markets,
                start,
                observed,
                at,
                switch,
                simulated,
                quote_dir,
                journal,
                stream,
                records,
                profile,
            )
            for book in state["portfolios"]:
                write_json(root / "portfolios" / f"{book['account_id']}.json", book)
            write_json(
                root / "health.json",
                {
                    "status": "complete" if at == start + profile.duration else "healthy",
                    "heartbeat": observed.isoformat(),
                    "as_of": at.isoformat(),
                    "portfolio_count": len(state["portfolios"]),
                    "simulated_clock": simulated,
                }
                | ({"late_hours": len(state["late_hours"])} if profile.catch_up else {}),
            )
            return state
    except Exception as exc:
        write_json(
            root / "health.json",
            {
                "status": "blocked",
                "heartbeat": observed.isoformat(),
                "reason": str(exc),
                "simulated_clock": simulated,
            },
        )
        raise


def _finish_checkpoint(journal, stream, records, state, state_path):
    checkpoint = state["journal"]
    journal.finish(stream, records, checkpoint)
    if checkpoint["pending"]:
        checkpoint["pending"] = False
        write_json(state_path, state)


def _commit_tick(
    root, markets, start, observed, at, switch, simulated, quote_dir, journal, stream, records, profile=CRYPTO
):
    if switch() != "clear":
        raise ValueError("paper kill switch engaged or unavailable")
    if start != start.floor("h") or at <= start or at > start + profile.duration:
        window = "28-day" if profile.catch_up else "seven-day"
        raise ValueError(f"outside configured {window} paper window")
    policies = tuple(variants())
    key = _configuration(start, policies, simulated, profile)
    state_path = root / "state.json"
    prior = json.loads(state_path.read_bytes()) if state_path.exists() else None
    last = utc(prior["as_of"]) if prior else start
    if prior:
        if prior.get("configuration") != key or prior.get("input_sha256") != _prefix_id(markets, last):
            raise ValueError("paper configuration or previously observed input changed")
        if "journal" not in prior:
            raise ValueError("pre-journal checkpoint requires a fresh paper root")
        _finish_checkpoint(journal, stream, records, prior, state_path)
    elif records:
        raise ValueError("journal already contains records without a paper checkpoint")
    late = not simulated and observed - at > MAX_FEED_DELAY
    if at > last and late and not profile.catch_up:
        raise ValueError("completed bar exceeded the allowed arrival delay")
    if at not in {last, last + HOUR}:
        raise ValueError("paper clock skipped a tick")
    _check_markets(markets, start, at, warmup_bars(policies), profile)
    if prior and at == last:
        return prior

    latest = (
        event_quotes(None if late else quote_dir, profile.symbols, (last, at))
        if profile.live_quotes
        else {last.isoformat(): {}, at.isoformat(): {}}
    )
    current_quotes = [
        {"at": when.isoformat(), "phase": phase, "quotes": latest[when.isoformat()]}
        for when, phase in ((last, "open"), (at, "close"))
    ]
    quote_inputs = (prior["quote_inputs"] if prior else []) + current_quotes
    execution_quotes = {
        (symbol, utc(event["at"]), event["phase"]): ExecutionQuote(
            row["bid"], row["ask"], utc(row["received_at"])
        )
        for event in quote_inputs
        for symbol, row in event["quotes"].items()
    }
    results = {}
    books = [
        _portfolio(markets, v, capital, start, at, execution_quotes, simulated, results, profile)
        for v in policies
        for capital in (CAPITALS if profile.capitals is None else profile.capitals)
    ]
    previous_books = {book["account_id"]: book for book in prior["portfolios"]} if prior else {}
    events = list(audit.observations(markets, current_quotes, key, observed.isoformat(), first=not prior))
    for book in books:
        identifier = book["account_id"]
        previous = previous_books.get(identifier)
        if previous:
            for field in ("fills", "closed_trades", "equity_history"):
                if book[field][: len(previous[field])] != previous[field]:
                    raise ValueError(f"paper replay rewrote committed {field}")
        events.extend(
            audit.portfolio_events(
                book,
                previous,
                results.get(identifier),
                quote_inputs,
                key,
                CONFIG_VERSION,
                start.isoformat(),
                last.isoformat(),
                at.isoformat(),
                profile.costs.crypto,
                profile.cost_version,
                profile.flags[0],
            )
        )
    journal.validate_new(records, events)
    state = {
        "version": CONFIG_VERSION,
        "cost_version": profile.cost_version,
        "configuration": key,
        "start": start.isoformat(),
        "as_of": at.isoformat(),
        "simulated_clock": simulated,
        "input_sha256": _prefix_id(markets, at),
        "portfolios": books,
        "quote_inputs": quote_inputs,
        "journal": {"base": journal.head(records), "events": events, "pending": True},
    }
    if profile.catch_up:
        state["market"] = profile.name
        state["late_hours"] = (prior["late_hours"] if prior else []) + ([at.isoformat()] if late else [])
    if switch() != "clear":
        raise ValueError("paper kill switch changed before commit")
    write_json(state_path, state)
    _finish_checkpoint(journal, stream, records, state, state_path)
    return state
