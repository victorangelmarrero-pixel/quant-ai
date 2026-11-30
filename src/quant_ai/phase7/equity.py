"""NYSE clock, immutable decision inputs, and checkpointed equity paper ticks."""

import json
from datetime import timedelta

import pandas as pd

from quant_ai.backtest.engine import SPLIT_ADJUSTED, MarketSeries
from quant_ai.data.calendar import NY, bar_end, session_bar_starts, session_bounds
from quant_ai.data.models import BAR_COLUMNS, AssetClass, Timeframe
from quant_ai.phase7 import audit, engine
from quant_ai.phase7.journal import digest, event
from quant_ai.phase7.profiles import EQUITY_DELAY


def window_end(start):
    return (start.tz_convert(NY) + pd.DateOffset(days=7)).tz_convert("UTC")


def session_slots(start):
    day = start.tz_convert(NY).date()
    end = window_end(start)
    while day <= end.tz_convert(NY).date():
        for bar in session_bar_starts(day, Timeframe.H1):
            at = pd.Timestamp(bar_end(AssetClass.EQUITY, Timeframe.H1, bar))
            if start < at <= end:
                yield at
        day += timedelta(days=1)


def _encode(frame):
    rows = frame[[*BAR_COLUMNS, "fetched_at"]].astype(object).where(pd.notna(frame), None)
    return json.loads(engine._json(rows.to_dict("records")))


def _markets(inputs, profile):
    markets = []
    for symbol, kind in profile.universe:
        bars = pd.DataFrame(inputs[symbol])
        for col in ("ts", "fetched_at"):
            bars[col] = pd.to_datetime(bars[col], utc=True, format="ISO8601")
        for col in BAR_COLUMNS[1:]:
            bars[col] = bars[col].astype(float)
        markets.append(MarketSeries(symbol, kind, Timeframe.H1, bars, price_basis=SPLIT_ADJUSTED))
    return markets


def _configuration(start, profile):
    return engine._configuration(start, tuple(engine.variants()), False, profile)


def _commit(root, journal, state, events, stream, records):
    journal.validate_new(records, events)
    state["journal"] = {"base": journal.head(records), "events": events, "pending": True}
    path = root / "state.json"
    engine.write_json(path, state)
    engine._finish_checkpoint(journal, stream, records, state, path)
    for book in state["portfolios"]:
        engine.write_json(root / "portfolios" / f"{book['account_id']}.json", book)


def activate(root, journal, profile, start, warmup, switch):
    bounds = session_bounds(start.tz_convert(NY).date())
    if bounds is None or not bounds[0] <= start < bounds[1]:
        raise ValueError("equity activation requires an open NYSE session")
    inputs = {m.symbol: _encode(m.bars.tail(engine.warmup_bars())) for m in warmup}
    config = _configuration(start, profile)
    books = [
        engine._portfolio(warmup, v, capital, start, start, {}, False, {}, profile)
        for v in engine.variants()
        for capital in engine.CAPITALS
    ]
    stamp = start.isoformat()
    state = {
        "version": engine.CONFIG_VERSION,
        "market": profile.name,
        "fractional": profile.fractional,
        "cost_version": profile.cost_version,
        "configuration": config,
        "start": stamp,
        "as_of": stamp,
        "window_end": window_end(start).isoformat(),
        "simulated_clock": False,
        "inputs": inputs,
        "input_sha256": digest(inputs),
        "slots": [],
        "portfolios": books,
    }
    events = [
        next(
            audit.portfolio_events(
                book,
                None,
                None,
                [],
                config,
                engine.CONFIG_VERSION,
                stamp,
                stamp,
                stamp,
                profile.asset_costs,
                profile.cost_version,
                profile.flags,
            )
        )
        for book in books
    ]
    with journal.locked(write=True) as (stream, records):
        journal.check_anchors(records)
        if records or (root / "state.json").exists() or switch() != "clear":
            raise ValueError("equity activation requires a fresh journal and clear kill switches")
        _commit(root, journal, state, events, stream, records)
    return state


def recover(root, journal, profile):
    path = root / "state.json"
    if not path.exists():
        return None
    state = json.loads(path.read_bytes())
    if (
        state.get("market") != profile.name
        or state["configuration"] != _configuration(engine.utc(state["start"]), profile)
        or state["input_sha256"] != digest(state["inputs"])
    ):
        raise ValueError("equity checkpoint configuration or inputs changed")
    with journal.locked(write=True) as (stream, records):
        journal.check_anchors(records)
        engine._finish_checkpoint(journal, stream, records, state, path)
        for book in state["portfolios"]:
            mirror = root / "portfolios" / f"{book['account_id']}.json"
            expected = engine._json(book) + "\n"
            if not mirror.is_file() or mirror.read_text() != expected:
                engine.write_json(mirror, book)
    journal.anchor(only_new=True)
    return state


def _observations(markets, at, observed, config, *, accepted):
    for market in markets:
        bar = market.bars.iloc[-1]
        phases = [("open", bar.ts)] if accepted else []
        phases.append(("close", at))
        for phase, stamp in phases:
            candle = {
                "start": bar.ts.isoformat(),
                "timeframe": market.timeframe.value,
                "price_basis": market.price_basis,
                **{key: float(bar[key]) for key in ("open", "high", "low", "close", "volume")},
            }
            payload = {
                "configuration": config,
                "asset": market.symbol,
                "event_at": stamp.isoformat(),
                "phase": phase,
                "feed_source": "YAHOO_INDICATIVE" if accepted else "LAST_ACCEPTED_MARK",
                "feed_observed_at": observed.isoformat(),
                "feed_fetched_at": bar.fetched_at.isoformat(),
                "quote_source": None,
                "candle": candle,
                "candle_sha256": digest([market.symbol, candle]),
            }
            yield event("observation", payload, config, market.symbol, stamp.isoformat(), phase)


def _advance_inputs(prior, candidates, profile):
    if candidates is None:
        return prior["inputs"]
    if tuple(m.symbol for m in candidates) != profile.symbols:
        raise ValueError("shared equity universe differs from policy")
    inputs = {}
    for m in candidates:
        old = prior["inputs"][m.symbol]
        frame = m.bars
        accepted = frame.loc[frame.ts.isin(pd.to_datetime([row["ts"] for row in old], utc=True))]
        if _encode(accepted) != old:
            raise ValueError(f"{m.symbol} Yahoo feed rewrites an input used by the experiment")
        inputs[m.symbol] = old + _encode(frame.tail(1))
    return inputs


def advance(root, journal, profile, prior, at, observed, switch, *, candidates=None, reason=None):
    """Commit a timely observation or a skipped slot without using its candle."""
    start = engine.utc(prior["start"])
    last = engine.utc(prior["as_of"])
    next_at = next((slot for slot in session_slots(start) if slot > last), None)
    if at != next_at or observed < at:
        raise ValueError("equity clock requires the next completed regular-session slot")
    accepted = candidates is not None
    if accepted:
        if observed > at + EQUITY_DELAY or switch() != "clear":
            raise ValueError("equity slot data is late or kill switches are unavailable")
        for market in candidates:
            bar = market.bars.iloc[-1]
            if (
                bar_end(market.asset_class, Timeframe.H1, bar.ts) != at
                or not at <= bar.fetched_at <= observed
            ):
                raise ValueError("equity slot requires bars received within its arrival window")
    elif not reason:
        raise ValueError("skipped equity slots require a reason")
    inputs = _advance_inputs(prior, candidates, profile)
    markets = _markets(inputs, profile)
    config = prior["configuration"]
    stamp = at.isoformat()
    bounds = session_bounds(at.tz_convert(NY).date())
    is_close = bounds[1] == at
    detail = {
        "at": stamp,
        "observed_at": observed.isoformat(),
        "status": "accepted" if accepted else "skipped",
        "reason": reason,
        "session_close": is_close,
    }
    events = [event("slot", detail | {"configuration": config}, config, stamp)]
    events.extend(_observations(markets, at, observed, config, accepted=accepted))
    stale_closes = {
        row["at"] for row in prior["slots"] + [detail] if row["session_close"] and row["status"] == "skipped"
    }
    results = {}
    books = []
    for (variant, capital), previous in zip(
        ((v, c) for v in engine.variants() for c in engine.CAPITALS),
        prior["portfolios"],
        strict=True,
    ):
        if accepted or is_close and previous["positions"]:
            book = engine._portfolio(markets, variant, capital, start, at, {}, False, results, profile)
            for row in (*book["fills"], *book["orders"]):
                if row["ts"] in stale_closes and row["reason"] == "time_exit_session_forced":
                    row["flags"] = row["flags"] + ["STALE_CLOSE_FALLBACK"]
            for field in ("fills", "closed_trades"):
                if book[field][: len(previous[field])] != previous[field]:
                    raise ValueError(f"equity replay rewrote committed {field}")
        else:
            book = previous.copy()
            if is_close and "pending_symbols" in book:
                book["pending_symbols"] = []
        equity = book["equity_history"][-1]["equity"]
        book["equity_history"] = previous["equity_history"] + [
            {"ts": stamp, "equity": equity, "deposited": book["initial_usd"]}
        ]
        if is_close and book["positions"]:
            raise ValueError("equity session ended with a simulated position")
        events.extend(
            audit.portfolio_events(
                book,
                previous,
                results.get(book["account_id"]),
                [],
                config,
                engine.CONFIG_VERSION,
                start.isoformat(),
                last.isoformat(),
                stamp,
                profile.asset_costs,
                profile.cost_version,
                profile.flags + (("STALE_CLOSE_FALLBACK",) if not accepted else ()),
            )
        )
        books.append(book)
    state = prior | {
        "as_of": stamp,
        "inputs": inputs,
        "input_sha256": digest(inputs),
        "slots": prior["slots"] + [detail],
        "portfolios": books,
    }
    with journal.locked(write=True) as (stream, records):
        journal.check_anchors(records)
        journal.finish(stream, records, prior["journal"])
        if accepted and switch() != "clear":
            raise ValueError("equity kill switch changed before commit")
        _commit(root, journal, state, events, stream, records)
    return state
