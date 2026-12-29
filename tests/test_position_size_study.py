import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import position_size_study as ps  # noqa: E402


def row(yearly=10, ratio=1.0, **change):
    part = {"yearly_pct": yearly, "drop_pct": yearly / ratio, "ratio": ratio}
    return {"periods": dict.fromkeys(("all", "to_2019", "from_2020"), part), "halted": False, "trades": 40,
            "cost_to_gross": 0.2, "avg_loss": -1, "avg_win": 3, "net": 10, "same_money_in_market": 5} | change


def test_growth_uses_the_worst_percentage_drop():
    index = pd.to_datetime(["2020-01-01", "2020-07-01", "2021-01-01"], utc=True)
    out = ps.growth(pd.Series([100.0, 80.0, 121.0], index))
    assert out["yearly_pct"] == pytest.approx(21, abs=0.2)
    assert out["drop_pct"] == pytest.approx(20)


def test_more_profit_with_the_same_ratio_is_only_more_risk():
    base = row()
    assert ps.verdict(ps.failures(row(20, 1.0), base)) == "more risk only"
    assert ps.verdict(ps.failures(row(20, 1.5), base)) == "improves"
    assert ps.verdict(ps.failures(row(20, 1.5, halted=True), base)) == "fails"
    assert ps.verdict(ps.failures(row(20, 1.5, net=4), base)) == "fails"


def test_closed_list_has_ten_versions_and_no_leverage():
    assert len(ps.VERSIONS) == 11
    assert all(sizing["cap_pct"] <= 30 for sizing, _, _ in ps.VERSIONS.values())
