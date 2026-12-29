"""Replay a paper run's committed hours to explain its decisions. Prints JSON and writes nothing.

The checkpoint keeps only cumulative rejection counts per account. The replay runs the worker's own engine on
the same bars and quotes, then compares fills and counts with what the worker saved.
"""

import json
import math
import sys
from pathlib import Path

from quant_ai.backtest.engine import ExecutionQuote
from quant_ai.phase7 import engine, profiles

MAX_EVENTS = 400
HISTORY = 48
ORDERS = {
    "entry": "signal",
    "time_exit": "exit_order",
    "strategy_exit": "exit_order",
    "adaptive_bracket": "bracket",
}


def profile_for(market):
    """The market profile a run names. Runs older than the field are the original two-coin crypto run."""
    if market == "equity":
        return profiles.equity_profile()
    known = [value for value in vars(profiles).values() if isinstance(value, profiles.MarketProfile)]
    return next((item for item in known if item.name == (market or "crypto")), None)


def unavailable(detail):
    return {
        "state": "unavailable",
        "detail": detail,
        "as_of": None,
        "verified": None,
        "board": [],
        "events": [],
        "events_total": 0,
    }


def _number(value):
    return float(value) if value is not None and math.isfinite(value) else None


def _trend(row, p):
    return [
        ("ema", "El promedio corto está por encima del largo", row.ema_fast, ">", row.ema_slow),
        ("price", "El precio está por encima del promedio corto", row.close, ">", row.ema_fast),
        ("adx", "La tendencia tiene fuerza suficiente (ADX)", row.adx, ">=", p.adx_min),
        ("di", "La fuerza de subida le gana a la de bajada", row.plus_di, ">", row.minus_di),
    ]


def _reversion(row, p):
    return [
        ("band", "El precio cayó por debajo de su banda normal", row.close, "<", row.lower),
        ("rsi", "Se vendió demasiado en poco tiempo (RSI)", row.rsi, "<=", p.rsi_low),
        ("adx", "No hay una tendencia fuerte (ADX)", row.adx, "<", p.adx_max),
    ]


def _momentum(row, p):
    return [
        ("impulse", "El impulso de subida es fuerte para esta moneda", row.mom_z, ">=", p.mom_z),
        ("macd", "El promedio rápido va por encima del lento (MACD)", row.macd, ">", 0.0),
    ]


RULES = {"trend_following": _trend, "mean_reversion": _reversion, "momentum": _momentum}
COMPARE = {
    ">": lambda a, b: a > b,
    "<": lambda a, b: a < b,
    ">=": lambda a, b: a >= b,
    "<=": lambda a, b: a <= b,
}


def explain_row(strategy, row, ready=True):
    """The long-entry rule as separate checks, which must agree with the strategy's own flag."""
    checks = [
        {
            "id": key,
            "label": label,
            "value": _number(value),
            "target": _number(target),
            "op": op,
            "pass": bool(COMPARE[op](value, target)),
        }
        for key, label, value, op, target in RULES[strategy.name](row, strategy.p)
    ]
    if all(check["pass"] for check in checks) != bool(row.long_entry):
        raise ValueError(f"explained rule differs from {strategy.name}")
    required = ("close", "atr", *strategy.entry_indicators)
    if not ready or not all(math.isfinite(row[name]) for name in required):
        return checks, "no_data"
    return (
        checks,
        "buy" if row.long_entry else "sell" if row.short_entry else "avoid" if row.avoid else "wait",
    )


def board(markets, variants, start):
    cells = []
    for variant in variants:
        strategy = variant.strategy
        # Both parameter sets of a family share the entry rule; they differ only in stop distance.
        if strategy is None or not variant.name.endswith("-1-fixed") or strategy.name not in RULES:
            continue
        for market in markets:
            closes = market.bars.ts + engine.HOUR
            features = strategy.compute(market.bars)
            history = []
            for i in [i for i, close in enumerate(closes) if close >= start][-HISTORY:]:
                checks, verdict = explain_row(strategy, features.iloc[i], i + 1 >= strategy.warmup_bars)
                history.append(
                    {
                        "at": closes.iloc[i].isoformat(),
                        "passed": sum(check["pass"] for check in checks),
                        "verdict": verdict,
                    }
                )
            if history:
                cells.append(
                    {
                        "family": strategy.name,
                        "symbol": market.symbol,
                        "at": history[-1]["at"],
                        "verdict": verdict,
                        "checks": checks,
                        "history": history,
                    }
                )
    return cells


def events(results):
    """Engine audit lines of every version, merged when several versions did the same thing."""
    groups = {}
    for version, result in results.items():
        held = set()
        for item in result.audit:
            kind = None
            if item.action == "order":
                kind = ORDERS.get(item.reason)
            elif item.action == "reject":
                kind = "discarded"
            elif item.action == "fill":
                # One position per coin at a time, so fills of a coin alternate between buy and sell.
                kind = "sell" if item.symbol in held else "buy"
                held ^= {item.symbol}
            if kind:
                key = (item.at.isoformat(), item.symbol, kind, item.reason, item.stop, item.target)
                groups.setdefault(key, set()).add(version)
    rows = [
        {
            "id": "|".join(map(str, key)),
            "at": key[0],
            "symbol": key[1],
            "kind": key[2],
            "reason": key[3],
            "stop": _number(key[4]),
            "target": _number(key[5]),
            "versions": sorted(versions),
        }
        for key, versions in groups.items()
    ]
    return sorted(rows, key=lambda row: (row["at"], row["id"]), reverse=True)


def replay(root):
    state = json.loads((root / "state.json").read_bytes())
    schedule = json.loads((root / "schedule.json").read_bytes())
    profile = profile_for(state.get("market"))
    if profile is None or "feed" not in schedule:
        return unavailable("El dashboard todavía no conoce las reglas de este tipo de prueba.")
    if profile.session_based:
        return unavailable("El razonamiento solo está disponible para las pruebas de criptomonedas.")
    start, at = engine.utc(state["start"]), engine.utc(state["as_of"])
    simulated = state["simulated_clock"]
    variants = tuple(engine.variants())
    if engine._configuration(start, variants, simulated, profile) != state["configuration"]:
        return unavailable(
            "Las reglas guardadas de esta prueba son distintas a las que tiene el programa hoy."
        )
    markets = engine.load_markets(Path(schedule["feed"]), at, profile)
    if engine._prefix_id(markets, at) != state["input_sha256"]:
        return unavailable("Los precios guardados no son los mismos que usó la prueba.")
    quotes = {
        (symbol, engine.utc(event["at"]), event["phase"]): ExecutionQuote(
            row["bid"], row["ask"], engine.utc(row["received_at"])
        )
        for event in state["quote_inputs"]
        for symbol, row in event["quotes"].items()
    }
    # One account per version: the smallest. The accounts of a version share every rule except their size.
    saved, results = {}, {}
    for book in sorted(state["portfolios"], key=lambda item: item["initial_usd"]):
        saved.setdefault(book["strategy"], book)
    counts = fills = True
    for variant in variants:
        book = saved.get(variant.name)
        if book is None or variant.strategy is None:
            continue
        found = {}
        again = engine._portfolio(
            markets, variant, int(book["initial_usd"]), start, at, quotes, simulated, found, profile
        )
        again = json.loads(engine._json(again))
        counts &= again["rejections"] == book["rejections"]
        fills &= again["fills"] == book["fills"]
        for result in found.values():
            results[variant.name] = result
    rows = events(results)
    return {
        "state": "ready",
        "detail": None,
        "as_of": at.isoformat(),
        "verified": {"rules": True, "counts": counts, "fills": fills},
        "board": board(markets, variants, start),
        # A fill is never dropped: discarded signals are far more frequent and would push it out.
        "events": [row for i, row in enumerate(rows) if i < MAX_EVENTS or row["kind"] in ("buy", "sell")],
        "events_total": len(rows),
    }


if __name__ == "__main__":
    print(json.dumps(replay(Path(sys.argv[1])), allow_nan=False))
