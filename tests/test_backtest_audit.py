"""Synthetic regressions from the Phase 4C audit."""

from dataclasses import replace

import numpy as np
import pandas as pd
import pytest
from test_backtest_engine import Scripted, entry, flat, free, market, simulate
from test_backtest_validation import TestGridStrategy

from quant_ai.anomaly.base import AnomalyEvent
from quant_ai.backtest import NO_CLAIM
from quant_ai.backtest import anomaly_validation as av
from quant_ai.backtest.costs import AssetCosts, CostModel
from quant_ai.backtest.engine import run_backtest
from quant_ai.backtest.metrics import summarize
from quant_ai.backtest.smallaccount import small_account_study
from quant_ai.backtest.validation import _buy_hold, bootstrap_report, validate_strategy
from quant_ai.config import CapitalConfig
from quant_ai.data.models import AssetClass, Timeframe


def test_c1_random_entries_replay_the_same_bracket():
    rows = [(100, 120, 99, 100, int(i % 3 == 0)) for i in range(720)]
    result = validate_strategy(
        [market(rows)],
        TestGridStrategy(1),
        max_holding_bars=2,
        costs=CostModel(crypto=free),
        capital=CapitalConfig(max_trades_per_day=24),
    )
    assert result["test"]["metrics"]["trade_count"] >= 30
    assert result["benchmarks"]["random_entry"]["p_value"] > 0.10
    assert result["claim"]["verdict"] == NO_CLAIM


def test_h1_mixed_cutoff_keeps_equity_open_and_hides_unfinished_fields():
    e = market([entry, flat], AssetClass.EQUITY, "A")
    e.timeframe = Timeframe.H1
    e.bars["ts"] = pd.to_datetime(["2025-01-02T14:30Z", "2025-01-02T15:30Z"])
    c = market([entry, flat], symbol="B")
    c.bars["ts"] = pd.to_datetime(["2025-01-02T14:00Z", "2025-01-02T15:00Z"])
    cutoff = pd.Timestamp("2025-01-02T16:00Z")
    masked = e.bars.copy()
    masked.loc[1, ["high", "low", "close", "volume", "signal"]] = np.nan
    opts = dict(as_of=cutoff, costs=CostModel(equity=free, crypto=free), risk_pct=1)
    result = run_backtest([e, c], Scripted(), **opts)
    assert [f.symbol for f in result.fills] == ["B", "A"]
    assert result == run_backtest([replace(e, bars=masked), c], Scripted(), **opts)
    full = run_backtest([e, c], Scripted(), costs=opts["costs"], risk_pct=1)
    assert result.fills == full.fills
    assert result.ledger == [row for row in full.ledger if row.at <= cutoff]
    assert result.risk_marks[-1].cash == pytest.approx(80)
    assert result.risk_marks[-1].market_value == pytest.approx(20)
    assert result.audit == [event for event in full.audit if event.at <= cutoff]


def test_h2_open_drawdown_survives_recovery():
    capital = CapitalConfig(min_cash_reserve_pct=0, max_position_pct_of_equity=100, drawdown_halt_pct=5)
    result = simulate([entry, flat, (92, 102, 92, 100, 0)], position_usd=100, capital=capital)
    assert result.halted
    assert summarize(result)["max_drawdown"] >= 0.08 - 1e-12


def test_h2_cost_halt_blocks_next_buy_in_batch():
    cost = CostModel(crypto=AssetCosts(commission_usd=0.25, half_spread_bps=0, slippage_bps=0))
    capital = CapitalConfig(drawdown_halt_pct=0.2)
    result = run_backtest(
        [market([entry, flat], symbol=s) for s in ("A", "B")],
        Scripted(),
        costs=cost,
        capital=capital,
    )
    assert [f.symbol for f in result.fills] == ["A"]
    assert result.rejections["drawdown_halt"] == 1


def test_h3_raw_split_rejected_and_restated_whole_share_feasibility_invariant():
    source = market([entry, flat, (50, 51, 49, 50, 0)], AssetClass.EQUITY)
    source.bars.loc[2, "split_ratio"] = 2
    with pytest.raises(ValueError, match="raw split"):
        run_backtest([replace(source, price_basis="raw-v1")], Scripted())
    prices = ["open", "high", "low", "close"]
    restated = source.bars.astype(dict.fromkeys(prices, float))
    restated.loc[:1, prices] /= 2
    no_split = source.bars.iloc[:2].assign(split_ratio=np.nan)
    options = dict(
        position_usd=50, capital=CapitalConfig(fractional_assumed=False, max_position_pct_of_equity=100)
    )
    cutoff = source.bars.ts.iloc[2]
    results = [
        run_backtest(
            [replace(source, bars=frame, price_basis="split-adjusted-as-fetched-v1")],
            Scripted(),
            as_of=cutoff,
            **options,
        )
        for frame in (no_split, restated)
    ]
    assert all(not result.fills and result.rejections["min_order"] == 1 for result in results)


def test_h3_dividend_receivable_then_payment_after_exit():
    source = market([entry, flat, (80, 81, 79, 80, 0), (80, 81, 79, 80, 0)], AssetClass.EQUITY)
    source.bars.loc[2, "dividend"] = 2
    source.bars["dividend_pay_at"] = pd.to_datetime([None, None, "2025-01-07T16:00Z", None])
    result = run_backtest([source], Scripted(), costs=CostModel(equity=free), position_usd=20)
    assert result.trades[0].net_pnl == pytest.approx(-3.6)
    assert next(r for r in result.ledger if r.at.day == 6).cash == pytest.approx(96)
    assert next(r for r in result.ledger if r.at.day == 6).receivables == pytest.approx(0.4)
    assert result.ledger[-1].cash == pytest.approx(96.4)


def _hour_fixture(monkeypatch, *, effect=False, thin=False):
    n = 4800
    rng = np.random.default_rng(72)
    bars = market([flat] * n).bars
    hour = bars.ts.dt.hour.to_numpy()
    candidates = np.flatnonzero(hour == 15)
    event_entries = rng.choice(candidates, size=75, replace=False)
    if thin:
        event_entries = np.r_[candidates[:72], candidates[-1]]
    returns = rng.normal(0, 0.0002, n) + 0.015 * (hour == 15)
    if effect:
        returns[event_entries] += 0.05
    bars["close"] = 100 * (1 + returns)
    bars["high"] = np.maximum(bars.open, bars.close) + 0.1
    bars["low"] = np.minimum(bars.open, bars.close) - 0.1

    class Detector:
        name = "abnormal_move"

        def detect(self, ctx):
            entries = set(bars.ts.iloc[event_entries])
            return [
                AnomalyEvent(
                    detector=self.name,
                    kind="synthetic",
                    symbol="TEST",
                    timeframe=Timeframe.H1,
                    bar_ts=t - pd.Timedelta(hours=1),
                    known_at=t,
                    value=2,
                    threshold=1,
                    move_direction=1,
                )
                for t in ctx.df.ts
                if t in entries
            ]

    monkeypatch.setattr(av, "default_detectors", lambda *args: ([Detector()], []))
    monkeypatch.setattr(av, "justify", lambda event, *args, **kwargs: event)
    result = av.validate_anomalies(
        [replace(market([flat]), bars=bars)],
        horizons=(1,),
        permutations=1999,
        min_events=20,
    )
    return next(r for r in result["hypotheses"] if r["direction"] == "continuation_up"), result


def test_h4_profitable_hour_is_not_detector_skill(monkeypatch):
    row, _ = _hour_fixture(monkeypatch)
    assert row["p_value"] > 0.10
    assert row["verdict"] != "candidate evidence"


def test_h4_true_effect_survives_matching_and_by(monkeypatch):
    row, report = _hour_fixture(monkeypatch, effect=True)
    assert not report["underpowered"]
    assert row["by_significant"] and row["holdout_p_value"] <= 0.10
    assert row["verdict"] == "candidate evidence"


def test_h5_discovery_cannot_borrow_one_holdout_event(monkeypatch):
    row, _ = _hour_fixture(monkeypatch, effect=True, thin=True)
    assert row["n_out_of_sample"] == 1
    assert row["verdict"] != "candidate evidence"
    assert row["holdout_p_value"] is None


def test_m1_net_stop_loss_sizes_trade_and_target_cost_uses_ratio():
    cost = AssetCosts(half_spread_bps=100, slippage_bps=0, participation_cap=1)
    result = simulate([entry, (100, 101, 89, 100, 0)], risk_pct=1, cost=cost)
    assert result.trades[0].net_pnl == pytest.approx(-1)
    assert result.trades[0].initial_risk == pytest.approx(1)
    cost = AssetCosts(half_spread_bps=230, slippage_bps=0, participation_cap=1)
    assert simulate([entry, flat], cost=cost).rejections["edge_consumed_by_costs"] == 1


def test_m2_benchmark_finishes_at_available_open_or_reports_unavailable():
    source = market([flat] * 4)
    start = source.bars.ts.iloc[1]
    result = _buy_hold(source, start, source.bars.ts.iloc[-1] + pd.Timedelta(minutes=30), CapitalConfig())
    assert [f.side for f in result.fills] == ["buy", "sell"]
    assert result.benchmark_status == "completed"
    assert _buy_hold(source, start, start, CapitalConfig()).benchmark_status == "no aligned round trip"


def test_m3_missing_bar_and_endpoint_sensitivity():
    source = market([entry, flat, flat, flat])
    result = run_backtest([replace(source, bars=source.bars.drop(index=2))], Scripted())
    metrics = summarize(result, min_periods=1, min_trades=1, period_block=1)
    assert metrics["return_clock"]["expected_periods"] == 4
    assert metrics["return_clock"]["coverage"] == 0.75
    assert metrics["annualized_return"] is None
    report = bootstrap_report(np.zeros(10), [100, *([0] * 9)], block_size=3)
    assert report["expected_value_usd_ci"] is None
    assert report["endpoint_sensitive"]


@pytest.mark.parametrize("invalid", [float("nan"), 1.0, -1, True])
def test_m4_holding_bars_reject_invalid_types(invalid):
    source = market([entry, flat])
    with pytest.raises(ValueError, match="positive integer"):
        run_backtest([source], Scripted(), max_holding_bars=invalid)
    with pytest.raises(ValueError, match="positive integer"):
        validate_strategy([source], Scripted(), max_holding_bars=invalid)


def test_l1_zero_fill_configuration_is_infeasible():
    source = market([entry, flat])
    capital = CapitalConfig(account_sizes_usd=(25,), fractional_assumed=False)
    _, row = small_account_study([source], Scripted(), capital=capital, position_usd=5)["rows"]
    assert not row["pareto_efficient"]
    assert row["feasibility"] == "infeasible"
