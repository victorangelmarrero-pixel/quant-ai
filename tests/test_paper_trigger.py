import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import paper_trigger as pt  # noqa: E402

START = pd.Timestamp("2025-06-01", tz="UTC")
STEP, HOUR = pt.ts.STEP, pt.sl.HOUR


class Exchange:
    def __init__(self):
        first = START - pt.pw.WARMUP
        clock = pd.date_range(first, START + pd.Timedelta(days=4), freq="5min", name="ts")
        steps = np.random.default_rng(11).normal(0.00002, 0.0018, len(clock))
        close = 100 * np.exp(np.cumsum(steps))
        opened = np.r_[close[0], close[:-1]]
        self.fine = pd.DataFrame({
            "ts": clock, "open": opened, "high": np.maximum(opened, close) * 1.0005,
            "low": np.minimum(opened, close) * 0.9995, "close": close, "volume": 1e5,
            "dividend": np.nan, "split_ratio": np.nan})[pt.BAR_COLUMNS]
        hours = self.fine.groupby(self.fine.ts.dt.floor("h")).agg(
            {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}).reset_index()
        self.hours = hours.assign(dividend=np.nan, split_ratio=np.nan)[pt.BAR_COLUMNS]

    def fetch_ohlcv(self, _symbol, timeframe, first, last):
        bars = self.fine if timeframe is pt.Timeframe.M5 else self.hours
        return bars[(bars.ts >= first) & (bars.ts < last)]


@pytest.fixture
def small(monkeypatch):
    monkeypatch.setattr(pt, "SYMBOLS", ("BTC/USD", "ETH/USD"))
    monkeypatch.setattr(pt, "DURATION", pd.Timedelta(days=1))


def alerts(root):
    return [json.loads(line) for line in (root / "alerts.jsonl").read_text().splitlines()]


def test_alerts_are_recorded_at_the_moment_and_purchases_match_them(small, tmp_path):
    exchange = Exchange()
    steps, once = tmp_path / "steps", tmp_path / "once"
    for root in (steps, once):
        root.mkdir()
        pt.schedule(root, START, START - HOUR, True)
        assert pt.step(root, START, START - HOUR, exchange, True) == "waiting"
    # Every 5 minutes for 6 hours, then asleep until the end.
    for slot in pd.date_range(START, START + 6 * HOUR, freq=STEP):
        pt.step(steps, START, slot + pt.SETTLE, exchange, True)
    end = START + pt.DURATION + HOUR
    assert pt.step(steps, START, end, exchange, True) == "complete"
    assert pt.step(once, START, end, exchange, True) == "complete"
    a, b = (json.loads((r / "state.json").read_text()) for r in (steps, once))
    assert a["portfolios"] == b["portfolios"] and len(a["portfolios"]) == 8

    def essentials(rows):
        return [{k: v for k, v in r.items() if k not in ("seen_at", "late", "seen_price")} for r in rows]

    seen = alerts(steps)
    assert essentials(seen) == essentials(alerts(once))
    on_time = [r for r in seen if r["at"] <= (START + 6 * HOUR).isoformat()]
    assert on_time and all(not r["late"] and r["seen_price"] for r in on_time)
    assert all(r["late"] for r in seen if r["at"] > (START + 6 * HOUR).isoformat())
    buys = [f for p in a["portfolios"] for f in p["fills"] if f["side"] == "buy"]
    assert buys and all(0 < f["stop"] < f["raw_price"] for f in buys)
    # The first purchase of each coin happens at the moment the conditions were first met.
    first_alert = {}
    for r in seen:
        if r["event"] == "conditions_met" and r["rule"] == "momentum":
            first_alert.setdefault(r["symbol"], r["at"])
    book = next(p for p in a["portfolios"] if p["account_id"] == "momentum-trigger")
    first_buy = {}
    for f in book["fills"]:
        if f["side"] == "buy":
            first_buy.setdefault(f["symbol"], f["at"])
    assert first_buy and all(first_alert[s] <= at for s, at in first_buy.items())


def test_changed_history_is_refused(small, tmp_path):
    exchange = Exchange()
    pt.schedule(tmp_path, START, START - HOUR, True)
    pt.step(tmp_path, START, START + pt.DURATION / 2 + STEP + pt.SETTLE, exchange, True)
    path = tmp_path / "state.json"
    state = json.loads(path.read_text())
    book = next(p for p in state["portfolios"] if p["fills"])
    book["fills"][0]["raw_price"] *= 2
    path.write_text(json.dumps(state))
    with pytest.raises(ValueError, match="rewrote saved fills"):
        pt.step(tmp_path, START, START + pt.DURATION + HOUR, exchange, True)


def test_verdict_follows_the_written_conditions():
    def books(trigger, hour, trades=20):
        return [{"account_id": f"{r}-{m}", "summary": {"final_equity": v, "trades": trades,
                                                       "max_drawdown_usd": 100}}
                for r in pt.ts.RULES for m, v in (("trigger", trigger), ("hour", hour))]

    assert pt.verdict(books(10_100, 10_000))["result"] == "pass"
    assert pt.verdict(books(9_900, 9_800))["fails"] == ["profit"]
    assert pt.verdict(books(10_100, 10_000, trades=5))["result"] == "inconclusive"
