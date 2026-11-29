"""SYNTHETIC sizing, correlation, allocation and conditional stress checks."""

from dataclasses import replace

import numpy as np
import pandas as pd
import pytest
from test_backtest_engine import flat, market
from test_phase5_risk import GOOD

from quant_ai.backtest.costs import AssetCosts, CostModel, net_stop_loss
from quant_ai.config import LeverageConfig, PortfolioConfig
from quant_ai.data.models import Timeframe
from quant_ai.portfolio import Candidate, allocate, rank_opportunities
from quant_ai.portfolio.stress import stress_plan
from quant_ai.risk import EvidenceStatus, Style
from quant_ai.risk.correlation import Correlations, completed_returns, correlate
from quant_ai.risk.sizing import SizeChoice, shrink_edge, size_opportunity


def test_shrinkage_and_zero_validated_edge():
    thin = shrink_edge(5, 0.02, 0.001, EvidenceStatus.VALIDATED)
    n30 = shrink_edge(30, 0.02, 0.001, EvidenceStatus.VALIDATED)
    n90 = shrink_edge(90, 0.02, 0.001, EvidenceStatus.VALIDATED)
    assert thin.mean == 0 and n30.mean == pytest.approx(0.01) and n90.mean == pytest.approx(0.015)
    assert n90.stderr == pytest.approx(np.sqrt(0.001 / 90))
    disabled = shrink_edge(90, 0.02, 0.001, EvidenceStatus.UNVALIDATED)
    order = GOOD.model_copy(update={"assumed_edge_bps": 0, "evidence_trades": 90})
    choice = size_opportunity(
        order,
        disabled,
        equity=100,
        atr=4,
        volatility=0.008,
        cost=AssetCosts(),
        config=PortfolioConfig(),
    )
    assert choice.collateral_usd == 0 and choice.expected_net == 0


@pytest.mark.parametrize(
    ("updates", "atr", "profile", "status"),
    [
        ({"collateral_usd": 100}, 5, "conservative", "per_trade_risk"),
        ({"dollar_volume": 1000}, 1, "aggressive", "participation_cap"),
        ({"assumed_edge_bps": 1}, 1, "aggressive", "edge_consumed_by_costs"),
    ],
)
def test_net_stop_sizing_and_cost_rejections(updates, atr, profile, status):
    evidence = shrink_edge(0, 0, 0, EvidenceStatus.UNVALIDATED)
    cost = AssetCosts(half_spread_bps=5, slippage_bps=5)
    order = GOOD.model_copy(update=updates)
    choice = size_opportunity(
        order,
        evidence,
        equity=100,
        atr=atr,
        volatility=0.002,
        cost=cost,
        config=PortfolioConfig(profile=profile),
    )
    assert choice.reasons[0] == status
    assert choice.label == "HYPOTHETICAL"
    assert choice.stop == 100 - 2 * atr
    if status == "per_trade_risk":
        assert net_stop_loss(100, choice.stop, choice.collateral_usd / 100, cost) == pytest.approx(1)
    elif status == "participation_cap":
        assert choice.collateral_usd == 10
    else:
        assert choice.collateral_usd == 0


def test_joint_size_leverage_prefers_spare_buffer_instead_of_maximum():
    order = GOOD.model_copy(
        update={
            "instrument": "perp",
            "leverage": 10,
            "collateral_usd": 100,
            "assumed_edge_bps": 400,
        }
    )
    choice = size_opportunity(
        order,
        shrink_edge(0, 0, 0, EvidenceStatus.UNVALIDATED),
        equity=100,
        atr=3,
        volatility=0.005,
        cost=AssetCosts(),
        config=PortfolioConfig(),
        leverage=LeverageConfig(leverage_simulation_enabled=True, max_simulated_leverage=10),
    )
    assert choice.collateral_usd > 0 and choice.leverage == 2
    assert choice.expected_net > 0


def candidate(symbol, key, style, *, edge=0.03, size=25, timeframe=Timeframe.H1, assumed=300):
    order = GOOD.model_copy(
        update={
            "symbol": symbol,
            "idempotency_key": key,
            "style": style,
            "timeframe": timeframe,
            "data_as_of": GOOD.data_as_of.replace(hour=0) if timeframe is Timeframe.D1 else GOOD.data_as_of,
            "assumed_edge_bps": assumed,
            "collateral_usd": 100,
            "cluster": "A",
        }
    )
    cost = AssetCosts()
    return Candidate(order, SizeChoice(size, 1, 98, edge, 0.005, 0.0004, 0.001, 0.1, ("test",)), cost)


def test_allocator_caps_same_asset_cluster_and_cash_and_is_deterministic():
    ranked = [
        candidate("A", "first", Style.DAY, edge=0.05),
        candidate("A", "same", Style.SWING, edge=0.04, timeframe=Timeframe.D1),
        candidate("B", "second", Style.MOMENTUM, edge=0.03),
        candidate("C", "tiny", Style.REVERSION, edge=0.02, size=0.30),
        candidate("D", "unvalidated", Style.ANOMALY, edge=0.01, assumed=0),
    ]
    symbols = ("A", "B", "C", "D")
    correlations = Correlations(symbols, np.ones((4, 4)), {s: "A" for s in symbols}, 0)
    cfg = PortfolioConfig(profile="conservative")
    cfg = PortfolioConfig(
        profile="conservative",
        conservative=cfg.limits.model_dump()
        | {
            "cluster_exposure": 0.35,
        },
    )
    outcome = allocate(ranked, correlations, 100, cfg)
    assert outcome == allocate(ranked[::-1], correlations, 100, cfg)
    assert outcome.collateral == {"first": 25, "second": 10}
    assert outcome.reasons["same"] == "merged_same_asset"
    assert outcome.reasons["second"] == "cluster_exposure"
    assert outcome.reasons["tiny"].startswith("min_order")
    assert outcome.reasons["unvalidated"] == "unvalidated_edge"
    assert sum(outcome.weights.values()) + outcome.cash_weight == pytest.approx(1)
    assert outcome.estimated_volatility == pytest.approx(0.007)
    assert outcome.effective_bets == pytest.approx(1)
    assert [c.order.style for c in rank_opportunities(ranked[::-1])] == [
        Style.DAY,
        Style.SWING,
        Style.MOMENTUM,
        Style.REVERSION,
        Style.ANOMALY,
    ]


def test_allocator_keeps_cash_when_no_edge_or_whole_lot_is_unaffordable():
    corr = Correlations(("A",), np.eye(1), {"A": "A"}, 0)
    negative = candidate("A", "first", Style.ANOMALY, edge=-0.01)
    odd_lot = candidate("A", "second", Style.ANOMALY)
    for opportunity, config in (
        (negative, PortfolioConfig()),
        (odd_lot, PortfolioConfig(fractional_assumed=False)),
    ):
        alloc = allocate([opportunity], corr, 100, config)
        assert alloc.cash_weight == 1 and alloc.collateral == {}


def test_completed_return_correlation_future_rows_cannot_change_past():
    rng = np.random.default_rng(19)
    prices = 100 * (1 + rng.normal(0, 0.02, 50)).cumprod()
    source = market([(x, x, x, x, 0) for x in prices])
    mutated = source.bars.copy()
    mutated.loc[39:, "close"] *= 100
    at = source.bars.ts.iloc[39]
    orig = completed_returns(source.bars, source.asset_class, source.timeframe, at)
    other = completed_returns(mutated, source.asset_class, source.timeframe, at)
    pd.testing.assert_series_equal(orig, other)
    corr = correlate({"A": orig, "B": other, "C": -orig}, at, window=30, threshold=0.7)
    assert corr.clusters == {"A": "A", "B": "A", "C": "A"}
    overlap = corr.overlap[0, 1]
    assert overlap == 30
    assert corr.matrix[0, 1] == pytest.approx(overlap / (overlap + 10))
    assert corr.matrix[0, 2] == pytest.approx(-overlap / (overlap + 10))
    assert np.linalg.eigvalsh(corr.matrix).min() >= -1e-12


def test_frozen_portfolio_stress_runs_4d_resimulation():
    selected = candidate("A", "first", Style.DAY)
    source = market([flat] * 125, symbol="A")
    options = dict(
        equity=100,
        config=PortfolioConfig(),
        as_of=source.bars.ts.iloc[-1] + pd.Timedelta(hours=1),
        costs=CostModel(),
    )
    no_sample = stress_plan(
        [selected],
        {"first": 10},
        {("A", Timeframe.H1): replace(source, bars=source.bars.head(10))},
        **options,
    )
    assert no_sample["status"] == "insufficient aligned sample"
    result = stress_plan([selected], {"first": 10}, {("A", Timeframe.H1): source}, **options)
    assert result["samples"] == 99 and result["fill_path_fraction"] == 1
    assert result["resampled_liquidation_fraction"] == 0 and result["resampled_ruin_fraction"] == 0
    assert result["max_drawdown_p95"] >= 0
