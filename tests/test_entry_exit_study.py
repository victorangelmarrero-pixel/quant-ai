import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import entry_exit_study as ee  # noqa: E402


class Base:
    name = "base"

    def compute(self, frame):
        return frame.assign(atr=1.0, long_entry=True)


def entries(rule, close):
    return ee.EntryFilter(Base(), rule).compute(pd.DataFrame({"close": np.array(close, float)})).long_entry


def test_jump_blocks_only_while_the_six_hour_rise_is_large():
    close = [100] * 10 + [105] * 10
    assert entries("J", close).tolist() == [True] * 10 + [False] * 6 + [True] * 4


def test_pullback_waits_for_a_drop_after_a_jump_and_expires():
    close = [100] * 10 + [105, 105, 104, 103.5, 103.4] + [105] * 40
    allowed = entries("P", close)
    assert allowed[:10].all() and not allowed[10:13].any()
    assert allowed[13] and allowed[14] and not allowed[15]
    assert allowed.iloc[-1]


def test_filter_does_not_use_later_prices():
    close = list(100 + np.cumsum(np.random.default_rng(1).normal(0, 1, 200)))
    for rule in ("J", "P"):
        assert entries(rule, close)[:120].equals(entries(rule, close[:120]))


def test_every_condition_can_fail():
    base = {"net": 10, "net_to_drawdown": 1, "halves": [5, 5]}
    good = {"net": 20, "net_to_drawdown": 2, "halves": [10, 10], "trades": 30, "cost_to_gross": 0.5,
            "avg_loss": -1, "avg_win": 2}
    assert ee.failures(good, base) == []
    assert ee.failures(good | {"halves": [16, 4]}, base) == ["both_halves"]
    assert ee.failures(good | {"net": 9}, base) == ["net"]


def test_closed_list_has_eight_versions():
    assert len({ee.label(*v) for v in ee.VERSIONS}) == 8
