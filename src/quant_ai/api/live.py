"""Every paper test in one read-only view, for the live dashboard.

Reads the files each worker replaces atomically. It never opens a journal, so it takes no lock a worker could
wait on, and it writes nothing. A new run under data/paper appears without being registered.
"""

import json
import subprocess
import sys
import threading
import tomllib
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
from fastapi import APIRouter, HTTPException

from quant_ai.api import live_trend, live_trend_week, live_weekly
from quant_ai.api.coin_charts import _fills, _symbols, bar_rows, read_bars
from quant_ai.api.live_replay import profile_for, unavailable
from quant_ai.backtest.costs import DEFAULT_COST_TO_REWARD
from quant_ai.config import CapitalConfig
from quant_ai.dashboard.sources import REPO, data_dir

router = APIRouter(prefix="/api/follow")
CONFIG = REPO / "config/live_tests.toml"
ZONE = "America/Puerto_Rico"
TRADING_DAY = ZoneInfo("America/New_York")  # the engine counts purchases by New York date
SILENT_AFTER = timedelta(minutes=5)
QUOTE_TAIL_BYTES = 64 * 1024
REPLAY_TIMEOUT = 2400  # a full 28-day run takes minutes at low priority on a busy machine
STUDY_CAPITAL = 10_000
STUDY_FACTS = {
    "signals": "Señales de compra anotadas",
    "executed": "Señales operadas",
    "rejected": "Señales descartadas",
}
NOT_A_SIGNAL = "no_qualifying_validation_evidence"

_cache = {}


def _cached(path, build):
    """build(path), repeated only when the file changes. None when the file does not exist."""
    try:
        stat = path.stat()
    except FileNotFoundError:
        return None
    signature = (stat.st_mtime_ns, stat.st_size)
    hit = _cache.get((path, build))
    if hit is None or hit[0] != signature:
        hit = _cache[path, build] = (signature, build(path))
    return hit[1]


def _json(path):
    return _cached(path, _parse)


def _parse(path):
    return json.loads(path.read_bytes())


def _config():
    return tomllib.loads(CONFIG.read_text(encoding="utf-8")) if CONFIG.is_file() else {}


def _runs():
    paper = data_dir() / "paper"
    folders = sorted(paper.iterdir()) if paper.is_dir() else []
    return {
        folder.name: folder
        for folder in folders
        if (folder / "schedule.json").is_file() or (folder / "state.json").is_file()
    }


def _run(identifier):
    root = _runs().get(identifier)
    if root is None:
        raise HTTPException(404, "Prueba no encontrada")
    return root


def _artifact(path):
    try:
        return _json(path)
    except (OSError, ValueError):
        raise HTTPException(503, "Los datos de esta prueba no se pueden leer") from None


def _trend_state(path):
    return live_trend.adapt(json.loads(path.read_bytes()), pd.read_parquet(path.with_name("bars.parquet")))


def _week_state(path):
    state, schedule = _parse(path), _parse(path.with_name("schedule.json"))
    return live_trend_week.adapt(state, live_trend_week.load_bars(path.parent, schedule["symbols"]), schedule)


def _week_reasoning(path):
    state, schedule = _parse(path), _parse(path.with_name("schedule.json"))
    return live_trend_week.reasoning(state, live_trend_week.load_bars(path.parent, schedule["symbols"]))


def _load(root):
    """The saved state, with the trend runs turned into the books every other run has."""
    path = root / "state.json"
    state = _json(path)
    market = (state or {}).get("market")
    build = _trend_state if market == live_trend.MARKET else _week_state if market in live_trend_week.MAIN else None
    return _cached(path, build) if build else state


def _state(root):
    try:
        return _load(root)
    except (OSError, ValueError, KeyError, TypeError):
        raise HTTPException(503, "Los datos de esta prueba no se pueden leer") from None


def _time(value):
    return datetime.fromisoformat(value).astimezone(UTC) if value else None


def _iso(value):
    return value.isoformat() if value else None


def _describe(root, entry, now):
    state = _load(root)
    schedule, health = (_json(root / f"{name}.json") for name in ("schedule", "health"))
    schedule, health = schedule or {}, health or {}
    source = state or schedule
    profile = profile_for(source.get("market"))
    trend = source.get("market") == live_trend.MARKET
    week = source.get("market") in live_trend_week.MAIN
    saved_at = live_trend_week.SAVED_AT[source["market"]] if week else timedelta()
    start = _time(source.get("start"))
    end = _time(source.get("window_end") or schedule.get("end")) or (
        start + profile.duration if start and profile else None
    )
    if end is None and start and "duration_days" in schedule:
        end = start + timedelta(days=schedule["duration_days"])
    heartbeat = _time(health.get("heartbeat"))
    first_data = None
    if state is None and start:
        # Hourly runs save when their first hour closes. The daily run's agent wakes at minute 15.
        first_data = start + timedelta(hours=1, minutes=15 if trend else 0)
        if week:
            first_data = start + timedelta(hours=1) + saved_at
    silent_after = SILENT_AFTER
    if trend or week:
        silent_after = (live_trend if trend else live_trend_week).SILENT_AFTER
    if health.get("status") in ("blocked", "complete"):
        status = health["status"]
    elif state is None and (start is None or start > now):
        status = "scheduled"
    elif heartbeat is None or now - heartbeat > silent_after:
        status = "silent"
    else:
        status = "running" if state else "starting"
    stopped = entry.get("stopped")
    if stopped and (heartbeat is None or heartbeat <= stopped):
        status, end = "stopped", stopped
    as_of = _time((state or {}).get("as_of"))
    upcoming = None
    if status == "running" and profile and not profile.session_based:
        upcoming = (as_of or start) + timedelta(hours=1)
    elif trend and start and status in ("running", "starting", "scheduled"):
        # Each decision uses the day's close at 00:00 UTC, and the agent wakes at minute 15.
        upcoming = now.replace(hour=0, minute=15, second=0, microsecond=0)
        upcoming = max(upcoming + timedelta(days=now >= upcoming), start + timedelta(days=1, minutes=15))
    elif week and start and status in ("running", "starting", "scheduled"):
        upcoming = (as_of or start) + timedelta(hours=1) + saved_at
    if upcoming and end and upcoming > end + saved_at:
        upcoming = None
    books = state["portfolios"] if state else []
    rows = [_account(book) for book in books]
    feed = Path(schedule["feed"]) if "feed" in schedule else None
    crypto = profile is not None and not profile.session_based
    symbols = [live_trend.SYMBOL] if trend else _symbols(feed) if feed and crypto else []
    # Books that only run beside the tested version must not add to its result.
    main = live_trend_week.MAIN[source["market"]] if week else None
    return {
        "id": root.name,
        "kind": "paper",
        "name": entry.get("name") or root.name.replace("-", " ").replace("_", " ").capitalize(),
        "summary": entry.get("summary", ""),
        "description": entry.get("description", ""),
        "status": status,
        "status_detail": health.get("reason"),
        "missing_closes": [str(day)[:10] for day in health.get("missing_daily_closes") or [] if status != "stopped"],
        "ended": status in ("complete", "stopped") or bool(end and now > end + timedelta(hours=1)),
        "start": _iso(start),
        "end": _iso(end),
        "first_data_at": _iso(first_data),
        "as_of": _iso(as_of),
        "heartbeat": _iso(heartbeat),
        "next_decision_at": _iso(upcoming),
        "late_hours": len(state["late_hours"]) if state and "late_hours" in state else None,
        "has_quotes": bool(schedule.get("quote_dir")),
        "accounts": len(books) or None,
        "versions": sorted({book["strategy"] for book in books}),
        "capitals": sorted({book["initial_usd"] for book in books}),
        "main": main,
        "symbols": sorted(schedule["symbols"]) if week else symbols,
        "cost_bps_per_side": live_trend_week.cost_bps(schedule) if week else _cost(books, profile, trend),
        "facts": [],
    } | _totals([row for row in rows if main in (None, row["version"])])


def _cost(books, profile, trend):
    """Assumed cost of one side. Before the first hour it comes from the rules that the run will use."""
    if books:
        return books[0].get("cost_bps_per_side")
    if trend:
        return live_trend.COST_BPS
    if profile is None or profile.session_based:
        return None
    costs = profile.costs.crypto
    return costs.half_spread_bps + costs.slippage_bps + costs.fee_bps


def _totals(rows):
    if not rows:
        return dict.fromkeys(
            ("initial_usd", "net_usd", "net_pct", "gross_usd", "costs_usd", "closed", "open")
        )
    initial = sum(row["capital"] for row in rows)
    net = sum(row["net_usd"] for row in rows)
    return {
        "initial_usd": initial,
        "net_usd": net,
        "net_pct": net / initial,
        "gross_usd": sum(row["gross_usd"] for row in rows),
        "costs_usd": sum(row["costs_usd"] for row in rows),
        "closed": sum(row["closed"] for row in rows),
        "open": sum(len(row["open"]) for row in rows),
    }


def _account(book):
    curve = [row["equity"] for row in book["equity_history"]]
    peak, drawdown = book["initial_usd"], 0.0
    for equity in curve:
        peak = max(peak, equity)
        drawdown = max(drawdown, 1 - equity / peak)
    # Equity already carries every cost charged so far and marks open positions at the last close.
    net = curve[-1] - book["initial_usd"]
    costs = sum(fill["cost_usd"] for fill in book["fills"]) + book.get("exit_cost_usd", 0)
    results = [trade["net_pnl_usd"] for trade in book["closed_trades"]]
    wins, losses = [r for r in results if r > 0], [r for r in results if r < 0]
    return {
        "id": book["account_id"],
        "version": book["strategy"],
        "capital": book["initial_usd"],
        "net_usd": net,
        "gross_usd": net + costs,
        "costs_usd": costs,
        "buys": sum(fill["kind"] == "open" for fill in book["fills"]),
        "closed": len(results),
        "wins": len(wins),
        "won_usd": sum(wins),
        "losses": len(losses),
        "lost_usd": sum(losses),
        "max_drawdown": drawdown,
        "open": [
            {key: position[key] for key in ("opened_at", "qty", "avg_price", "last_price")}
            | {"symbol": symbol}
            for symbol, position in book["positions"].items()
        ],
        "rejections": {
            reason: n for reason, n in book.get("rejections", {}).items() if reason != NOT_A_SIGNAL
        },
        "halted": bool(book.get("halted")),
    }


def _failed(identifier, entry):
    return {
        "id": identifier,
        "kind": "paper",
        "name": entry.get("name", identifier),
        "summary": entry.get("summary", ""),
        "description": entry.get("description", ""),
        "status": "error",
        "status_detail": None,
        "missing_closes": [],
        "ended": False,
        **dict.fromkeys(
            (
                *("start", "end", "first_data_at", "as_of", "heartbeat", "next_decision_at"),
                *("late_hours", "cost_bps_per_side"),
            )
        ),
        "has_quotes": False,
        "accounts": None,
        "versions": [],
        "main": None,
        "capitals": [],
        "symbols": [],
        "facts": [],
    } | _totals([])


def _study(entry):
    base = _failed(entry["id"], entry) | {"kind": "study"}
    try:
        manifest = _json(REPO / entry["path"] / "manifest.json")
        if manifest is None:
            return base | {"status": "pending"}
        counts = manifest["row_counts"]
        facts = [{"label": label, "value": f"{counts[key]:,}"} for key, label in STUDY_FACTS.items()]
        return base | {"status": "ready", "end": manifest["through"], "facts": facts}
    except (OSError, ValueError, KeyError, TypeError):
        return base


def _weekly_entry(identifier):
    entry = next((row for row in _config().get("weekly", []) if row["id"] == identifier), None)
    if entry is None:
        raise HTTPException(404, "Prueba no encontrada")
    return entry


def _weekly_result(entry):
    path = data_dir() / "weekly" / entry["id"] / "resultado.json"
    return _cached(path, lambda file: live_weekly.read(file, entry)) if path.is_file() else None


def _weekly(entry, now):
    base = _failed(entry["id"], entry) | {"kind": "weekly"}
    try:
        result = _weekly_result(entry)
        figures = live_weekly.summary(result, entry["stake_usd"]) if result else {}
        kept = {key: figures.get(key) for key in ("net_usd", "net_pct", "gross_usd", "costs_usd", "closed")}
        return base | live_weekly.status(entry, result, now) | kept
    except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError):
        return base


def _paper(root, entry, now):
    try:
        return _describe(root, entry, now)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError):
        return _failed(root.name, entry)


@router.get("/tests")
def tests():
    config, runs, now = _config(), _runs(), datetime.now(UTC)
    named = {entry["id"]: entry for entry in config.get("test", [])}
    order = [*named, *(name for name in runs if name not in named)]
    rows = [_paper(runs[name], named.get(name, {}), now) for name in order if name in runs]
    rows += [_weekly(entry, now) for entry in config.get("weekly", [])]
    rows += [_study(entry) for entry in config.get("study", [])]
    rows = [row for row in rows if not (row["ended"] and named.get(row["id"], {}).get("hidden"))]
    # Live runs, then studies, then finished runs. In each, first the tests marked "first" and then config order.
    first = {entry["id"] for kind in ("test", "weekly") for entry in config.get(kind, []) if entry.get("first")}
    rows.sort(key=lambda row: (2 if row["ended"] else row["kind"] == "study", row["id"] not in first))
    return {"now": now.isoformat(), "tests": rows}


@router.get("/tests/{identifier}")
def detail(identifier: str):
    state = _state(_run(identifier))
    if state is None:
        return {"accounts": [], "fills": []}
    result = {"accounts": [_account(book) for book in state["portfolios"]], "fills": _fills(state)}
    return result | {"daily": _daily(state, datetime.now(UTC))}


def _daily(state, now):
    """Purchases each account already made today, against the engine's daily limit. None when a run has none."""
    if profile_for(state.get("market")) is None:
        return None
    today = now.astimezone(TRADING_DAY).date()
    midnight = datetime.combine(today + timedelta(days=1), datetime.min.time(), TRADING_DAY)
    return {
        "limit": CapitalConfig().max_trades_per_day,
        "resets_at": midnight.astimezone(UTC).isoformat(),
        "used": {
            book["account_id"]: sum(
                fill["kind"] == "open" and _time(fill["ts"]).astimezone(TRADING_DAY).date() == today
                for fill in book["fills"]
            )
            for book in state["portfolios"]
        },
    }


def _hurdle(costs):
    """Round-trip cost, and the smallest price gain whose cost stays under the engine's share of it."""
    cross = costs.round_trip_fraction(1, 1, 1) / 2 - costs.commission_usd
    return 2 * cross, 2 * cross / (DEFAULT_COST_TO_REWARD - cross)


@router.get("/tests/{identifier}/hurdle")
def hurdle(identifier: str):
    """How far each coin's latest buy signal was from paying for its own cost."""
    root = _run(identifier)
    schedule = _artifact(root / "schedule.json") or {}
    profile = profile_for(schedule.get("market"))
    if "feed" not in schedule or profile is None or profile.session_based:
        return {"available": False, "signals": []}
    found = reasoning(identifier)
    if found["state"] != "ready":
        return {"available": False, "signals": []}
    cost, need = _hurdle(profile.costs.crypto)
    closes, latest = {}, {}
    signals = [row for row in found["events"] if row["kind"] == "signal" and row["target"] is not None]
    for row in signals:
        symbol = row["symbol"]
        if symbol not in closes:
            bars = read_bars(Path(schedule["feed"]), symbol)["bars"]
            closes[symbol] = {bar["time"] + 3_600_000: bar["close"] for bar in bars}
        price = closes[symbol].get(int(_time(row["at"]).timestamp() * 1000))
        if price is None:
            continue
        gain = row["target"] / price - 1
        seen = latest.setdefault(symbol, {"symbol": symbol, "at": row["at"], "gain": gain, "best": gain})
        if seen["at"] == row["at"]:
            seen["gain"] = max(seen["gain"], gain)
        seen["best"] = max(seen["best"], gain)
    return {
        "available": True,
        "cost": cost,
        "need": need,
        "since": min((row["at"] for row in signals), default=None),
        "signals": sorted(latest.values(), key=lambda row: -row["best"]),
    }


@router.get("/tests/{identifier}/bars")
def bars(identifier: str, symbol: str):
    root = _run(identifier)
    schedule = _artifact(root / "schedule.json") or {}
    if schedule.get("market") == live_trend.MARKET and symbol == live_trend.SYMBOL:
        return bar_rows(root / "bars.parquet", symbol)
    if schedule.get("market") in live_trend_week.MAIN and symbol in schedule["symbols"]:
        return bar_rows(live_trend_week.bars_path(root, symbol), symbol)
    return read_bars(Path(schedule["feed"]) if "feed" in schedule else None, symbol)


@router.get("/tests/{identifier}/prices")
def prices(identifier: str):
    schedule = _artifact(_run(identifier) / "schedule.json") or {}
    folder = schedule.get("quote_dir")
    files = sorted(Path(folder).glob("robinhood-????????.jsonl")) if folder else []
    if not files:
        return {"prices": []}
    with files[-1].open("rb") as stream:
        size = stream.seek(0, 2)
        stream.seek(max(0, size - QUOTE_TAIL_BYTES))
        lines = stream.read().splitlines()
    now, latest = datetime.now(UTC), {}
    for line in lines:
        try:
            row = json.loads(line)
            latest[row["symbol"]] = {
                **{key: row[key] for key in ("symbol", "bid", "ask", "mid", "received_at")},
                "age_seconds": (now - _time(row["received_at"])).total_seconds(),
            }
        except (ValueError, KeyError, TypeError):
            continue  # the tail starts mid-line, and the last line may still be being written
    return {"prices": sorted(latest.values(), key=lambda row: row["symbol"])}


def _local_days(stamps):
    """Puerto Rico dates. An event exactly at local midnight closes the day that just ended."""
    moments = pd.to_datetime(stamps, utc=True, format="ISO8601") - pd.Timedelta(microseconds=1)
    return moments.tz_convert(ZONE).strftime("%Y-%m-%d")


def _periods(equity, days, base, closed, size):
    """Chain each period's last equity on the previous one's."""
    rows = []
    for name, end in equity.groupby(days.str[:size]).last().items():
        count = sum(n for day, n in closed.items() if day.startswith(name))
        rows.append(
            {"period": name, "pct": float(end / base - 1), "usd": float(end - base), "closed": int(count)}
        )
        base = end
    return rows


@router.get("/tests/{identifier}/calendar")
def calendar(identifier: str, version: str = "", capital: float | None = None):
    state = _state(_run(identifier))
    books = [
        book
        for book in (state["portfolios"] if state else [])
        if (not version or book["strategy"] == version)
        and (capital is None or book["initial_usd"] == capital)
    ]
    # The first mark is the opening balance, not a result.
    marks = {
        book["account_id"]: {row["ts"]: row["equity"] for row in book["equity_history"][1:]} for book in books
    }
    if not any(marks.values()):
        return {"available": False, "days": [], "months": []}
    frame = pd.DataFrame(marks)
    frame.index = pd.to_datetime(frame.index, utc=True, format="ISO8601")
    opening = {book["account_id"]: book["initial_usd"] for book in books}
    equity = frame.sort_index().ffill().fillna(opening).sum(axis=1)
    days = pd.Series(_local_days(equity.index), index=equity.index)
    exits = [trade["closed_at"] for book in books for trade in book["closed_trades"]]
    closed = pd.Series(_local_days(pd.Index(exits))).value_counts().to_dict() if exits else {}
    base = sum(opening.values())
    return {
        "available": True,
        "days": _periods(equity, days, base, closed, 10),
        "months": _periods(equity, days, base, closed, 7),
    }


def _weekly_or_error(entry):
    try:
        return _weekly_result(entry)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError):
        raise HTTPException(503, "Los datos de esta prueba no se pueden leer") from None


@router.get("/weekly/{identifier}")
def weekly(identifier: str):
    entry = _weekly_entry(identifier)
    result, stake = _weekly_or_error(entry), entry["stake_usd"]
    if result is None:
        empty = dict.fromkeys(("updated_at", "last_bar", "summary"))
        return empty | {"sessions": 0, "discarded": 0, "trades": [], "fills": [], "bars": []}
    return result | {"summary": live_weekly.summary(result, stake), "fills": live_weekly.fills(result, stake)}


@router.get("/weekly/{identifier}/calendar")
def weekly_calendar(identifier: str):
    entry = _weekly_entry(identifier)
    result, stake = _weekly_or_error(entry), entry["stake_usd"]
    if not result or not result["trades"]:
        return {"available": False, "days": [], "months": []}
    stamps = [trade["closed_at"] for trade in result["trades"]]
    equity = stake + pd.Series([trade["net_usd"] for trade in result["trades"]]).cumsum()
    days = pd.Series(_local_days(stamps))
    closed = days.value_counts().to_dict()
    # Every trade uses the same stake, so each period is measured against it and not against a growing balance.
    rows = {size: _periods(equity, days, stake, closed, size) for size in (10, 7)}
    for row in [*rows[10], *rows[7]]:
        row["pct"] = row["usd"] / stake
    return {"available": True, "days": rows[10], "months": rows[7]}


def _study_days(path):
    """Net result by version, cost and Puerto Rico day, for closed trades outside the reserved period."""
    until = pd.Timestamp(_config()["history_visible_until"], tz="UTC")
    frame = pd.read_csv(path, usecols=["scenario", "variant", "exit_at", "net_pnl"])
    exits = pd.to_datetime(frame.exit_at, utc=True, format="ISO8601")
    frame = frame[exits < until]
    frame = frame.assign(day=_local_days(pd.Index(frame.exit_at)))
    return frame.groupby(["scenario", "variant", "day"]).net_pnl.agg(["sum", "count"])


@router.get("/history/calendar")
def history(version: str = "", scenario: str = "binance_us"):
    until = _config().get("history_visible_until")
    if not isinstance(until, date):
        return {"available": False, "days": [], "months": []}
    try:
        table = _cached(data_dir() / "reports/bot-costs-study/trades.csv", _study_days)
    except (OSError, ValueError, KeyError):
        raise HTTPException(503, "El historial simulado no se puede leer") from None
    if table is None or table.empty:
        return {"available": False, "hidden_from": until.isoformat(), "days": [], "months": []}
    versions = sorted(table.index.unique("variant"))
    version = version or versions[0]
    chosen = table[
        (table.index.get_level_values("scenario") == scenario)
        & (table.index.get_level_values("variant") == version)
    ].droplevel(["scenario", "variant"])

    def rows(size):
        # Study accounts restart at the same capital every January, so results add up instead of compounding.
        return [
            {
                "period": name,
                "pct": float(row["sum"] / STUDY_CAPITAL),
                "usd": float(row["sum"]),
                "closed": int(row["count"]),
            }
            for name, row in chosen.groupby(chosen.index.str[:size]).sum().iterrows()
        ]

    return {
        "available": True,
        "hidden_from": until.isoformat(),
        "version": version,
        "versions": versions,
        "days": rows(10),
        "months": rows(7),
    }


STUDY_COLUMNS = [
    *("family", "symbol", "signal_at", "status", "reasons", "counted", "reference_close"),
    *("hypothetical_exit_at", "exit_reason", "net_bps"),
]
STUDY_PAGE = 40


def _study_signals(path):
    """Every saved signal that started and ended outside the reserved period."""
    until = pd.Timestamp(_config()["history_visible_until"], tz="UTC")
    frame = pd.read_parquet(path, columns=STUDY_COLUMNS)
    ended = frame.hypothetical_exit_at.isna() | (frame.hypothetical_exit_at < until)
    return frame[(frame.signal_at < until) & ended].sort_values("signal_at", ascending=False)


def _average(frame):
    """Hypothetical net result per signal. Repeated signals overlap an earlier one, so they do not count."""
    net = frame.net_bps[frame.counted].dropna()
    return {
        "counted": len(net),
        "net_pct": float(net.mean() / 10_000) if len(net) else None,
        "won": float((net > 0).mean()) if len(net) else None,
    }


@router.get("/studies/{identifier}")
def study(identifier: str, reason: str = "", status: str = "", family: str = "", symbol: str = ""):
    entry = next((row for row in _config().get("study", []) if row["id"] == identifier), None)
    if entry is None:
        raise HTTPException(404, "Estudio no encontrado")
    try:
        frame = _cached(REPO / entry["path"] / "signals.parquet", _study_signals)
    except (OSError, ValueError, KeyError):
        raise HTTPException(503, "El registro de este estudio no se puede leer") from None
    if frame is None:
        return {"available": False}
    options = {"families": sorted(frame.family.unique()), "symbols": sorted(frame.symbol.unique())}
    if family:
        frame = frame[frame.family == family]
    if symbol:
        frame = frame[frame.symbol == symbol]
    parts = {name: frame[frame.status == name] for name in ("executed", "rejected")}
    lists = parts["rejected"].reasons.str.split("|")
    exploded = parts["rejected"].assign(code=lists).explode("code")
    reasons = [
        {"code": code, "signals": len(rows), **_average(rows)} for code, rows in exploded.groupby("code")
    ]
    shown = frame if not status else frame[frame.status == status]
    if reason:
        shown = shown.loc[shown.index.isin(exploded.index[exploded.code == reason])]
    return options | {
        "available": True,
        "first": frame.signal_at.min().isoformat() if len(frame) else None,
        "last": frame.signal_at.max().isoformat() if len(frame) else None,
        "groups": {name: {"signals": len(rows), **_average(rows)} for name, rows in parts.items()},
        "reasons": sorted(reasons, key=lambda row: -row["signals"]),
        "total": len(shown),
        "rows": [
            {
                "at": row.signal_at.isoformat(),
                "symbol": row.symbol,
                "family": row.family,
                "status": row.status,
                "reasons": row.reasons.split("|") if row.reasons else [],
                "price": row.reference_close,
                "exit": row.exit_reason if isinstance(row.exit_reason, str) else None,
                "net_pct": row.net_bps / 10_000 if pd.notna(row.net_bps) else None,
            }
            for row in shown.head(STUDY_PAGE).itertuples()
        ],
    }


_replays = {}
_replay_state = threading.Lock()
_one_replay = threading.Lock()


def _replay(root, key):
    """Run the replay in a low-priority child, one at a time, so neither the API nor a worker slows down."""
    try:
        with _one_replay:
            done = subprocess.run(
                ["nice", "-n", "15", sys.executable, "-m", "quant_ai.api.live_replay", str(root)],
                capture_output=True,
                timeout=REPLAY_TIMEOUT,
                check=True,
            )
        result = json.loads(done.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        result = None
    with _replay_state:
        # After a failure, keep showing the last good hour, marked as old, and try again with the next hour.
        kept = _replays.get(root, {}).get("result")
        shown = result or kept or unavailable("No se pudo recalcular el razonamiento de esta hora.")
        _replays[root] = {"key": key, "result": shown, "running": None, "failed": result is None}


@router.get("/tests/{identifier}/reasoning")
def reasoning(identifier: str):
    root = _run(identifier)
    state = _state(root)
    if state is None:
        return unavailable("La prueba todavía no ha guardado su primera hora.") | {"stale": False}
    if state.get("market") == live_trend.MARKET:
        return live_trend.reasoning(_artifact(root / "state.json"))
    if state.get("market") in live_trend_week.MAIN:
        return _cached(root / "state.json", _week_reasoning)
    key = (state["configuration"], state["as_of"])
    with _replay_state:
        entry = _replays.setdefault(root, {"key": None, "result": None, "running": None})
        current = entry["key"] == key
        if not current and entry["running"] is None:
            entry["running"] = key
            threading.Thread(target=_replay, args=(root, key), daemon=True).start()
        result = entry["result"]
    if result is None:
        return unavailable(None) | {"state": "computing", "stale": False}
    return result | {"stale": not current or entry.get("failed", False)}
