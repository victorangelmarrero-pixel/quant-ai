import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import exit_timing_study as et  # noqa: E402

from quant_ai.backtest.adaptive_exits import ExitBar, ExitPosition, Levels  # noqa: E402


def frame(size=1500):
    close = 100 * np.exp(np.cumsum(np.random.default_rng(3).normal(0, 0.01, size)))
    clock = pd.date_range("2020-01-01", periods=size, freq="h", tz="UTC")
    volume = np.random.default_rng(4).uniform(500, 3000, size)
    return pd.DataFrame({"ts": clock, "open": close, "high": close * 1.01, "low": close * 0.99,
                         "close": close, "volume": volume})


def test_features_and_entries_ignore_later_prices():
    bars = frame()
    strategy = et.Entries(et.base_strategy(), 200, "volatility", [0.0095, 0.0105])
    columns = ["long_entry", "stop_dist", "tp_dist"]
    pd.testing.assert_frame_equal(strategy.compute(bars)[columns].iloc[:1200],
                                  strategy.compute(bars.iloc[:1200])[columns])


def test_hold_class_decides_when_the_trade_leaves():
    policy = et.HoldByGroup((10, 20, 30))
    bar = ExitBar(close=105, high=106, low=104, atr=1)
    for group, bars in enumerate(policy.bars):
        # The fill is 3% above the signal close and the class must survive.
        first = Levels(95, 100 * (1 + et.sc.NO_TARGET + 2 * group))
        for held, leaves in ((bars - 1, False), (bars, True)):
            new = policy.update(bar, ExitPosition(1, 103, 1, held, first, first, None))
            assert (new != first) == leaves
            if leaves:
                assert new.stop < 105 < new.target < 105.001


def test_only_one_position_at_a_time():
    trades = pd.DataFrame({"days": 7, "signal": [1, 5, 10, 12], "leave": [10, 9, 20, 30]})
    assert et.one_at_a_time(trades).signal.tolist() == [1, 10]


def test_terciles_put_missing_history_in_the_middle():
    assert et.tercile([1, 5, 9, np.nan], [3, 6]).tolist() == [0, 1, 2, 1]


def test_election_needs_more_growth_and_a_better_ratio():
    def row(yearly, ratio, halted=False):
        return {"halted": halted, "growth": {"yearly_pct": yearly, "ratio": ratio}}

    rows = {"T4": row(10, 1), "H3": row(9, 5), "H14": row(20, 0.9), "H30": row(20, 3, True)}
    assert et.elect(rows) is None
    assert et.elect(rows | {"HV": row(11, 1.1), "HL": row(12, 1.2)}) == "HL"


PATTERNS = {"cuts": {"move": [-0.02, 0.02], "volatility": [0.9, 1.1], "volume": [0.95, 1.05]},
            "all": [0, 1, 2, 13], "without": {"2020": [5, 6, 7]}}


@pytest.mark.parametrize("rule", et.MARKET_EXITS)
def test_market_exits_ignore_later_prices_and_block_entries(rule):
    bars = frame()
    whole = et.market_exit(rule, bars, PATTERNS)
    assert whole.iloc[:1200].equals(et.market_exit(rule, bars.iloc[:1200], PATTERNS))
    out = et.MarketExit(et.base_strategy(), rule, PATTERNS).compute(bars)
    assert not (out.long_entry & out.exit_long).any()


def test_each_learning_year_uses_only_the_other_years():
    bars = frame()
    state = et.states(et.situation(bars), PATTERNS["cuts"])
    assert et.market_exit("R6", bars, PATTERNS).equals(state.isin([5, 6, 7]))
    later = bars.assign(ts=bars.ts + pd.Timedelta(days=366))
    assert et.market_exit("R6", later, PATTERNS).equals(state.isin([0, 1, 2, 13]))
