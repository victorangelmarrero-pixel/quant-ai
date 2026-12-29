"""Coin chart API: reads a run's checkpoint and feed, changes nothing."""

import json

import pandas as pd
import pytest

pytest.importorskip("fastapi")
from fastapi import HTTPException  # noqa: E402

from quant_ai.api import coin_charts  # noqa: E402


@pytest.fixture
def run(tmp_path, monkeypatch):
    root, feed = tmp_path / "run", tmp_path / "feed"
    root.mkdir()
    feed.mkdir()
    monkeypatch.setenv("QUANT_AI_PHASE7_ROOT", str(root))
    ts = pd.date_range("2026-12-22T15:00Z", periods=3, freq="h")
    pd.DataFrame({"ts": ts, "open": 1.0, "high": 3.0, "low": 0.5, "close": 2.0, "volume": 9.0}).to_parquet(
        feed / "BTC-USD.parquet"
    )
    fill = {"symbol": "BTC/USD", "qty": 1.0, "cost_usd": 0.1}
    book = {
        "account_id": "momentum-1-fixed-100",
        "strategy": "momentum-1-fixed",
        "initial_usd": 100,
        "fills": [
            fill | {"ts": ts[0].isoformat(), "fill_price": 1.0, "kind": "open", "reason": "signal"},
            fill | {"ts": ts[2].isoformat(), "fill_price": 2.0, "kind": "close", "reason": "target"},
        ],
        "closed_trades": [{"symbol": "BTC/USD", "closed_at": ts[2].isoformat(), "net_pnl_usd": 0.8}],
    }
    empty = {"account_id": "validated-100", "strategy": "validated", "initial_usd": 100}
    state = {
        "start": ts[0].isoformat(),
        "as_of": ts[2].isoformat(),
        "simulated_clock": False,
        "portfolios": [book, empty | {"fills": [], "closed_trades": []}],
    }
    (root / "state.json").write_text(json.dumps(state))
    (root / "schedule.json").write_text(json.dumps({"feed": str(feed)}))
    return tmp_path


def test_fills_name_their_version_and_reading_changes_no_file(run):
    before = {path: path.stat().st_mtime_ns for path in run.rglob("*")}
    result = coin_charts.overview()
    assert result["symbols"] == ["BTC/USD"]
    assert result["versions"] == ["momentum-1-fixed", "validated"]
    assert [(row["side"], row["version"], row["capital"], row["net_pnl_usd"]) for row in result["fills"]] == [
        ("buy", "momentum-1-fixed", 100, None),
        ("sell", "momentum-1-fixed", 100, 0.8),
    ]
    bars = coin_charts.bars("BTC/USD")["bars"]
    assert len(bars) == 3
    assert bars[0]["time"] == int(pd.Timestamp("2026-12-22T15:00Z").timestamp() * 1000)
    assert {path: path.stat().st_mtime_ns for path in run.rglob("*")} == before


@pytest.mark.parametrize("symbol", ["ETH/USD", "../state", "BTC-USD"])
def test_unknown_or_unsafe_symbol_is_not_found(run, symbol):
    with pytest.raises(HTTPException) as error:
        coin_charts.bars(symbol)
    assert error.value.status_code == 404


def test_no_run_is_reported_as_unavailable(tmp_path, monkeypatch):
    monkeypatch.setenv("QUANT_AI_PHASE7_ROOT", str(tmp_path))
    assert coin_charts.overview() == {"available": False}
