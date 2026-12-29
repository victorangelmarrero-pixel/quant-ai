import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))
import research_bot_costs as study  # noqa: E402


def trades(second_entry):
    t = pd.Timestamp("2024-01-01", tz="UTC")
    row = dict(
        scenario="s",
        variant="v",
        year=2024,
        symbol="BTC/USD",
        holding_bars=2,
        shares=1.0,
        entry_price=100.0,
        exit_price=103.0,
        gross_pnl=3.0,
        costs=2.0,
        net_pnl=1.0,
    )
    hours = [(0, 2), (second_entry, second_entry + 2)]
    return pd.DataFrame(
        [row | {"entry_at": t + a * study.HOUR, "exit_at": t + b * study.HOUR} for a, b in hours]
    )


def test_verify_rejects_overlap_and_allows_reentry_at_exit():
    assert study.verify(trades(2)) == 1
    with pytest.raises(ValueError, match="overlapping"):
        study.verify(trades(1))


def test_clean_drops_only_impossible_opens():
    ts = pd.date_range("2024-01-01", periods=4, freq="h", tz="UTC")
    bars = pd.DataFrame({"ts": ts, "open": [100, 0.06, 101, 160], "close": [100, 101, 101, 161]})
    kept, bad = study.clean(bars)
    assert bad == [ts[1]] and len(kept) == 3


def test_stats():
    out = study.stats(pd.Series([3.0, 1.0, -2.0, 0.0]))
    assert (out["win_pct"], out["avg_win"], out["avg_loss"], out["profit_factor"]) == (50, 2, -2, 2)
