"""Offline checks for the BTC trend paper rule and its stop."""

import json

import pandas as pd
import pytest

from quant_ai.phase7 import trend200 as t

START = pd.Timestamp("2025-01-01", tz="UTC")


def make(prices, first=START - 201 * t.DAY):
    """One price per day, flat within the day."""
    ts = pd.date_range(first, periods=24 * len(prices), freq="h")
    close = [float(p) for p in prices for _ in range(24)]
    return pd.DataFrame(
        {
            "ts": ts,
            "open": close,
            "high": close,
            "low": close,
            "close": close,
            "volume": 1.0,
            "dividend": float("nan"),
            "split_ratio": float("nan"),
        }
    )[t.BAR_COLUMNS]


def set_low(bars, at, low):
    bars.loc[bars.ts.eq(at), "low"] = float(low)


WARM = [100] * 201


def test_enters_and_exits_at_the_next_day_open():
    bars = make([*WARM, 110, 111, 90, 80])
    run = t.simulate(bars, START, START + 4 * t.DAY, None)
    (trade,) = run["trades"]
    assert (trade["entered_at"], trade["entry_usd"]) == (START + t.DAY, 111)
    assert (trade["exited_at"], trade["exit_usd"], trade["reason"]) == (START + 3 * t.DAY, 80, "trend")
    assert [d["action"] for d in run["decisions"]] == ["enter", "hold", "exit", "cash"]


def test_stop_fills_at_level_or_worse_open_then_waits_for_a_reset():
    # After the stop the close stays above the average, so no re-entry until it resets on day 4.
    bars = make([*WARM, 200, 200, 190, 190, 50, 200, 200])
    hit = START + t.DAY + 5 * t.HOUR
    set_low(bars, hit, 170)
    run = t.simulate(bars, START, START + 7 * t.DAY, 0.15)
    (trade,) = run["trades"]
    assert (trade["exited_at"], trade["exit_usd"], trade["reason"]) == (hit, 170, "stop")
    assert [d["reason"] for d in run["decisions"][1:4]] == ["waiting_after_stop"] * 3
    assert run["open"]["entered_at"] == START + 6 * t.DAY

    gap = make([*WARM, 200, 200, 150])
    (trade,) = t.simulate(gap, START, START + 3 * t.DAY, 0.15)["trades"]
    assert trade["exit_usd"] == 150


def test_just_above_stop_and_bad_print_do_not_trigger():
    bars = make([*WARM, 200, 200, 200])
    set_low(bars, START + t.DAY + t.HOUR, 170.01)
    set_low(bars, START + t.DAY + 2 * t.HOUR, 0.06)
    run = t.simulate(bars, START, START + 3 * t.DAY, 0.15)
    assert not run["trades"] and run["open"]
    assert [f["flag"] for f in run["flags"]] == ["bad_print_ignored"]


def test_missing_close_blocks_decisions_and_late_bar_skips_execution():
    bars = make([*WARM, 110, 110])
    missing = bars[bars.ts != START - 5 * t.DAY + t.CLOSE_OFFSET].reset_index(drop=True)
    run = t.simulate(missing, START, START + 2 * t.DAY, None)
    assert {d["reason"] for d in run["decisions"]} == {"insufficient_history"}
    due = START + t.DAY
    late = bars[(bars.ts < due) | (bars.ts > due + t.MAX_DELAY)].reset_index(drop=True)
    run = t.simulate(late, START, START + 2 * t.DAY, None)
    assert run["flags"][0]["flag"] == "execution_bar_missing" and not run["trades"]


def test_costs_and_overlap_guard():
    assert t.net(100, 110, 12) == pytest.approx(150 - 1500 * 2.1 * 0.0012)
    trade = {
        "entered_at": START,
        "entry_usd": 100,
        "exited_at": START + 2 * t.DAY,
        "exit_usd": 110,
        "reason": "x",
    }
    opens = make([100, 100], START).set_index("ts").open
    with pytest.raises(ValueError, match="overlapping"):
        t.summarize([trade, trade | {"entered_at": START + t.DAY}], opens, 12)


class Provider:
    def __init__(self, bars):
        self.bars = bars

    def fetch_ohlcv(self, symbol, timeframe, start, end):
        return self.bars[(self.bars.ts >= start) & (self.bars.ts < end)]


def test_daily_run_catches_up_and_never_rewrites(tmp_path):
    bars = make([*WARM, 200, 200, 150, 150, 150])
    set_low(bars, START + t.DAY + t.HOUR, 160)
    provider = Provider(bars)
    root = tmp_path / "trend"
    with pytest.raises(ValueError, match="future --start"):
        t.run_once(root, start=START, now=START, provider=provider)
    assert t.run_once(root, start=START, now=START - t.DAY, provider=provider) is None
    first = t.run_once(root, now=START + t.DAY + 10 * t.HOUR, provider=provider)
    direct = t.run_once(root, now=START + 4 * t.DAY, provider=provider)
    assert first["portfolios"][1]["trades"] == direct["portfolios"][1]["trades"]
    assert direct["portfolios"][1]["trades"][0]["reason"] == "stop"
    assert json.loads((root / "health.json").read_bytes())["status"] == "healthy"

    fresh = tmp_path / "late"
    t.run_once(fresh, start=START, now=START - t.DAY, provider=provider)
    assert t.run_once(fresh, now=START + 4 * t.DAY, provider=provider) == direct

    saved = json.loads((root / "state.json").read_bytes())
    saved["portfolios"][0]["decisions"][0]["close"] = 1
    (root / "state.json").write_text(json.dumps(saved))
    with pytest.raises(ValueError, match="rewrote saved decisions"):
        t.run_once(root, now=START + 4 * t.DAY + t.HOUR, provider=provider)
    assert json.loads((root / "health.json").read_bytes())["status"] == "blocked"


def test_failed_run_is_retried_and_same_day_runs_do_not_duplicate(tmp_path):
    provider = Provider(make([*WARM, 200, 200, 200]))
    root = tmp_path / "trend"
    midnight = START + t.DAY
    assert t.due(root, START)
    t.run_once(root, start=START, now=START - t.DAY, provider=provider)
    assert t.due(root, midnight)

    class Offline:
        def fetch_ohlcv(self, *args):
            raise OSError

    with pytest.raises(OSError):
        t.run_once(root, now=midnight + t.HOUR / 4, provider=Offline())
    retry = midnight + t.HOUR * 5 / 4
    assert t.due(root, retry)
    t.run_once(root, now=retry, provider=provider)
    assert not t.due(root, midnight + 11 * t.HOUR)
    noon = midnight + 12.25 * t.HOUR
    assert t.due(root, noon)
    for now in (noon, noon, noon + t.HOUR):
        state = t.run_once(root, now=now, provider=provider)
        for book in state["portfolios"]:
            assert [d["action"] for d in book["decisions"]] == ["enter"]
            assert book["open"]["entered_at"] == midnight.isoformat() and not book["trades"]
    assert not pd.read_parquet(root / "bars.parquet").ts.duplicated().any()


def test_missing_daily_close_is_reported():
    bars = make([*WARM, 200, 200])
    end = START + 2 * t.DAY
    assert t.missing_closes(bars, end) == []
    gap = bars[bars.ts != START + t.CLOSE_OFFSET]
    assert t.missing_closes(gap, end) == [str(START.date())]
