import json

import pandas as pd
import paper_calm_breakout as pc
import pytest
from test_paper_trend_week import HOUR, START, Exchange


@pytest.fixture
def small(monkeypatch):
    monkeypatch.setattr(pc, "SYMBOLS", ("BTC/USD", "ETH/USD"))
    monkeypatch.setattr(pc, "DURATION", pd.Timedelta(days=30))


def test_hourly_runs_match_one_run_and_every_trade_has_a_stop(small, tmp_path):
    exchange = Exchange()
    for root in ("steps", "once"):
        pc.run_once(tmp_path / root, start=START, now=START - HOUR, provider=exchange, simulated=True)
    for hours in (24, 25, 200, 201, 500):
        pc.run_once(tmp_path / "steps", now=START + hours * HOUR, provider=exchange, simulated=True)
    end = START + pd.Timedelta(days=31)
    steps, once = (pc.run_once(tmp_path / r, now=end, provider=exchange, simulated=True)
                   for r in ("steps", "once"))
    assert steps["portfolios"] == once["portfolios"] and steps["verdict"] == once["verdict"]
    taken = [s for s in steps["portfolios"][0]["signals"] if s["status"] == "taken"]
    assert taken and all(s["stop"] > 0 for s in taken)
    assert json.loads((tmp_path / "steps/health.json").read_text())["status"] == "complete"


def test_changed_history_blocks_the_run(small, tmp_path):
    exchange = Exchange()
    pc.run_once(tmp_path, start=START, now=START - HOUR, provider=exchange, simulated=True)
    pc.run_once(tmp_path, now=START + 500 * HOUR, provider=exchange, simulated=True)
    path = tmp_path / "state.json"
    state = json.loads(path.read_text())
    state["portfolios"][0]["fills"][0]["raw_price"] += 1
    path.write_text(json.dumps(state))
    with pytest.raises(ValueError, match="rewrote saved fills"):
        pc.run_once(tmp_path, now=START + 501 * HOUR, provider=exchange, simulated=True)


def test_signal_uses_only_past_bars():
    frame = Exchange().bars
    full, cut = pc.CalmBreakout().compute(frame), pc.CalmBreakout().compute(frame.iloc[:5000])
    pd.testing.assert_frame_equal(full.iloc[:5000], cut)


def test_verdict_conditions():
    row = {"trades": 40, "net": 100, "final_equity": 10_100, "avg_loss": -5, "avg_win": 9,
           "cost_to_gross": 0.4, "same_money_in_market": 20}
    assert pc.verdict(row) == {"result": "pass", "fails": []}
    assert pc.verdict(row | {"same_money_in_market": 200})["fails"] == ["market"]
    assert pc.verdict(row | {"cost_to_gross": 0.6})["fails"] == ["cost"]
    assert pc.verdict(row | {"trades": 29})["result"] == "inconclusive"
