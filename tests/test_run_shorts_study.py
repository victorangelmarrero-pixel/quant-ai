import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import run_shorts_study as guard  # noqa: E402

USE = {"swap_gb": 5.0, "memory_free_pct": 50, "cpu_idle_pct": 40, "disk_free_gb": 4.0, "on_power": True}
SAVED = {"a": {"status": "healthy", "as_of": "2026-12-22T20:00:00+00:00"}}


def at(hour, minute):
    return datetime(2026, 12, 22, hour, minute, tzinfo=UTC)


def test_pauses_before_the_hour_and_until_every_live_test_saved():
    assert guard.hour_blocks(at(20, 54), SAVED) == []
    assert guard.hour_blocks(at(20, 55), SAVED) == ["hour_change"]
    assert guard.hour_blocks(at(21, 1), SAVED) == ["live_test_not_saved:a"]
    waiting = {"b": {"status": "waiting", "as_of": None}}
    assert guard.hour_blocks(at(20, 10), waiting) == ["live_test_not_saved:b"]


@pytest.mark.parametrize(("change", "reason"), [
    ({"swap_gb": 7}, "swap"), ({"memory_free_pct": 20}, "memory"), ({"cpu_idle_pct": 5}, "cpu"),
    ({"disk_free_gb": 2}, "disk"), ({"on_power": False}, "battery"),
])
def test_any_scarce_resource_yields(change, reason):
    assert guard.resource_blocks(USE, True) == guard.resource_blocks(USE, False) == []
    assert guard.resource_blocks(USE | change, True) == [reason]


def test_unreadable_state_yields(monkeypatch):
    monkeypatch.setattr(guard, "LIVE", [Path("/nonexistent/x/health.json")])
    assert guard.blocks(True)[0] == ["unreadable:FileNotFoundError"]
