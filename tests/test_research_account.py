"""Offline $100 account study regression tests."""

from dataclasses import replace

import pandas as pd
import pytest
from test_backtest_engine import Scripted, entry, flat, market

from quant_ai.backtest import HYPOTHETICAL
from quant_ai.data.models import AssetClass, Timeframe
from quant_ai.research.account import (
    Configuration,
    _benchmark_reports,
    _grid_holdout,
    _profile_paths,
    account_replay,
    configurations,
    period_distribution,
    select_configuration,
)
from quant_ai.research.evaluate import Cell, PreparedSeries, PreparedStrategy


def test_grid_leverage_and_minimums():
    equity = market([entry, flat], asset=AssetClass.ETF, symbol="SPY")
    actual_etf = replace(equity, symbol="TQQQ")
    crypto = market([entry, flat])
    assert {row.multiplier for row in configurations(equity)} == {1, 2, 3}
    assert {row.multiplier for row in configurations(actual_etf)} == {1}
    assert not any(row.instrument == "margin" for row in configurations(equity))
    margin = [row for row in configurations(equity, hypothetical_margin=True) if row.instrument == "margin"]
    assert {row.multiplier for row in margin} == {2}
    assert Configuration(20, 100, "margin", 2).exposure == Configuration(40, 100, "spot", 1).exposure
    assert Configuration(1, 100, "margin", 2).minimum_failure is not None
    assert {row.multiplier for row in configurations(crypto)} == set(range(1, 11))
    perp = [row for row in configurations(crypto) if row.instrument == "perp"]
    assert Configuration(100, 100, "perp", 10) in perp
    assert Configuration(1, 100, "perp", 10).minimum_failure is not None
    assert Configuration(100, 1, "spot", 1).minimum_failure is None


def test_distribution_iso_week_and_drawdown():
    path = pd.Series(
        [100.0, 110.0, 88.0, 110.0, 99.0],
        index=pd.to_datetime(["2024-12-27", "2024-12-30", "2024-12-31", "2025-01-02", "2025-01-03"]),
    )
    result = period_distribution(path.iloc[1:], initial=path.iloc[0], samples=10)
    assert result["daily"]["mean"] == pytest.approx((0.1 - 0.2 + 0.25 - 0.1) / 4)
    assert result["daily"]["median"] == pytest.approx(0)
    assert result["daily"]["probability_losing"] == 0.5
    assert result["weekly"]["count"] == 1
    assert result["weekly"]["worst"] == pytest.approx(-0.01)
    assert result["monthly"]["count"] == 2
    assert result["monthly"]["worst"] == pytest.approx(-0.12)
    assert result["max_drawdown"] == pytest.approx(0.2)
    assert result["longest_drawdown_sessions"] == 1


def test_block_bootstrap_cash_and_absorbing_loss():
    dates = pd.bdate_range("2025-01-02", periods=20)
    cash = period_distribution(pd.Series(100.0, index=dates), samples=19)
    lost = period_distribution(pd.Series(0.0, index=dates), samples=19)
    for horizon in ("1", "3"):
        for threshold in ("20", "50", "80"):
            assert cash["loss_first_passage"][horizon][threshold]["probability"] == 0.0
            assert lost["loss_first_passage"][horizon][threshold]["probability"] == 1.0
    assert lost["max_drawdown"] == 1.0
    assert lost["longest_drawdown_sessions"] == 20


def test_walk_forward_benchmark_excludes_purge_returns_from_daily_sample():
    from quant_ai.data.calendar import expected_bar_starts

    prices = [100] * 5 + [200] * 9
    source = market([(p, p, p, p, 0) for p in prices], AssetClass.ETF, "SPY")
    dates = expected_bar_starts(
        source.asset_class,
        source.timeframe,
        pd.Timestamp("2025-01-02", tz="UTC"),
        pd.Timestamp("2025-05-01", tz="UTC"),
    )[: len(source.bars)]
    prepared = PreparedSeries(replace(source, bars=source.bars.assign(ts=dates)))
    plans = [{"window": (prepared.ends.iloc[a], prepared.ends.iloc[b])} for a, b in ((0, 4), (8, 13))]
    result = _benchmark_reports(plans, {"SPY": prepared}, True)["walk_forward_oos"]["SPY_buy_and_hold"]
    assert result["daily"]["count"] == 11
    assert result["daily"]["best"] == pytest.approx(0)
    assert 99.9 < result["ending_equity_usd"] < 100


class ResearchScript(Scripted):
    def compute(self, bars):
        return super().compute(bars).assign(exit_short=False)

    def params_dict(self):
        return {}


def _synthetic_cell():
    source = market([entry, (100, 121, 99, 105, 0), flat] * 65)
    return Cell(
        "synthetic", "ordinary", Timeframe.H1, {source.symbol: PreparedSeries(source)}, (1,), True, True
    )


def test_final_mutation_cannot_change_frozen_sizing():
    cell = _synthetic_cell()
    source = next(iter(cell.series.values())).market
    bars = source.bars.copy()
    bars.loc[160:, ["high", "low"]] = (110, 85)
    modified = replace(cell, series={source.symbol: PreparedSeries(replace(source, bars=bars))})
    grid = [Configuration(5, 100, "spot", 1), Configuration(15, 100, "spot", 1)]
    assert select_configuration(cell, ResearchScript(), 1, grid) == select_configuration(
        modified, ResearchScript(), 1, grid
    )


def test_margin_equal_notional_comparison_is_feasible_or_explicitly_unavailable(monkeypatch):
    from quant_ai.data.calendar import expected_bar_starts
    from quant_ai.research import account

    bars = [entry, (100, 121, 99, 105, 0), flat] * 45
    source = market(bars, AssetClass.ETF, "SPY")
    dates = expected_bar_starts(
        source.asset_class,
        source.timeframe,
        pd.Timestamp("2025-01-02", tz="UTC"),
        pd.Timestamp("2025-12-01", tz="UTC"),
    )[: len(source.bars)]
    source = replace(source, bars=source.bars.assign(ts=dates))
    cell = Cell("swing", "ordinary", Timeframe.D1, {"SPY": PreparedSeries(source)}, (2,), False, True)
    prepared = PreparedStrategy(ResearchScript(), cell.series)
    monkeypatch.setattr(account, "_resimulate_grid_holdout", lambda *args: {"ruin_usd": {"20": None}})
    grid = {"selected": None, "trials": [{"configuration": {"instrument": "margin", "multiplier": 2}}]}
    concentrated, smaller = _grid_holdout(cell, prepared, 2, grid, 50)
    assert concentrated["matched_one_x"]
    assert concentrated["equal_initial_notional"]["target_notional_usd"] == 200
    assert concentrated["equal_initial_notional"]["unleveraged"] is None
    assert concentrated["equal_initial_notional"]["beats_equal_notional_one_x"] is None
    assert smaller["equal_initial_notional"]["target_notional_usd"] == 40
    assert smaller["equal_initial_notional"]["unleveraged"]["median_filled_notional_usd"] == 40


def test_unvalidated_profile_stays_in_cash():
    cell = _synthetic_cell()
    strategy = PreparedStrategy(ResearchScript(), cell.series)
    result, _, _ = account_replay(cell, strategy, 1, cell.times[35], cell.times[-1], "aggressive", {}, {})
    assert not result.fills
    assert "unvalidated_edge" in result.rejections
    assert all(row.equity == row.cash == 100 for row in result.risk_marks)


def test_hypothetical_profile_trades_with_risk_gates_and_can_lose():
    from quant_ai.data.calendar import expected_bar_starts

    class LowVolatilityScript(ResearchScript):
        def compute(self, bars):
            return super().compute(bars).assign(atr=0.1)

    path = [(100, 100.02, 99.98, 100, 0)] * 40
    signal = (100, 100.02, 99.98, 100, 1)
    exit_bar = (99.5, 99.52, 99.48, 99.5, 0)
    source = market(path + [signal, path[0], path[0], exit_bar] + path[:6], AssetClass.ETF, "SPY")
    dates = expected_bar_starts(
        source.asset_class,
        source.timeframe,
        pd.Timestamp("2025-01-02", tz="UTC"),
        pd.Timestamp("2025-05-01", tz="UTC"),
    )[: len(source.bars)]
    source = replace(source, bars=source.bars.assign(ts=dates))
    cell = Cell("swing", "ordinary", Timeframe.D1, {"SPY": PreparedSeries(source)}, (2,), False, True)
    prepared = PreparedStrategy(LowVolatilityScript(), cell.series)
    plans = [
        {
            "window": (cell.times[39], cell.times[-1]),
            "fit_end": cell.times[35],
            "prepared": prepared,
            "evidence": {},
        }
    ]
    final = _profile_paths(cell, plans, "aggressive", True)["final_test"]
    assert final["risk_gated"]["cash_only"]
    for label in ("forced_participation_floor", "forced_participation_ceiling"):
        assert final[label]["label"] == HYPOTHETICAL
        assert final[label]["trades"] == 1, final[label]["allocation_by_window"][0]["reasons"]
        assert final[label]["ending_equity_usd"] < 100


def test_cli_reads_snapshot_without_network_or_writes(tmp_path, monkeypatch):
    import hashlib
    import json
    import socket
    from pathlib import Path

    from conftest import make_bars, utc
    from test_research import write_bars

    from quant_ai.data.calendar import expected_bar_starts
    from quant_ai.research.__main__ import main
    from quant_ai.research.snapshot import MANIFEST, create_snapshot

    stamps = expected_bar_starts(AssetClass.ETF, Timeframe.D1, utc(2022, 1, 1), utc(2024, 1, 1))
    bars = make_bars(stamps)
    source = tmp_path / "source"
    write_bars(source, [], bars=bars)
    snapshot = tmp_path / "snapshot"
    create_snapshot(source, "yahoo", snapshot)

    def deny_network(*args, **kwargs):
        pytest.fail("account study tried to use the network")

    monkeypatch.setattr(socket, "socket", deny_network)
    monkeypatch.chdir(tmp_path)
    before = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in snapshot.rglob("*") if p.is_file()}
    out = Path("data/reports/account")
    monkeypatch.setattr(
        "sys.argv", ["research", "account", "--snapshot", str(snapshot), "--out", str(out), "--quick"]
    )
    main()
    report = json.loads((out / "results.json").read_text())
    assert report["claim"] == "NO SUPPORTED PROFITABILITY CLAIM"
    assert report["grid_trial_count"] > 0
    assert report["snapshot_manifest_hash"] == hashlib.sha256(before[snapshot / MANIFEST][0]).hexdigest()
    assert all(profile["final_test"]["risk_gated"]["cash_only"] for profile in report["profiles"].values())
    assert (out / "report.md").read_text().startswith("# $100 account study")
    assert {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in snapshot.rglob("*") if p.is_file()} == before

    for protected in (snapshot, out, Path("data/reports/yahoo-evaluation/attempt")):
        monkeypatch.setattr(
            "sys.argv",
            ["research", "account", "--snapshot", str(snapshot), "--out", str(protected), "--quick"],
        )
        with pytest.raises(SystemExit, match="1"):
            main()
