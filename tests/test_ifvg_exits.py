"""Longer IFVG exits: a stop that rises may only use minutes that have already closed."""

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))
from ifvg_exit_study import exit_of  # noqa: E402


def run(version, lows, highs):
    l, h = np.array(lows), np.array(highs)  # noqa: E741
    return exit_of(version, l + 1, h, l, l + 1, 0, 100, 90, len(l) - 1, 0.0, 0)


def test_trailing_stop_uses_only_closed_minutes():
    # Minute 1 reaches 130 and also touches 99: the stop was 95 then, so it survives. Minute 2 exits at 120.
    assert run("sube 1R", [98, 99, 119, 125], [105, 130, 125, 130]) == (2, 120, "stop")


def test_target_versions_and_close():
    lows, highs = [98, 110, 118, 124], [105, 121, 128, 131]
    assert run("2R", lows, highs) == (1, 120, "objetivo") and run("3R", lows, highs) == (3, 130, "objetivo")
    assert run("cierre", lows, highs) == (3, 125, "cierre")


def test_swing_stop_moves_only_after_three_later_candles_close():
    lows = np.full(60, 110)
    lows[15:20] = 105  # candle 3 is the low; it is known at minute 35
    early, late = lows.copy(), lows.copy()
    early[30], late[40] = 95, 103
    assert run("sube mínimos", early, early + 5)[0] != 30
    assert run("sube mínimos", late, late + 5) == (40, 104, "stop")
