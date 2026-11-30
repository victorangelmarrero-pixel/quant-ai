"""Project committed paper-worker input and replay output into journal records."""

from datetime import datetime

from quant_ai.phase7.journal import digest, event, event_id


def _observation_id(config, symbol, stamp, phase):
    return event_id("observation", config, symbol, stamp, phase)


def observations(markets, quote_inputs, config, observed, *, first):
    for market in markets:
        current = market.bars.iloc[-1]
        events = [(inputs["phase"], inputs, current) for inputs in quote_inputs]
        if first:
            events.insert(0, ("close", {"at": quote_inputs[0]["at"], "quotes": {}}, market.bars.iloc[-2]))
        for phase, inputs, bar in events:
            candle = {
                "start": bar.ts.isoformat(),
                "timeframe": market.timeframe.value,
                "price_basis": market.price_basis,
                **{key: float(bar[key]) for key in ("open", "high", "low", "close", "volume")},
            }
            quote = inputs["quotes"].get(market.symbol)
            payload = {
                "configuration": config,
                "asset": market.symbol,
                "event_at": inputs["at"],
                "phase": phase,
                "feed_source": "HOURLY_FEED",
                "feed_observed_at": observed,
                "quote_source": "ROBINHOOD" if quote else None,
                "bid": quote["bid"] if quote else None,
                "ask": quote["ask"] if quote else None,
                "quote_received_at": quote["received_at"] if quote else None,
                "quote_age_seconds": (
                    datetime.fromisoformat(inputs["at"]) - datetime.fromisoformat(quote["received_at"])
                ).total_seconds()
                if quote
                else None,
                "coinbase_quote": quote.get("coinbase_quote") if quote else None,
                "candle": candle,
                "candle_sha256": digest([market.symbol, candle]),
            }
            yield event("observation", payload, config, market.symbol, inputs["at"], phase)


def snapshot(book):
    return {
        "cash": book["cash"],
        "positions": book["positions"],
        "equity": book["equity_history"][-1]["equity"],
        "gross_pnl_usd": sum(trade["gross_pnl_usd"] for trade in book["closed_trades"]),
        "net_pnl_usd": sum(trade["net_pnl_usd"] for trade in book["closed_trades"]),
    }


def portfolio_events(
    book, previous, result, quote_inputs, config, version, start, last, at, costs, cost_version, fee_flag
):
    identity = (config, book["account_id"])
    common = {
        "portfolio": book["account_id"],
        "strategy": book["strategy"],
        "config_version": version,
        "config_digest": config,
        "cost_version": cost_version,
    }
    initial = {
        "cash": book["initial_usd"],
        "positions": {},
        "equity": book["initial_usd"],
        "gross_pnl_usd": 0,
        "net_pnl_usd": 0,
    }
    if previous is None:
        yield event(
            "accounting",
            common | {"action": "opening", "at": start, "initial_cash": initial["cash"]},
            *identity,
            start,
            "opening",
        )
    if result is not None:
        yield from _execution_events(
            common, identity, book, previous, result, quote_inputs, last, costs, fee_flag
        )
    yield event(
        "accounting",
        common
        | {
            "action": "snapshot",
            "at": at,
            "before": snapshot(previous) if previous else initial,
            "after": snapshot(book),
        },
        *identity,
        at,
        "snapshot",
    )


def _execution_events(common, identity, book, previous, result, quote_inputs, last, costs, fee_flag):
    quotes = {(row["at"], row["phase"]): row["quotes"] for row in quote_inputs}
    fills = iter(enumerate(result.fills))
    trades = iter(result.trades)
    brackets, entries, exits, opened = {}, {}, {}, {}
    cash = book["initial_usd"]
    first_new = len(previous["fills"]) if previous else 0
    for item in result.audit:
        asset, stamp = item.symbol, item.at.isoformat()
        if item.action == "order":
            if item.stop is not None:
                brackets[asset] = item.stop, item.target
            signal_at = getattr(item, "signal_at", None)
            trigger = signal_at.isoformat() if signal_at else stamp
            effective = {"effective_ts": stamp} if signal_at else {}
            signal = event(
                "signal",
                common
                | effective
                | {
                    "asset": asset,
                    "direction": "long",
                    "signal_ts": trigger,
                    "reason": item.reason,
                    "stop": item.stop,
                    "take_profit": item.target,
                    "observation_id": _observation_id(identity[0], asset, trigger, "close"),
                },
                *identity,
                asset,
                stamp,
                item.reason,
            )
            if item.reason == "entry":
                entries[asset] = signal
            elif item.reason in {"time_exit", "strategy_exit"}:
                exits[asset] = signal
            if previous is None or stamp > last or (signal_at and stamp == last):
                yield signal
        if item.action != "fill":
            continue
        index, fill = next(fills)
        opening = fill.side == "buy"
        fill_identity = (*identity, asset, stamp, fill.phase, fill.side)
        fill_id = event_id("fill", *fill_identity)
        order_id = event_id("order", *fill_identity)
        if opening:
            trade_id = event_id("trade", *fill_identity)
            signal = entries.pop(asset)
            opened[asset] = trade_id, fill_id, fill, signal
            trade = None
        else:
            trade_id, entry_id, entry, entry_signal = opened.pop(asset)
            trade = next(trades)
            signal = exits.pop(asset, None)
            if item.reason not in {"time_exit", "strategy_exit"}:
                signal = None  # The bracket itself triggers this exit.
        stop, target = brackets[asset]
        if not opening:
            del brackets[asset]
        original = quotes[(stamp, fill.phase)].get(asset) if fill.quote_received_at else None
        asset_costs = costs(asset) if callable(costs) else costs
        if original:
            crossing = original["ask"] if opening else original["bid"]
            spread = fill.shares * abs(crossing - fill.raw_price)
        else:
            spread = fill.shares * fill.raw_price * asset_costs.half_spread_bps / 10_000
        execution_cost = fill.shares * abs(fill.price - fill.raw_price)
        balance_before = cash
        if opening:
            cash = max(0.0, cash - (fill.shares * fill.price + fill.fee))
        else:
            cash += fill.shares * fill.price - fill.fee
        if index < first_new:
            continue
        quote_source = "ROBINHOOD" if original else "ASSUMED"
        order = common | {
            "order_id": order_id,
            "trade_id": trade_id,
            "asset": asset,
            "direction": "long",
            "side": fill.side,
            "order_type": {
                "stop": "stop",
                "stop_gap": "stop",
                "target": "limit",
                "target_gap": "limit",
            }.get(item.reason, "market"),
            "status": "filled",
            "signal_id": signal["event_id"] if signal else None,
            "signal_ts": signal["payload"]["signal_ts"] if signal else stamp,
            "submit_ts": stamp,
            "reason": item.reason,
            "quantity": fill.shares,
            "stop": stop,
            "take_profit": target,
        }
        yield event("order", order, *fill_identity)
        payload = order | {
            "fill_id": fill_id,
            "fill_ts": stamp,
            "phase": fill.phase,
            "observation_id": _observation_id(identity[0], asset, stamp, fill.phase),
            "observed_price": fill.raw_price,
            "simulated_price": fill.price,
            "original_bid": original["bid"] if original else None,
            "original_ask": original["ask"] if original else None,
            "quote_source": quote_source,
            "quote_ts": fill.quote_received_at.isoformat() if original else None,
            "price_basis": "QUOTE_BACKED" if original else "ASSUMED",
            "capital_allocated_usd": fill.shares * (fill.price if opening else entry.price),
            "leverage": 1,
            "notional_usd": fill.shares * fill.raw_price,
            "spread_usd": spread,
            "slippage_usd": max(0.0, execution_cost - spread),
            "fee_usd": fill.fee,
            "flags": [fee_flag] if isinstance(fee_flag, str) else list(fee_flag),
            "funding_usd": 0.0,
            "borrow_usd": 0.0,
            "cost_usd": fill.costs,
            "gross_pnl_usd": trade.gross_pnl if trade else None,
            "net_pnl_usd": trade.net_pnl if trade else None,
            "holding_seconds": (fill.at - entry.at).total_seconds() if trade else None,
            "holding_bars": trade.holding_bars if trade else None,
            "balance_before": balance_before,
            "balance_after": cash,
        }
        if trade:
            payload |= {
                "entry_fill_id": entry_id,
                "entry_signal_ts": entry_signal["payload"]["signal_ts"],
                "entry_reason": entry.reason,
            }
        yield event("fill", payload, *fill_identity)
