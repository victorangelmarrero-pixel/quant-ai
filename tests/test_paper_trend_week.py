import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import paper_trend_week as pw  # noqa: E402

START = pd.Timestamp("2025-06-01", tz="UTC")
HOUR = pw.sl.HOUR


class Exchange:
    """A rising market with a sharp fall, so there are entries, stops and hours below the average."""

    def __init__(self):
        clock = pd.date_range(START - pw.WARMUP, START + pd.Timedelta(days=40), freq="h", name="ts")
        steps = np.random.default_rng(7).normal(0.0002, 0.006, len(clock))
        steps[-600:-560] -= 0.01
        close = 100 * np.exp(np.cumsum(steps))
        opened = np.r_[close[0], close[:-1]]
        self.bars = pd.DataFrame({
            "ts": clock, "open": opened, "high": np.maximum(opened, close) * 1.002,
            "low": np.minimum(opened, close) * 0.998, "close": close, "volume": 1e6,
            "dividend": np.nan, "split_ratio": np.nan,
        })[pw.BAR_COLUMNS]

    def fetch_ohlcv(self, _symbol, _timeframe, first, last):
        return self.bars[(self.bars.ts >= first) & (self.bars.ts < last)]


@pytest.fixture
def small(monkeypatch):
    monkeypatch.setattr(pw, "SYMBOLS", ("BTC/USD", "ETH/USD"))
    monkeypatch.setattr(pw, "DURATION", pd.Timedelta(days=30))


def test_hourly_runs_match_one_run_and_every_trade_has_a_stop(small, tmp_path):
    exchange = Exchange()
    for root in ("steps", "once"):
        pw.run_once(tmp_path / root, start=START, now=START - HOUR, provider=exchange, simulated=True)
    for hours in (24, 25, 200, 201, 500):
        pw.run_once(tmp_path / "steps", now=START + hours * HOUR, provider=exchange, simulated=True)
    end = START + pd.Timedelta(days=31)
    steps, once = (pw.run_once(tmp_path / r, now=end, provider=exchange, simulated=True)
                   for r in ("steps", "once"))
    assert steps["portfolios"] == once["portfolios"] and steps["verdict"] == once["verdict"]
    mine = steps["portfolios"][0]
    taken = [s for s in mine["signals"] if s["status"] == "taken"]
    assert taken and all(s["stop"] > 0 for s in taken)
    assert {pw.BELOW_AVERAGE} <= {r for s in mine["signals"] for r in s["reasons"]}
    assert json.loads((tmp_path / "steps/health.json").read_text())["status"] == "complete"
    assert not pw.due(tmp_path / "steps", end)


def test_changed_history_blocks_the_run(small, tmp_path):
    exchange = Exchange()
    pw.run_once(tmp_path, start=START, now=START - HOUR, provider=exchange, simulated=True)
    pw.run_once(tmp_path, now=START + 300 * HOUR, provider=exchange, simulated=True)
    path = tmp_path / "state.json"
    state = json.loads(path.read_text())
    state["portfolios"][1]["fills"][0]["raw_price"] += 1
    path.write_text(json.dumps(state))
    with pytest.raises(ValueError, match="rewrote saved fills"):
        pw.run_once(tmp_path, now=START + 301 * HOUR, provider=exchange, simulated=True)
    assert json.loads((tmp_path / "health.json").read_text())["status"] == "blocked"


def test_start_must_be_in_the_future_and_missing_hour_waits(small, tmp_path):
    exchange = Exchange()
    with pytest.raises(ValueError, match="future"):
        pw.run_once(tmp_path, start=START, now=START, provider=exchange, simulated=True)
    pw.run_once(tmp_path, start=START, now=START - HOUR, provider=exchange, simulated=True)
    exchange.bars = exchange.bars[exchange.bars.ts != START + 4 * HOUR]
    with pytest.raises(ValueError, match="latest completed hour"):
        pw.run_once(tmp_path, now=START + 5 * HOUR, provider=exchange, simulated=True)


def test_verdict_conditions():
    row = {"trades": 40, "net": 100, "final_equity": 10_100, "max_drawdown_usd": 50, "net_to_drawdown": 2,
           "avg_loss": -5, "avg_win": 9, "cost_to_gross": 0.4, "same_money_in_market": 20}

    def judge(**change):
        others = [{"account_id": name, "summary": {"trades": 0}} for name in pw.sc.CURRENT]
        return pw.verdict([{"account_id": pw.VERSION, "summary": row | change}, *others])

    assert judge() == {"result": "pass", "fails": []}
    assert judge(same_money_in_market=200)["fails"] == ["market"]
    assert judge(final_equity=9_900)["fails"] == ["final_equity"]
    assert judge(trades=29)["result"] == "inconclusive"


def test_rehearsal_data_never_passes_the_design_period():
    with pytest.raises(ValueError, match="design period"):
        pw.Snapshot().fetch_ohlcv("BTC/USD", None, START, START + HOUR)
