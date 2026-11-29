"""SYNTHETIC replay integration, adaptive causality and 4D properties."""

import hashlib
import json
from dataclasses import asdict, replace

import numpy as np
import pandas as pd
import pytest
from test_backtest_engine import Scripted, entry, flat, free, market
from test_backtest_leverage import CAP, CONFIG, COSTS, PERP, replay

from quant_ai.backtest.adaptive_exits import BreakEven, FixedExit, TrailingATR, compare_exits
from quant_ai.backtest.costs import CostModel
from quant_ai.backtest.engine import run_backtest
from quant_ai.backtest.leverage import run_leveraged
from quant_ai.backtest.leverage_math import liquidation_price
from quant_ai.config import PortfolioConfig
from quant_ai.risk import RiskEngine, Style
from quant_ai.risk.storage import RiskJournal, engage


def serialized(result):
    contents = asdict(result)
    contents["rejections"] = dict(result.rejections)
    return json.dumps(contents, default=str).encode()


@pytest.mark.parametrize(
    ("method", "expected"),
    [
        ({"position_usd": 20}, "aec3af396869d36bd24c9404acb2a1af10f04a306d8f2f93e1bb569326d80cd8"),
        ({"risk_pct": 1.0}, "db45e318b588a10b675e2a17fe3312a0843e7458c4a8a6f2d14e04cddace71eb"),
    ],
)
def test_default_and_explicit_fixed_backtest_bytes_match_pre_phase5(method, expected):
    source = market([entry, flat, (100, 125, 85, 101, 0), entry, flat, (108, 110, 107, 109, 0)])
    options = dict(costs=CostModel(), **method)
    before = serialized(run_backtest([source], Scripted(), **options))
    after = serialized(
        run_backtest([source], Scripted(), risk_engine=None, exit_policy=FixedExit(), **options)
    )
    assert before == after
    assert hashlib.sha256(after).hexdigest() == expected


@pytest.mark.parametrize(("policy", "stop"), [(TrailingATR(), 108), (BreakEven(), 100)])
def test_adaptive_policy_only_tightens_for_next_bar(policy, stop):
    rows = [entry, (100, 110, 98, 109, 0), (109, 110, 99, 109, 0), flat]
    source = market(rows)
    options = dict(costs=CostModel(crypto=free), exit_policy=policy)
    result = run_backtest([source], Scripted(), **options)
    update = next(a for a in result.audit if a.reason == "adaptive_bracket")
    assert update.stop == stop
    assert result.trades[0].exit_reason == "stop"
    assert result.fills[1].raw_price == stop
    assert result.fills[0].at < result.fills[1].at and update.at < result.fills[1].at
    cutoff = source.bars.ts.iloc[2] + pd.Timedelta(minutes=30)
    mutated = source.bars.copy()
    mutated.loc[2:, ["high", "low", "close"]] = (200, 1, 199)
    assert serialized(run_backtest([source], Scripted(), as_of=cutoff, **options)) == serialized(
        run_backtest([replace(source, bars=mutated)], Scripted(), as_of=cutoff, **options)
    )


def test_walk_forward_selection_is_frozen_before_test():
    source = market([entry, (100, 125, 99, 100, 0), flat] * 30)
    bars = source.bars.copy()
    bars.loc[48:, ["high", "low"]] = (102, 85)
    options = dict(
        train_bars=45,
        test_bars=24,
        max_holding_bars=3,
        min_trades=2,
        label="SYNTHETIC",
        costs=COSTS,
    )
    a, b = [
        compare_exits([m], Scripted(), **options)["windows"][0] for m in (source, replace(source, bars=bars))
    ]
    assert a["train"] == b["train"] and a["selected"] == b["selected"]
    assert a["test_fixed"]["net_profit_usd"] != b["test_fixed"]["net_profit_usd"]


def test_risk_replay_enforces_clusters_and_latches_loss_without_entry(tmp_path):
    quiet = (100, 100, 100, 100, 0)
    first = market(
        [quiet] * 29
        + [(100, 100, 100, 100, 1), quiet, (65, 65, 65, 65, 0), quiet, (100, 100, 100, 100, 1), quiet],
        symbol="A",
    )
    second = market([quiet] * 29 + [(100, 100, 100, 100, 1)] + [quiet] * 5, symbol="B")
    cfg = PortfolioConfig(profile="conservative")
    cfg = PortfolioConfig(
        profile="conservative",
        conservative=cfg.limits.model_dump()
        | {
            "cluster_exposure": 0.07,
            "daily_loss": 0.02,
        },
    )
    risk = RiskEngine(tmp_path, config=cfg)
    result = run_backtest(
        [first, second],
        Scripted(),
        risk_engine=risk,
        risk_assumed_edges={Style.DAY: 300},
        costs=COSTS,
        position_usd=25,
    )
    buys = [fill for fill in result.fills if fill.side == "buy"]
    assert len(buys) == 1 and buys[0].shares * buys[0].raw_price == pytest.approx(7)
    assert "cluster_exposure" in result.rejections
    assert "kill_switch_engaged" in result.rejections
    assert result.halted
    with RiskJournal(tmp_path).transaction() as connection:
        assert connection.execute("SELECT COUNT(*) FROM risk_decisions").fetchone() == (0,)
    assert sum(row.action == "risk_approval" for row in result.audit) == 1
    assert sum(row.action == "risk_reservation" and row.reason == "filled" for row in result.audit) == 1


def test_manual_kill_switch_halts_replay_entries(tmp_path):
    quiet = (100, 100, 100, 100, 0)
    source = market([quiet] * 30 + [(100, 100, 100, 100, 1), quiet])
    with RiskJournal(tmp_path).transaction() as connection:
        engage(connection, "manual")
    result = run_backtest(
        [source],
        Scripted(),
        risk_engine=RiskEngine(tmp_path),
        risk_assumed_edges={Style.DAY: 300},
    )
    assert result.rejections == {"kill_switch_engaged": 1}
    assert not result.fills and result.halted


@pytest.mark.parametrize("seed", [12, 23, 43, 89])
def test_seeded_phase4d_ledger_liquidation_and_causal_properties(seed):
    rng = np.random.default_rng(seed)
    lows = rng.uniform(55, 98, 8).tolist()
    first_cross = int(rng.integers(1, len(lows)))
    lows[first_cross] = 53
    # Brackets are disabled so the liquidation threshold is the first adverse risk exit.
    rows = [entry, *((100, 102, low, 100, 0) for low in lows), flat]
    settings = dict(position_usd=20, brackets_enabled=False, max_cost_to_reward=None)
    result = replay(rows, **settings)
    assert serialized(result) == serialized(replay(rows, **settings))
    assert result.liquidation_count == 1
    assert result.fills[-1].at == market(rows).bars.ts.iloc[first_cross + 1] + pd.Timedelta(hours=1)
    assert result.fills[-1].raw_price == pytest.approx(54.5)
    for mark in result.risk_marks:
        assert mark.cash + mark.market_value + mark.receivables == pytest.approx(mark.equity)
        assert mark.collateral >= 0
        assert mark.cash >= 0
    source = market(rows)
    cutoff = source.bars.ts.iloc[3] + pd.Timedelta(minutes=15)
    altered = source.bars.copy()
    altered.loc[3:, ["high", "low", "close"]] = (110, 1, 108)
    options = dict(config=CONFIG, costs=COSTS, capital=CAP, as_of=cutoff, **settings)
    args = options | {"instrument_type": "perp", "multiplier": 2, "rules": PERP}
    assert serialized(run_leveraged([source], Scripted(), **args)) == serialized(
        run_leveraged([replace(source, bars=altered)], Scripted(), **args)
    )
    prefix = replace(source, bars=source.bars.iloc[:4])
    assert serialized(run_leveraged([prefix], Scripted(), **args)) == serialized(
        run_leveraged([source], Scripted(), **args)
    )
    assert serialized(run_leveraged([source], Scripted(), multiplier=1, **options)) == serialized(
        run_backtest([source], Scripted(), costs=COSTS, capital=CAP, as_of=cutoff, **settings)
    )


def test_phase4d_monotone_funding_borrow_and_liquidation_price():
    for side in (1, -1):
        prices = [liquidation_price(100, multiple, 0.045, direction=side) for multiple in range(2, 11)]
        assert np.all(side * np.diff(prices) > 0)
    costs = []
    for duration in (9, 17, 25):
        result = replay(
            [entry, *([flat] * 30)],
            position_usd=20,
            max_holding_bars=duration,
            rules=PERP.model_copy(update={"funding_bps": 5}),
        )
        costs.append(result.trades[0].funding)
    assert costs[0] < costs[1] < costs[2]
    # Build a true market-calendar daily path to test margin accrual across closures.
    from quant_ai.data.calendar import expected_bar_starts
    from quant_ai.data.models import AssetClass, Timeframe

    source = market([entry, *([flat] * 14)], asset=AssetClass.EQUITY)
    source.bars["ts"] = expected_bar_starts(
        AssetClass.EQUITY,
        Timeframe.D1,
        pd.Timestamp("2025-01-02", tz="UTC"),
        pd.Timestamp("2025-02-14", tz="UTC"),
    )[: len(source.bars)]

    class CloserStop(Scripted):
        def compute(self, bars):
            return super().compute(bars).assign(stop_dist=5.0)

    margin = []
    for duration in (2, 4, 6):
        result = run_leveraged(
            [source],
            CloserStop(),
            config=CONFIG,
            instrument_type="margin",
            multiplier=2,
            costs=COSTS,
            capital=CAP,
            position_usd=20,
            max_holding_bars=duration,
        )
        margin.append(result.trades[0].borrow)
    assert margin[0] < margin[1] < margin[2]


def test_higher_timeframe_risk_uses_only_completed_bars():
    from quant_ai.data.models import Timeframe

    quiet = (100, 100, 100, 100, 0)
    source = market([quiet] * 29 + [(100, 100, 100, 100, 1), quiet])
    trend = 200 - np.arange(55)
    daily = market([(x, x, x, x, 0) for x in trend])
    daily.bars["ts"] = pd.date_range("2025-01-03", periods=55, freq="D", tz="UTC").shift(-54, freq="D")
    daily = replace(daily, timeframe=Timeframe.D1)
    changed = daily.bars.copy()
    changed.loc[54, ["open", "high", "low", "close"]] = 500
    outputs = [
        run_backtest(
            [source],
            Scripted(),
            risk_engine=RiskEngine(None),
            risk_assumed_edges={Style.DAY: 300},
            risk_higher_timeframes={source.symbol: higher},
        )
        for higher in (daily, replace(daily, bars=changed))
    ]
    assert outputs[0].rejections == {"opposite_higher_timeframe": 1}
    assert serialized(outputs[0]) == serialized(outputs[1])


def test_proposal_without_visible_open_is_audited_without_reserving_key(tmp_path):
    quiet = (100, 100, 100, 100, 0)
    source = market([quiet] * 29 + [(100, 100, 100, 100, 1), quiet])
    cutoff = source.bars.ts.iloc[-1]
    options = dict(risk_engine=RiskEngine(tmp_path), risk_assumed_edges={Style.DAY: 300})
    waiting = run_backtest([source], Scripted(), as_of=cutoff, **options)
    assert waiting.pending_orders == (source.symbol,)
    assert "execution_price_unavailable" in waiting.rejections and not waiting.fills
    replayed = run_backtest([source], Scripted(), **options)
    assert len(replayed.fills) == 1 and replayed.fills[0].side == "buy"
    with RiskJournal(tmp_path).transaction() as connection:
        assert connection.execute("SELECT accepted FROM risk_decisions ORDER BY rowid").fetchall() == []
    assert not any(row.action == "risk_reservation" for row in waiting.audit)
    assert [row.reason for row in replayed.audit if row.action == "risk_reservation"] == ["pending", "filled"]
