"""Paper test of "calma y ruptura" (rule B of the coin lab) with fictitious money.

Rules: docs/crypto_calm_breakout_preregistration.md. Same procedure as T4 (scripts/paper_trend_week.py): every
run replays the engine from the start over the bars saved so far, and stops if anything already saved would
change. It cannot place real orders.
"""

from __future__ import annotations

import argparse
import fcntl
import json
from contextlib import closing
from datetime import UTC, datetime

import pandas as pd
import paper_trend_week as week
import shadow_candidates as sc
import shadow_log as sl

from quant_ai import indicators as ind
from quant_ai.backtest.engine import run_backtest
from quant_ai.config import CapitalConfig, TradingMode
from quant_ai.data.providers.coinbase import CoinbaseProvider
from quant_ai.phase7 import engine
from quant_ai.phase7.engine import utc, write_json
from quant_ai.risk.engine import RiskEngine

MARKET = "crypto-calm-breakout"
ROOT = sl.ROOT / "data/paper" / MARKET
PREREG = sl.ROOT / "docs/crypto_calm_breakout_preregistration.md"
VERSION = "CALMA"
SYMBOLS = week.SYMBOLS
DURATION = pd.Timedelta(days=180)
WIDTH_BARS, QUIET_BARS, QUIET_SHARE, RECENT = 72, 90 * 24, 0.2, 24
AVERAGE_BARS = 50 * 24
STOP_ATR = 2
HOLD = 168
ACCOUNT_STOP_PCT = 100


class CalmBreakout:
    """Buy the break of the 3-day high after a quiet spell, above the 50-day average."""

    entry_indicators = ("high_before", "average")

    def __init__(self):
        self._base = next(v.strategy for v in engine.variants() if v.name == "trend_following-1-fixed")

    def __getattr__(self, name):
        if name.startswith("__") or name == "_base":
            raise AttributeError(name)
        return getattr(self._base, name)

    def compute(self, frame):
        close = frame.close.astype(float)
        atr = ind.atr(frame.high, frame.low, close)
        width = 4 * close.rolling(WIDTH_BARS).std(ddof=0) / close.rolling(WIDTH_BARS).mean()
        limit = width.rolling(QUIET_BARS).quantile(QUIET_SHARE)
        # Quiet in any of the 24 bars before this one.
        quiet = (width <= limit).astype(float).shift(1).rolling(RECENT).max() > 0
        high_before = frame.high.shift(1).rolling(WIDTH_BARS).max()
        average = close.rolling(AVERAGE_BARS).mean()
        return pd.DataFrame({
            "close": close, "atr": atr, "width": width, "quiet_limit": limit, "quiet": quiet,
            "high_before": high_before, "average": average,
            "long_entry": quiet & (close > high_before) & (close > average),
            "short_entry": False, "exit_long": False, "exit_short": False, "avoid": False,
            "stop_dist": STOP_ATR * atr, "tp_dist": close * sc.NO_TARGET,
        })


def book(markets, start, end):
    strategy = CalmBreakout()
    # As sc.run_strategy, without its 30% account stop: Victor wants none in new fictitious-money tests.
    result = run_backtest(
        markets, strategy, as_of=end, trade_start=start, costs=sl.PROFILE.costs,
        capital=CapitalConfig(starting_capital_usd=sl.CAPITAL, max_position_pct_of_equity=15,
                              drawdown_halt_pct=ACCOUNT_STOP_PCT),
        risk_engine=RiskEngine(None, config=engine.RISK_CONFIG, costs=sl.PROFILE.costs, mode=TradingMode.PAPER),
        position_usd=sl.CAPITAL * engine.POSITION_FRACTION, max_holding_bars=HOLD,
        risk_candidate_assumptions={
            (strategy.name, m.symbol, m.timeframe): engine.ASSUMED_EDGE_BPS for m in markets
        },
    )
    row, trades = sc.summarize(VERSION, 1, result, markets, start, end)
    log = week.signals(strategy, result, markets, start, end)
    stops = {(s["symbol"], s["at"]): s["stop"] for s in log if s["status"] == "taken"}
    fills = [{"symbol": f.symbol, "at": f.at, "side": f.side, "shares": f.shares, "raw_price": f.raw_price,
              "costs": f.costs, "reason": f.reason} for f in result.fills]
    closed = set() if trades.empty else set(zip(trades.symbol, trades.entry_at, strict=True))
    positions = [f | {"stop": stops[f["symbol"], f["at"]]} for f in fills
                 if f["side"] == "buy" and (f["symbol"], f["at"]) not in closed]
    if len({p["symbol"] for p in positions}) != len(positions):
        raise AssertionError("more than one open position per coin")
    if any(stop is None for stop in stops.values()):
        raise AssertionError("a position without a stop loss")
    return week.plain({"account_id": VERSION, "initial_usd": sl.CAPITAL, "summary": row,
                       "positions": positions, "trades": trades.to_dict("records"),
                       "fills": fills, "signals": log})


def verdict(row):
    """The preregistered conditions, read once at the end."""
    if row["trades"] < 30:
        return {"result": "inconclusive", "fails": ["trades"]}
    checks = {
        "net": row["net"] > 0,
        "final_equity": row["final_equity"] > sl.CAPITAL,
        "market": row["net"] > row["same_money_in_market"],
        "loss_smaller_than_win": -row["avg_loss"] < row["avg_win"],
        "cost": row["cost_to_gross"] is not None and row["cost_to_gross"] <= 0.5,
    }
    fails = [name for name, passed in checks.items() if not passed]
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
        "market": MARKET, "version": VERSION, "symbols": list(SYMBOLS),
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
            frames = {s: week.update_bars(root, s, begin, end, client) for s in SYMBOLS}
    else:
        frames = {s: week.update_bars(root, s, begin, end, provider) for s in SYMBOLS}
    portfolios = [book(week.series(frames, begin), begin, end)]
    state = {
        "market": MARKET, "label": "SIMULATED REHEARSAL" if simulated else "PAPER EXPERIMENT",
        "simulated_clock": simulated, "start": begin.isoformat(), "as_of": end.isoformat(),
        "window_end": finish.isoformat(), "portfolios": portfolios,
        "verdict": verdict(portfolios[0]["summary"]) if end == finish else None,
    }
    path = root / "state.json"
    seen = {}
    if path.exists():
        before = json.loads(path.read_bytes())
        week.check_history(before, state)
        seen = before["first_recorded"]
    # When each fill was first computed, so hours recovered after sleep can be told apart.
    state["first_recorded"] = {
        key: seen.get(key, now.isoformat()) for f in portfolios[0]["fills"]
        for key in [f"{VERSION}|{f['symbol']}|{f['at']}|{f['side']}"]
    }
    write_json(path, state)
    write_json(root / "health.json", {
        "status": "complete" if end == finish else "healthy", "heartbeat": now.isoformat(),
        "as_of": end.isoformat(), "portfolio_count": len(portfolios), "simulated_clock": simulated,
    })
    return state


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("start").add_argument("--start", required=True)
    commands.add_parser("run-if-due")
    args = parser.parse_args()
    if args.command == "start":
        run_once(start=args.start)
    elif (ROOT / "schedule.json").exists() and week.due(ROOT, utc(datetime.now(UTC))):
        run_once()


if __name__ == "__main__":
    main()
