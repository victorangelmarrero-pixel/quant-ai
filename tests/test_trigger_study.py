import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import trigger_study as ts  # noqa: E402


def frame(size=12 * 24 * 12):
    close = 100 * np.exp(np.cumsum(np.random.default_rng(5).normal(0, 0.003, size)))
    opened = np.r_[100, close[:-1]]
    clock = pd.date_range("2022-01-01", periods=size, freq="5min", tz="UTC")
    return pd.DataFrame({"ts": clock, "open": opened, "high": np.maximum(opened, close) * 1.001,
                         "low": np.minimum(opened, close) * 0.999, "close": close, "volume": 50.0})


def base(rule="trend"):
    return {v.name: v.strategy for v in ts.engine.variants()}[ts.RULES[rule][0]]


@pytest.mark.parametrize("rule", ["trend", "momentum", "reversion"])
def test_hourly_clock_gives_the_signals_of_the_hourly_rule(rule):
    bars = frame()
    hours = bars.groupby(bars.ts.dt.floor("h")).agg(
        open=("open", "first"), high=("high", "max"), low=("low", "min"), close=("close", "last"),
        volume=("volume", "sum")).reset_index()
    wanted = base(rule).compute(hours)
    warm = base(rule).warmup_bars
    got = ts.Watcher(base(rule), "clock00").compute(bars)
    assert got.long_entry.sum() == wanted.long_entry.iloc[warm:].sum()
    assert rule == "reversion" or got.long_entry.any()
    last = got.iloc[11::12].reset_index(drop=True)
    for column in ("long_entry", "exit_long"):
        assert (last[column].iloc[warm:] == wanted[column].iloc[warm:]).all()
    np.testing.assert_allclose(last.stop_dist.iloc[warm:], wanted.stop_dist.iloc[warm:])


def test_trigger_is_the_union_of_the_twelve_clocks():
    bars = frame()
    total = sum(ts.Watcher(base(), mode).compute(bars).long_entry.astype(int) for mode in ts.MODES[1:])
    assert total.max() == 1
    assert (ts.Watcher(base(), "trigger").compute(bars).long_entry == total.eq(1)).all()


def test_signals_never_use_later_prices():
    bars = frame()
    cut = 2001
    whole = ts.Watcher(base(), "trigger").compute(bars).iloc[:cut]
    known = ts.Watcher(base(), "trigger").compute(bars.iloc[:cut])
    pd.testing.assert_series_equal(whole.long_entry, known.long_entry)
    np.testing.assert_allclose(whole.stop_dist, known.stop_dist)


def test_an_hour_without_its_last_minutes_gives_no_signal():
    bars = frame()
    kept = ts.Watcher(base(), "clock00").compute(bars)
    row = int(np.flatnonzero(kept.long_entry)[0])
    short = bars.drop(index=row).reset_index(drop=True)
    again = ts.Watcher(base(), "clock00").compute(short)
    assert not again.long_entry[short.ts.between(bars.ts[row - 11], bars.ts[row])].any()
