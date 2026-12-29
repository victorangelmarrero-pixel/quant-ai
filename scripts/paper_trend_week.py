"""Paper test of T4 (trend, up to 7 days, only above the 200-day average) with fictitious money.

Rules: docs/crypto_trend_week_preregistration.md. Every run replays the study's engine from the start over the
bars saved so far, and stops if anything already saved would change. It cannot place real orders.
"""

from __future__ import annotations

import argparse
import fcntl
import json
from contextlib import closing
from datetime import UTC, datetime

import pandas as pd
import shadow_candidates as sc
import shadow_log as sl

from quant_ai.backtest.engine import RAW, MarketSeries
from quant_ai.data.models import BAR_COLUMNS, AssetClass, Timeframe
from quant_ai.data.providers.coinbase import CoinbaseProvider
from quant_ai.data.validation import row_integrity_mask, utc_timestamps
from quant_ai.phase7.engine import utc, write_json

ROOT = sl.ROOT / "data/paper/crypto-trend-week"
PREREG = sl.ROOT / "docs/crypto_trend_week_preregistration.md"
VERSION = "T4"
SYMBOLS = tuple(s for s in sl.PROFILE.symbols if s != "LTC/USD")
WARMUP = pd.Timedelta(days=215)  # 200 days for the average, plus margin for missing hours.
DURATION = pd.Timedelta(days=180)
BELOW_AVERAGE = "below_200_day_average"


def bars_path(root, symbol):
    return root / "bars" / f"{symbol.replace('/', '-')}.parquet"


def update_bars(root, symbol, start, last, provider):
    """Append completed bars without changing accepted ones."""
    path = bars_path(root, symbol)
    old = pd.read_parquet(path) if path.exists() else None
    first = start - WARMUP if old is None else old.ts.iloc[-1] + sl.HOUR
    if first >= last:
        return old
    fresh = provider.fetch_ohlcv(symbol, Timeframe.H1, first, last)[BAR_COLUMNS].reset_index(drop=True)
    # Wait for the newest hour instead of accepting a gap that may still be filled.
    if fresh.empty or fresh.ts.iloc[-1] != last - sl.HOUR:
        raise ValueError(f"{symbol} is missing the latest completed hour")
    if (
        not utc_timestamps(fresh.ts) or not fresh.ts.is_monotonic_increasing or fresh.ts.duplicated().any()
        or fresh.ts.iloc[0] < first or not row_integrity_mask(fresh).all()
    ):
        raise ValueError(f"invalid {symbol} bars")
    bars = fresh if old is None else pd.concat([old, fresh], ignore_index=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".pending")
    bars.to_parquet(temporary, index=False)
    temporary.replace(path)
    return bars


def series(frames, start):
    """Same history before the first trade as in the study."""
    markets = []
    for symbol, bars in frames.items():
        first = max(0, int(bars.ts.searchsorted(start)) - sc.SMA_BARS - 60)
        bars = bars.iloc[first:].reset_index(drop=True)
        markets.append(MarketSeries(symbol, AssetClass.CRYPTO, Timeframe.H1, bars, price_basis=RAW))
    return markets


def signals(strategy, result, markets, start, end):
    """Every signal: taken, rejected by the risk rules, or filtered by the 200-day average."""
    fills = {(f.symbol, f.at) for f in result.fills if f.side == "buy"}
    rejected = {}
    for event in result.audit:
        if event.action == "reject":
            rejected.setdefault((event.symbol, event.at), []).append(event.reason)
    rows = []
    for event in result.audit:
        if event.action == "order" and event.reason == "entry" and start <= event.at < end:
            key = event.symbol, event.at
            reasons = [] if key in fills else rejected.get(key, ["no_price_at_next_open"])
            rows.append({"at": event.at, "symbol": event.symbol, "stop": event.stop,
                         "status": "taken" if key in fills else "discarded", "reasons": reasons})
    if isinstance(strategy, sc.Modified):
        for market in markets:
            bars = market.bars
            wanted = strategy._base.compute(bars).long_entry.astype(bool)
            kept = strategy.compute(bars).long_entry.astype(bool)
            at = bars.ts + sl.HOUR
            for stamp in at[wanted & ~kept & (at >= start) & (at < end)]:
                rows.append({"at": stamp, "symbol": market.symbol, "stop": None, "status": "discarded",
                             "reasons": [BELOW_AVERAGE]})
    return sorted(rows, key=lambda row: (row["at"], row["symbol"]))


def book(name, markets, start, end):
    strategy, result = sc.run_book(name, markets, start, end)
    row, trades = sc.summarize(name, 1, result, markets, start, end)
    log = signals(strategy, result, markets, start, end)
    stops = {(s["symbol"], s["at"]): s["stop"] for s in log if s["status"] == "taken"}
    fills = [{"symbol": f.symbol, "at": f.at, "side": f.side, "shares": f.shares, "raw_price": f.raw_price,
              "costs": f.costs, "reason": f.reason} for f in result.fills]
    closed = set() if trades.empty else set(zip(trades.symbol, trades.entry_at, strict=True))
    positions = [f | {"stop": stops[f["symbol"], f["at"]]} for f in fills
                 if f["side"] == "buy" and (f["symbol"], f["at"]) not in closed]
    if len({p["symbol"] for p in positions}) != len(positions):
        raise AssertionError(f"more than one open position per coin in {name}")
    if any(stop is None for stop in stops.values()):
        raise AssertionError(f"a position without a stop loss in {name}")
    return plain({"account_id": name, "initial_usd": sl.CAPITAL, "summary": row, "positions": positions,
                  "trades": trades.to_dict("records"), "fills": fills, "signals": log})


def plain(value):
    def convert(item):
        return item.isoformat() if hasattr(item, "isoformat") else item.item()

    return json.loads(json.dumps(value, default=convert, allow_nan=False))


def check_history(before, after):
    for old, new in zip(before["portfolios"], after["portfolios"], strict=True):
        for field in ("trades", "fills", "signals"):
            if new[field][: len(old[field])] != old[field]:
                raise ValueError(f"replay rewrote saved {field} in {old['account_id']}")


def verdict(portfolios):
    """The preregistered conditions, read once at the end."""
    rows = {p["account_id"]: {"net": 0.0, "max_drawdown_usd": 0.0} | p["summary"] for p in portfolios}
    row = rows[VERSION]
    if row["trades"] < 30:
        return {"result": "inconclusive", "fails": ["trades"]}
    best = max((rows[name] for name in sc.CURRENT), key=lambda r: r["net"])
    fails = sc.failures(row, best)
    if row["final_equity"] <= sl.CAPITAL:
        fails.append("final_equity")
    if row["net"] <= row["same_money_in_market"]:
        fails.append("market")
    return {"result": "fail" if fails else "pass", "fails": fails}


def run_once(root=ROOT, *, start=None, now=None, provider=None, simulated=False):
    now = utc(now if now is not None else datetime.now(UTC))
    root.mkdir(parents=True, exist_ok=True)
    with (root / "worker.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            return _run_locked(root, start, now, provider, simulated)
        except Exception as exc:
            reason = str(exc) if isinstance(exc, (ValueError, AssertionError)) else type(exc).__name__
            write_json(root / "health.json", {
                "status": "blocked", "heartbeat": now.isoformat(), "reason": reason,
                "simulated_clock": simulated,
            })
            raise


def _run_locked(root, start, now, provider, simulated):
    schedule = root / "schedule.json"
    policy = {
        "market": "crypto-trend-week", "version": VERSION, "symbols": list(SYMBOLS),
        "capital_usd": sl.CAPITAL, "duration_days": DURATION.days, "simulated_clock": simulated,
        "round_trip_cost_pct": 100 * sl.PROFILE.costs.crypto.round_trip_fraction(1),
        "preregistration_sha256": sl.digest(PREREG),
    }
    if schedule.exists():
        saved = json.loads(schedule.read_bytes())
        begin = utc(saved["start"])
        if saved != policy | {"start": begin.isoformat()} or (start is not None and utc(start) != begin):
            raise ValueError("settings differ from the saved schedule")
    else:
        if start is None or (begin := utc(start)) != begin.floor("h") or begin <= now:
            raise ValueError("first run needs a future --start on the hour")
        write_json(schedule, policy | {"start": begin.isoformat()})
    finish = begin + DURATION
    if now < begin + sl.HOUR:
        write_json(root / "health.json", {"status": "waiting", "heartbeat": now.isoformat(),
                                          "reason": "waiting for the start", "simulated_clock": simulated})
        return None
    end = min(now.floor("h"), finish)
    if provider is None:
        with closing(CoinbaseProvider()) as client:
            frames = {s: update_bars(root, s, begin, end, client) for s in SYMBOLS}
    else:
        frames = {s: update_bars(root, s, begin, end, provider) for s in SYMBOLS}
    markets = series(frames, begin)
    portfolios = [book(name, markets, begin, end) for name in (VERSION, *sc.CURRENT)]
    state = {
        "market": "crypto-trend-week", "label": "SIMULATED REHEARSAL" if simulated else "PAPER EXPERIMENT",
        "simulated_clock": simulated, "start": begin.isoformat(), "as_of": end.isoformat(),
        "window_end": finish.isoformat(), "portfolios": portfolios,
        "verdict": verdict(portfolios) if end == finish else None,
    }
    path = root / "state.json"
    seen = {}
    if path.exists():
        before = json.loads(path.read_bytes())
        check_history(before, state)
        seen = before["first_recorded"]
    # When each fill was first computed, so hours recovered after sleep can be told apart.
    state["first_recorded"] = {
        key: seen.get(key, now.isoformat()) for p in portfolios for f in p["fills"]
        for key in [f"{p['account_id']}|{f['symbol']}|{f['at']}|{f['side']}"]
    }
    write_json(path, state)
    write_json(root / "health.json", {
        "status": "complete" if end == finish else "healthy", "heartbeat": now.isoformat(),
        "as_of": end.isoformat(), "portfolio_count": len(portfolios), "simulated_clock": simulated,
    })
    return state


def due(root, now):
    try:
        health = json.loads((root / "health.json").read_bytes())
    except FileNotFoundError:
        return True
    return health["status"] != "complete" and not (
        health["status"] == "healthy" and utc(health["as_of"]) >= now.floor("h")
    )


class Snapshot:
    """The frozen design data served as if it were the exchange. Never past June 2024."""

    def fetch_ohlcv(self, symbol, _timeframe, first, last):
        cutoff = sl.cutoff_for(sl.DESIGN_END)
        if last > cutoff:
            raise ValueError("the rehearsal cannot read past the design period")
        bars = sl.load_bars(sl.SNAPSHOT / f"id-{symbol.encode().hex()}/1h.parquet", last)
        return bars[bars.ts >= first]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("start").add_argument("--start", required=True)
    commands.add_parser("run-if-due")
    args = parser.parse_args()
    if args.command == "start":
        run_once(start=args.start)
    elif (ROOT / "schedule.json").exists() and due(ROOT, utc(datetime.now(UTC))):
        run_once()


if __name__ == "__main__":
    main()
