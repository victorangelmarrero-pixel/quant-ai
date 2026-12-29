import json
import sys
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import paper_spy_idle as ps  # noqa: E402

BEGIN = pd.Timestamp("2025-01-01", tz="UTC")
PRICES = ["open", "high", "low", "close"]


def spy_bars(first="2024-01-02", last="2025-06-30", price=100.0):
    days = [d for d in pd.date_range(first, last).date if ps.session_bounds(d)]
    return pd.DataFrame({"date": days} | dict.fromkeys(PRICES, price) | {"dividend": 0.0})


def setup(spy, up_from=None, up_to=None, trades=()):
    """Coins above the average only between two dates; one coin with a flat price for the marks."""
    above = np.array([int(up_from is not None and up_from <= d <= up_to) for d in spy.date])
    rows = [("BTC/USD", pd.Timestamp(a, tz="UTC"), pd.Timestamp(b, tz="UTC"), 10.0, 150.0, 1.0, net)
            for a, b, net in trades]
    return ps.trades_frame(rows), above, {"BTC/USD": np.full(len(spy), 10.0)}


def play(name, spy, *args):
    return ps.play(name, spy, *args, BEGIN)


def test_money_moves_with_the_delay_and_a_stop_is_always_set():
    spy = spy_bars()
    out = play("S1", spy, *setup(spy))
    moved = next(d for d in out["days"] if d["action"] == "move_to_spy")
    assert moved["date"] == "2025-01-03"  # The first Friday.
    assert out["buys"][0]["date"] == ps.later_session(date(2025, 1, 3), 5).isoformat()
    assert all(b["stop"] == pytest.approx(0.85 * b["price"]) for b in out["buys"])
    assert out["position"]["shares"] * 100 == pytest.approx(9_000)
    assert play("S2", spy, *setup(spy))["buys"][0]["date"] == "2025-01-06"  # No transfer: next open.


def test_a_coin_above_its_average_sells_spy_and_trades_made_on_the_way_are_lost():
    spy = spy_bars()
    signal = date(2025, 3, 4)
    back = ps.later_session(signal, 6)
    trades = [("2025-01-02 10:00", "2025-01-02 12:00", 5.0),    # Before the move: kept.
              ("2025-03-05 10:00", "2025-03-06 10:00", 100.0),  # On the way: lost.
              (f"{back} 08:00", f"{back} 09:00", 100.0),        # Hours before the money arrives: lost.
              (f"{back} 19:00", f"{back} 19:30", 7.0)]          # After it arrives: kept.
    args = setup(spy, signal, date(2025, 6, 30), trades)
    out = play("S1", spy, *args)
    assert [t["sell_date"] for t in out["trades"]] == [ps.later_session(signal, 1).isoformat()]
    assert out["kept_trades"] == 2 and len(out["missed"]) == 2
    # Prices are flat, so SPY loses only its two costs.
    assert out["summary"]["spy_net"] == pytest.approx(-9_000 * 2 * ps.SIDE_COST, abs=0.01)
    assert out["summary"]["net"] == pytest.approx(12 - 9, abs=0.01)
    apart = play("S2", spy, *args)
    assert apart["kept_trades"] == 4 and not apart["missed"]


def test_stop_fills_at_the_open_after_a_gap_and_waits_for_the_average():
    spy = spy_bars()
    fall = spy.index[spy.date == date(2025, 2, 12)][0]
    spy.loc[fall:, PRICES] = 80.0
    out = play("S1", spy, *setup(spy))
    assert [(t["reason"], t["sell_price"]) for t in out["trades"]] == [("stop", 80.0)]
    assert out["position"] is None  # Still below its 200-session average.
    spy.loc[fall + 60:, PRICES] = 120.0
    assert len(play("S1", spy, *setup(spy))["buys"]) == 2


def test_stop_inside_the_day_fills_at_the_stop_and_holders_get_the_dividend():
    spy = spy_bars()
    day = spy.index[spy.date == date(2025, 2, 12)][0]
    spy.loc[day - 1, "dividend"] = 1.0
    spy.loc[day, "low"] = 84.0
    trade = play("S1", spy, *setup(spy))["trades"][0]
    assert trade["sell_price"] == pytest.approx(85.0)
    assert trade["gross"] == pytest.approx(90 * (-15 + 1))


def test_never_two_positions_and_never_more_money_than_allowed():
    rng = np.random.default_rng(3)
    spy = spy_bars("2020-01-02", "2025-06-30")
    path = 100 * np.exp(np.cumsum(rng.normal(0, 0.02, len(spy))))
    spy["open"], spy["close"] = np.r_[100, path[:-1]], path
    spy["high"], spy["low"] = spy[["open", "close"]].max(axis=1), spy[["open", "close"]].min(axis=1) * 0.99
    trades, _, marks = setup(spy)
    above = (rng.random(len(spy)) < 0.05).astype(int)
    out = ps.play("S1", spy, trades, above, marks, pd.Timestamp("2021-01-01", tz="UTC"))
    ends, starts = [t["sell_date"] for t in out["trades"]], [b["date"] for b in out["buys"]]
    assert len(ends) > 5
    assert all(end <= start for end, start in zip(ends, starts[1:], strict=False))
    assert all(b["price"] * b["shares"] <= 9_000 + 1e-6 for b in out["buys"])


def test_coins_are_read_only_with_finished_hours():
    clock = pd.date_range("2024-01-01", periods=ps.COIN_SMA_BARS + 10, freq="h", tz="UTC")
    close = pd.Series(100.0, index=clock)
    close.iloc[-1] = 200.0
    ends = clock[-1] + ps.HOUR
    above, marks = ps.coins_at({"BTC/USD": close}, pd.DatetimeIndex([ends - pd.Timedelta(minutes=1), ends]))
    assert list(above) == [0, 1] and list(marks["BTC/USD"]) == [100.0, 200.0]


def fake_t4(root, as_of, start="2025-01-01T20:00:00+00:00", days=60):
    (root / "bars").mkdir(parents=True, exist_ok=True)
    clock = pd.date_range(pd.Timestamp(start) - pd.Timedelta(days=215), as_of, freq="h", name="ts")[:-1]
    close = np.linspace(100, 50, 24 * 290)[: len(clock)]
    pd.DataFrame({"ts": clock, "close": close}).to_parquet(root / "bars/BTC-USD.parquet")
    (root / "schedule.json").write_text(json.dumps(
        {"start": start, "duration_days": days, "symbols": ["BTC/USD"]}))
    (root / "state.json").write_text(json.dumps({"as_of": as_of.isoformat(), "portfolios": [
        {"account_id": "T4", "trades": [], "positions": [], "fills": []}]}))


def download(first, last):
    bars = spy_bars()
    return bars[(bars.date >= first) & (bars.date <= last)].reset_index(drop=True)


def test_daily_runs_match_one_run_and_t4_files_are_not_touched(tmp_path):
    t4, begin = tmp_path / "t4", pd.Timestamp("2025-01-02 12:00", tz="UTC")
    fake_t4(t4, begin - ps.HOUR)
    for name in ("steps", "once"):
        ps.run_once(tmp_path / name, t4_root=t4, start=begin, now=begin - ps.HOUR, download=download)
    now, end = pd.Timestamp("2025-01-03 23:35", tz="UTC"), pd.Timestamp("2025-03-05 12:00", tz="UTC")
    while now < end:
        fake_t4(t4, now.floor("h"))
        ps.run_once(tmp_path / "steps", t4_root=t4, now=now, download=download)
        now += pd.Timedelta(days=3)
    fake_t4(t4, end)
    before = {p: p.read_bytes() for p in t4.rglob("*") if p.is_file()}
    steps, once = (ps.run_once(tmp_path / n, t4_root=t4, now=end, download=download)
                   for n in ("steps", "once"))
    assert steps["portfolios"] == once["portfolios"]
    assert steps["verdict"] == once["verdict"] and steps["verdict"] is not None
    assert steps["portfolios"][1]["summary"]["sessions_in_spy"] > 20
    assert before == {p: p.read_bytes() for p in t4.rglob("*") if p.is_file()}
    assert not ps.due(tmp_path / "steps", end)
    saved = json.loads((tmp_path / "steps/state.json").read_text())
    ps.check_history(saved, once)
    saved["portfolios"][1]["days"][3]["equity"] += 1
    with pytest.raises(ValueError, match="rewrote"):
        ps.check_history(saved, once)


def test_waits_for_t4_and_blocks_changed_settings(tmp_path, monkeypatch):
    begin, t4 = pd.Timestamp("2025-01-02 12:00", tz="UTC"), tmp_path / "t4"
    root, run = tmp_path / "a", {"t4_root": t4, "download": download}
    assert ps.run_once(root, start=begin, now=begin - ps.HOUR, **run) is None  # T4 has not started.
    assert not (root / "schedule.json").exists()
    fake_t4(t4, begin)
    with pytest.raises(ValueError, match="future"):
        ps.run_once(root, start=begin, now=begin + ps.HOUR, **run)
    ps.run_once(root, start=begin, now=begin - ps.HOUR, **run)
    late = begin + timedelta(days=5)
    assert ps.run_once(root, now=late, **run) is None  # T4 has not saved those hours.
    assert json.loads((root / "health.json").read_text())["status"] == "waiting"
    fake_t4(t4, late)
    assert ps.run_once(root, now=late, **run)
    monkeypatch.setattr(ps, "STOP", 0.2)
    with pytest.raises(ValueError, match="settings"):
        ps.run_once(root, now=late + timedelta(days=1), **run)


@pytest.mark.parametrize("change", [{"close": 200.0}, {"low": 101.0}])
def test_bad_prices_are_refused(change):
    spy = spy_bars()
    for column, value in change.items():
        spy.loc[50, column] = value
    with pytest.raises(ValueError):
        ps.check_spy(spy)
    with pytest.raises(ValueError, match="calendar"):
        ps.check_spy(spy_bars().drop(index=50).reset_index(drop=True))
