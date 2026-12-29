"""The seven-coin runs that share one file format, in the shape the live dashboard reads.

They are the 200-day trend (scripts/paper_trend_week.py) and the calm breakout (scripts/paper_calm_breakout.py).
Each saves every signal, fill and trade. Only the hourly balance and the conditions of the last hours are
calculated here, from the bars it saved, and both are checked against what it saved. Nothing is written.
"""

import math
from collections import Counter
from datetime import timedelta

import pandas as pd

from quant_ai.api.live_replay import explain_row
from quant_ai.phase7 import engine

TREND, CALM = "crypto-trend-week", "crypto-calm-breakout"
# The version under test. Any other book only runs beside it to compare.
MAIN = {TREND: "T4", CALM: "CALMA"}
# The agents wake twice an hour, at minutes 25 and 45 and at 30 and 50, and report once per hour.
SAVED_AT = {TREND: timedelta(minutes=25), CALM: timedelta(minutes=30)}
SILENT_AFTER = timedelta(hours=2)
CALM_LABEL = "Estuvo en calma: su hora más tranquila de las últimas 24 está entre las más quietas de 90 días"
BELOW = "below_200_day_average"
SMA_BARS = 200 * 24
HISTORY = 48
HOUR = pd.Timedelta(hours=1)


def bars_path(root, symbol):
    return root / "bars" / f"{symbol.replace('/', '-')}.parquet"


def load_bars(root, symbols):
    return {symbol: pd.read_parquet(bars_path(root, symbol)) for symbol in symbols}


def cost_bps(schedule):
    return schedule["round_trip_cost_pct"] * 100 / 2


def _marks(book, state, bars):
    """One balance per completed hour: cash plus open coins at the hour's close."""
    start, as_of = pd.Timestamp(state["start"]), pd.Timestamp(state["as_of"])
    clock = pd.date_range(start, as_of, freq="h", inclusive="left")
    equity = pd.Series(float(book["initial_usd"]), index=clock)
    for symbol, frame in bars.items():
        fills = [fill for fill in book["fills"] if fill["symbol"] == symbol]
        if not fills:
            continue
        close = frame.set_index("ts").close.reindex(clock, method="ffill")
        for fill in fills:
            sign = 1 if fill["side"] == "buy" else -1
            after = clock >= pd.Timestamp(fill["at"]).floor("h")
            equity[after] += sign * fill["shares"] * (close[after] - fill["raw_price"]) - fill["costs"]
    marks = [{"ts": state["start"], "equity": float(book["initial_usd"])}]
    return marks + [{"ts": (at + HOUR).isoformat(), "equity": float(v)} for at, v in equity.items()]


def _book(book, state, bars, bps):
    last = {s: float(f.close[f.ts < pd.Timestamp(state["as_of"])].iloc[-1]) for s, f in bars.items()}
    return {
        "account_id": book["account_id"],
        "strategy": book["account_id"],
        "initial_usd": book["initial_usd"],
        "equity_history": _marks(book, state, bars),
        "fills": [
            {
                "symbol": fill["symbol"],
                "ts": fill["at"],
                "kind": "open" if fill["side"] == "buy" else "close",
                "fill_price": fill["raw_price"],
                "qty": fill["shares"],
                "cost_usd": fill["costs"],
                "reason": fill["reason"],
            }
            for fill in book["fills"]
        ],
        "closed_trades": [
            {"symbol": trade["symbol"], "closed_at": trade["exit_at"], "net_pnl_usd": trade["net"]}
            for trade in book["trades"]
        ],
        "positions": {
            row["symbol"]: {
                "opened_at": row["at"],
                "qty": row["shares"],
                "avg_price": row["raw_price"],
                "last_price": last[row["symbol"]],
            }
            for row in book["positions"]
        },
        "rejections": dict(Counter(reason for row in book["signals"] for reason in row["reasons"])),
        "halted": book["summary"]["halted"],
        "cost_bps_per_side": bps,
    }


def adapt(state, bars, schedule):
    bps = cost_bps(schedule)
    return state | {"portfolios": [_book(book, state, bars, bps) for book in state["portfolios"]]}


def _frames(state, bars):
    """The bars the run used. Its averages start at the same bar."""
    start, as_of = pd.Timestamp(state["start"]), pd.Timestamp(state["as_of"])
    for symbol, frame in bars.items():
        frame = frame[frame.ts < as_of]
        first = max(0, int(frame.ts.searchsorted(start)) - SMA_BARS - 60)
        yield symbol, frame.iloc[first:].reset_index(drop=True)


def calm_features(frame):
    """The three conditions of CalmBreakout.compute, in scripts/paper_calm_breakout.py."""
    close = frame.close.astype(float)
    width = 4 * close.rolling(72).std(ddof=0) / close.rolling(72).mean()
    limit = width.rolling(90 * 24).quantile(0.2)
    return pd.DataFrame(
        {
            "close": close,
            "width": width,
            "limit": limit,
            "quiet": (width <= limit).astype(float).shift(1).rolling(24).max() > 0,
            "high": frame.high.shift(1).rolling(72).max(),
            "average": close.rolling(50 * 24).mean(),
        }
    )


def _check(name, label, value, op, target, passed):
    def number(x):
        return float(x) if math.isfinite(x) else None

    return {
        "id": name,
        "label": label,
        "value": number(value),
        "target": number(target),
        "op": op,
        "pass": bool(passed),
    }


def _calm_checks(rows, i):
    row, day = rows.iloc[i], rows.iloc[max(0, i - 24) : i]
    # The calmest of the 24 hours before this one stands for all of them: if it is not quiet, none is.
    share = (day.width / day.limit).dropna()
    width, limit = day.loc[share.idxmin(), ["width", "limit"]] if len(share) else (math.nan, math.nan)
    if bool(row.quiet) != (width <= limit):
        raise ValueError("explained calm differs from the rule")
    return [
        _check("calm", CALM_LABEL, width, "<=", limit, row.quiet),
        _check(
            "high72",
            "El precio pasó su máximo de los 3 días anteriores",
            row.close,
            ">",
            row.high,
            row.close > row.high,
        ),
        _check(
            "sma50",
            "El precio está por encima de su promedio de 50 días",
            row.close,
            ">",
            row.average,
            row.close > row.average,
        ),
    ]


def _calm_cells(state, bars):
    """The three conditions for each coin, after checking them against every signal the run saved."""
    start, as_of = pd.Timestamp(state["start"]), pd.Timestamp(state["as_of"])
    book = next(book for book in state["portfolios"] if book["account_id"] == MAIN[CALM])
    exits = {(t["symbol"], pd.Timestamp(t["entry_at"])): pd.Timestamp(t["exit_at"]) for t in book["trades"]}
    cells = []
    for symbol, frame in _frames(state, bars):
        rows, closes = calm_features(frame), frame.ts + HOUR
        entry = rows.quiet & (rows.close > rows.high) & (rows.close > rows.average)
        found = set(closes[entry & (closes >= start) & (closes < as_of)])
        saved = {pd.Timestamp(row["at"]) for row in book["signals"] if row["symbol"] == symbol}
        bought = [pd.Timestamp(f["at"]) for f in book["fills"] if f["symbol"] == symbol and f["side"] == "buy"]
        held = [(at, exits.get((symbol, at), as_of)) for at in bought]
        # The run writes no signal for a coin it already holds. Any other difference is a mistake here.
        unseen = [at for at in found - saved if not any(a <= at <= b for a, b in held)]
        if saved - found or unseen:
            raise ValueError(f"explained rule differs from the saved signals of {symbol}")
        history = []
        for i in [i for i, close in enumerate(closes) if close >= start][-HISTORY:]:
            checks = _calm_checks(rows, i)
            passed = sum(check["pass"] for check in checks)
            known = all(check["target"] is not None for check in checks)
            verdict = "no_data" if not known else "buy" if passed == len(checks) else "wait"
            history.append({"at": closes.iloc[i].isoformat(), "passed": passed, "verdict": verdict})
        if history:
            last = {key: history[-1][key] for key in ("at", "verdict")}
            cells.append(
                {"family": MAIN[CALM], "symbol": symbol, **last, "checks": checks, "history": history}
            )
    return cells


def _trend_cells(state, bars):
    """The five conditions of the version under test for each coin, on the bars the run used."""
    strategy = next(v.strategy for v in engine.variants() if v.name == "trend_following-1-fixed")
    start, as_of = pd.Timestamp(state["start"]), pd.Timestamp(state["as_of"])
    main = next(book for book in state["portfolios"] if book["account_id"] == MAIN[TREND])
    cells = []
    for symbol, frame in _frames(state, bars):
        average = frame.close.rolling(SMA_BARS).mean()
        features = strategy.compute(frame)
        closes = frame.ts + HOUR
        base = features.long_entry.astype(bool) & (closes >= start) & (closes < as_of)
        above = frame.close > average
        # Every signal it filtered out, and no other. Every one it kept must be a real signal.
        saved = [row for row in main["signals"] if row["symbol"] == symbol]
        filtered = {pd.Timestamp(row["at"]) for row in saved if row["reasons"] == [BELOW]}
        kept = {pd.Timestamp(row["at"]) for row in saved if row["reasons"] != [BELOW]}
        if filtered != set(closes[base & ~above]) or not kept <= set(closes[base & above]):
            raise ValueError(f"explained rule differs from the saved signals of {symbol}")
        history = []
        for i in [i for i, close in enumerate(closes) if close >= start][-HISTORY:]:
            checks, verdict = explain_row(strategy, features.iloc[i], i + 1 >= strategy.warmup_bars)
            value, target = float(frame.close.iloc[i]), float(average.iloc[i])
            known = math.isfinite(target)
            checks.append(
                {
                    "id": "sma200",
                    "label": "El precio está por encima de su promedio de 200 días",
                    "value": value,
                    "target": target if known else None,
                    "op": ">",
                    "pass": known and value > target,
                }
            )
            if not known:
                verdict = "no_data"
            elif verdict == "buy" and not checks[-1]["pass"]:
                verdict = "wait"
            passed = sum(check["pass"] for check in checks)
            history.append({"at": closes.iloc[i].isoformat(), "passed": passed, "verdict": verdict})
        if history:
            last = history[-1]
            cells.append(
                {
                    "family": MAIN[TREND],
                    "symbol": symbol,
                    "at": last["at"],
                    "verdict": last["verdict"],
                    "checks": checks,
                    "history": history,
                }
            )
    return cells


def _events(state):
    groups = {}
    for book in state["portfolios"]:
        rows = []
        for row in book["signals"]:
            if row["stop"] is not None:
                rows.append((row["at"], row["symbol"], "signal", "entry", row["stop"]))
            rows += [(row["at"], row["symbol"], "discarded", reason, None) for reason in row["reasons"]]
        for fill in book["fills"]:
            rows.append((fill["at"], fill["symbol"], fill["side"], fill["reason"], None))
        for row in rows:
            groups.setdefault(row, []).append(book["account_id"])
    events = [
        {
            "id": "|".join(map(str, key)),
            **dict(zip(("at", "symbol", "kind", "reason", "stop"), key, strict=True)),
            "target": None,
            "versions": versions,
        }
        for key, versions in groups.items()
    ]
    return sorted(events, key=lambda row: (row["at"], row["id"]), reverse=True)


def reasoning(state, bars):
    cells = _calm_cells if state["market"] == CALM else _trend_cells
    try:
        board, detail = cells(state, bars), None
    except ValueError:
        board, detail = [], "Las condiciones recalculadas no coinciden con las señales guardadas."
    events = _events(state)
    return {
        "state": "ready",
        "detail": detail,
        "as_of": state["as_of"],
        "verified": {"rules": True, "counts": True, "fills": True} if board else None,
        "logged": True,
        "board": board,
        "events": events[:400],
        "events_total": len(events),
        "stale": False,
    }
