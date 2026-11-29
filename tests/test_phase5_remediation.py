"""SYNTHETIC reproductions of the independent Phase 5 audit."""

from concurrent.futures import ThreadPoolExecutor

import pandas as pd
import pytest
from test_backtest_engine import Scripted, market
from test_phase5_replay import serialized
from test_phase5_risk import FLAT, GOOD, NOW

from quant_ai.backtest.adaptive_exits import FixedExit, Levels
from quant_ai.backtest.engine import run_backtest
from quant_ai.config import PortfolioConfig
from quant_ai.indicators import corwin_schultz_spread
from quant_ai.risk import EvidenceStatus, RiskEngine, Style
from quant_ai.risk.storage import engage, switch_status

QUIET = (100, 100, 100, 100, 0)
SIGNAL = (100, 100, 100, 100, 1)


@pytest.mark.parametrize(
    ("limits", "slots", "cash"),
    [
        ({"max_daily_trades": 3}, 3, 80),
        ({"max_daily_trades": 12, "max_positions": 4}, 4, 80),
        ({"max_daily_trades": 12, "max_positions": 10}, 5, 80),
    ],
)
def test_h1_concurrent_distinct_keys_reserve_capacity(limits, slots, cash):
    base = PortfolioConfig(profile="conservative")
    config = PortfolioConfig(
        profile="conservative",
        conservative=base.limits.model_dump() | limits,
        balanced=base.balanced.model_dump() | {"max_daily_trades": 12, "max_positions": 10},
    )
    engine = RiskEngine(None, config=config)

    def request(index):
        order = GOOD.model_copy(
            update={
                "symbol": f"COIN{index}/USD",
                "idempotency_key": str(index),
                "collateral_usd": 100,
                "cluster": str(index),
            }
        )
        return engine.decide(order, FLAT, at=NOW)

    with ThreadPoolExecutor(5) as pool:
        results = list(pool.map(request, range(5)))
    accepted = [r for r in results if r.status != "rejected"]
    assert len(accepted) == slots
    assert sum(r.collateral_usd for r in accepted) <= cash


def test_h2_replays_have_identical_starting_risk_state():
    source = market([QUIET] * 30 + [SIGNAL, QUIET, (100, 121, 99, 100, 0), SIGNAL, QUIET])
    opts = dict(risk_engine=RiskEngine(None), risk_assumed_edges={Style.DAY: 300})
    first = run_backtest([source], Scripted(), **opts)
    second = run_backtest([source], Scripted(), **opts)
    assert first.fills
    assert serialized(first) == serialized(second)


def test_h3_breach_survives_failed_decision_insert():
    engine = RiskEngine(None)
    with engine._journal.transaction() as db:
        db.execute("ALTER TABLE risk_decisions ALTER decision SET DATA TYPE INTEGER USING 0")
    loss = FLAT.model_copy(update={"equity": 80, "cash": 80, "unrealised_pnl_today": -20})
    assert engine.decide(GOOD, loss, at=NOW).reasons == ("risk_journal_unavailable",)
    with engine._journal.transaction() as db:
        assert switch_status(db) == (True, "daily_loss_limit")
        db.execute("ALTER TABLE risk_decisions ALTER decision SET DATA TYPE JSON USING '{}'")
    assert engine.decide(GOOD, FLAT, at=NOW).status == "rejected"


def test_h3_observe_reports_manually_engaged_switch():
    engine = RiskEngine(None)
    with engine._journal.transaction() as db:
        engage(db, "manual")
    assert engine.observe(FLAT)


def test_h4_midnight_close_uses_bar_start_day():
    source = market(
        [QUIET] * 30 + [SIGNAL, (100, 115, 100, 115, 0), (115, 115, 100, 115, 0), (115, 115, 115, 115, 0)]
    )
    source.bars["ts"] = pd.date_range("2025-01-01 20:00Z", periods=len(source.bars), freq="h")
    assert source.bars.ts.iloc[-1].tz_convert("America/New_York").hour == 0
    base = PortfolioConfig()
    config = PortfolioConfig(aggressive=base.limits.model_dump() | {"daily_loss": 0.1})
    result = run_backtest(
        [source],
        Scripted(),
        risk_engine=RiskEngine(None, config=config),
        risk_assumed_edges={Style.DAY: 300},
        position_usd=95,
    )
    assert result.fills
    assert not result.halted


def test_h5_count_only_cannot_certify_an_edge():
    order = GOOD.model_copy(
        update={"evidence_status": EvidenceStatus.VALIDATED, "evidence_trades": 30, "assumed_edge_bps": 0}
    )
    assert RiskEngine(None).decide(order, FLAT, at=NOW).status == "rejected"


def test_h7_gated_exit_policy_cannot_widen_initial_stop():
    class Widen(FixedExit):
        def update(self, bar, position):
            return Levels(50, position.current.target)

    source = market([QUIET] * 30 + [SIGNAL, QUIET, (100, 100, 50, 100, 0)])
    result = run_backtest(
        [source],
        Scripted(),
        exit_policy=Widen(),
        risk_engine=RiskEngine(None),
        risk_assumed_edges={Style.DAY: 300},
    )
    assert result.fills[-1].raw_price == 90
    assert any(row.reason == "adaptive_stop_widening" for row in result.audit)


def test_m5_disjoint_price_ranges_make_spread_unavailable():
    spread = corwin_schultz_spread(pd.Series([101.0, 101.0, 121.0]), pd.Series([99.0, 99.0, 119.0]))
    assert pd.isna(spread.iloc[-1])


def test_h1_rejects_stale_session_and_snapshot_and_releases_cancel():
    from quant_ai.risk import PortfolioState

    engine = RiskEngine(None)
    fields = FLAT.model_dump() | {"account_id": "a", "session_id": "s", "version": 1, "as_of": NOW}
    state = PortfolioState.model_validate(fields)
    result = engine.decide(GOOD, state, at=NOW)
    assert result.reservation_id
    changed = GOOD.model_copy(update={"symbol": "OTHER/USD", "idempotency_key": "another"})
    assert engine.decide(changed, state.model_copy(update={"session_id": "other"}), at=NOW).reasons == (
        "snapshot_session_mismatch",
    )
    assert engine.decide(changed, state.model_copy(update={"version": 0}), at=NOW).reasons == (
        "snapshot_version_stale",
    )
    assert engine.decide(
        changed, state.model_copy(update={"cash": 99, "equity": 99, "unrealised_pnl_today": -1}), at=NOW
    ).reasons == ("snapshot_version_conflict",)
    assert engine.cancel(result.reservation_id, state, at=NOW)
    with engine._journal.transaction() as db:
        assert db.execute("SELECT status FROM risk_reservations").fetchone() == ("cancelled",)


def test_instrument_reasons_are_specific_and_all_applicable():
    order = GOOD.model_copy(update={"instrument": "margin", "side": -1, "stop": 110, "target": 70})
    decision = RiskEngine(None).decide(order, FLAT, at=NOW)
    assert decision.reasons == (
        "instrument_not_eligible_for_asset_class",
        "leverage_simulation_off",
        "shorts_disabled",
        "shorts_not_supported_for_instrument_model",
        "leverage_must_exceed_1x_for_margin_or_perp",
    )
    assert decision.requested_instrument == "margin"
    assert decision.effective_instrument is None
    assert decision.rule_provenance == "BROKER-ASSUMPTION (UNVERIFIED)"


def test_h5_unrelated_candidate_sample_does_not_change_hypothetical_replay():
    from quant_ai.data.models import Timeframe

    source = market([QUIET] * 30 + [SIGNAL, QUIET])
    opts = dict(risk_engine=RiskEngine(None), risk_assumed_edges={Style.DAY: 300})
    actual = run_backtest([source], Scripted(), **opts)
    unrelated = run_backtest(
        [source], Scripted(), **opts, risk_validated_samples={("other", "other", Timeframe.H1): 30}
    )
    assert actual.fills
    assert serialized(actual) == serialized(unrelated)


def test_m1_joint_sizing_finds_interior_optimum():
    from quant_ai.backtest.costs import AssetCosts
    from quant_ai.risk.sizing import shrink_edge, size_opportunity

    order = GOOD.model_copy(update={"collateral_usd": 100, "assumed_edge_bps": 400})
    cost = AssetCosts(half_spread_bps=0, slippage_bps=0)
    choice = size_opportunity(
        order,
        shrink_edge(0, 0, 0, EvidenceStatus.UNVALIDATED),
        equity=100,
        atr=1,
        volatility=0.0398,
        cost=cost,
        config=PortfolioConfig(),
    )
    assert choice.collateral_usd == pytest.approx(12.62594, rel=1e-5)


def test_m2_invalid_covariance_neighbor_and_case_alias_do_not_consume_capacity():
    from dataclasses import replace

    import numpy as np
    from test_phase5_portfolio import candidate

    from quant_ai.portfolio import allocate
    from quant_ai.risk.correlation import Correlations

    clean = candidate("AAA", "clean", Style.DAY)
    alias = candidate("aaa", "alias", Style.SWING, edge=0.02)
    bad = candidate("BBB", "bad", Style.DAY, edge=0.05)
    bad = replace(bad, size=replace(bad.size, variance=float("nan")))
    corr = Correlations(("AAA", "BBB"), np.eye(2), {}, 0)
    cfg = PortfolioConfig()
    outcome = allocate([clean, bad, alias], corr, 100, cfg)
    assert outcome.collateral == {"clean": 25}
    assert outcome == allocate([alias, clean, bad], corr, 100, cfg)


def test_m3_missing_long_short_pair_earns_no_diversification():
    from dataclasses import replace

    import numpy as np
    from test_phase5_portfolio import candidate

    from quant_ai.portfolio.allocator import portfolio_statistics
    from quant_ai.risk.correlation import Correlations

    left = candidate("A", "a", Style.DAY)
    right = candidate("B", "b", Style.DAY)
    right = replace(right, order=right.order.model_copy(update={"side": -1}))
    corr = Correlations((), np.empty((0, 0)), {}, 0)
    vol, bets = portfolio_statistics([left, right], corr, 100, {"a": 25, "b": 25})
    assert vol == pytest.approx(0.01)
    assert bets == pytest.approx(1)


def test_h6_stress_gap_does_not_cancel_every_entry():
    from dataclasses import replace

    from test_backtest_engine import flat
    from test_phase5_portfolio import candidate

    from quant_ai.backtest.costs import CostModel
    from quant_ai.data.models import Timeframe
    from quant_ai.portfolio.stress import stress_plan

    sleeve = candidate("A", "a", Style.DAY)
    source = market([flat] * 125, symbol="A")
    source = replace(source, bars=source.bars.drop(index=1).reset_index(drop=True))
    report = stress_plan(
        [sleeve],
        {"a": 10},
        {("A", Timeframe.H1): source},
        100,
        PortfolioConfig(),
        as_of=source.bars.ts.iloc[-1] + pd.Timedelta(hours=1),
        costs=CostModel(),
    )
    assert report.get("fill_path_fraction", 0) == 1
    assert report["full_basket_fill_rate"] == 1
    assert report["executed_weights"]["a"] == pytest.approx(0.1)


def test_m4_perp_break_even_includes_accrued_funding():
    from test_backtest_leverage import CAP, CONFIG, COSTS

    from quant_ai.backtest.adaptive_exits import BreakEven
    from quant_ai.backtest.leverage import run_leveraged

    quiet = (100, 101, 99, 100, 0)
    source = market([SIGNAL] + [quiet] * 9 + [(100, 111, 99, 110, 0), (110, 111, 99, 100, 0)])
    result = run_leveraged(
        [source],
        Scripted(),
        config=CONFIG,
        capital=CAP,
        costs=COSTS,
        instrument_type="perp",
        multiplier=2,
        position_usd=20,
        exit_policy=BreakEven(),
    )
    assert result.trades[0].funding > 0
    assert result.trades[0].net_pnl == pytest.approx(0, abs=1e-10)


def test_l1_older_event_cannot_enter_after_account_snapshot():
    from datetime import timedelta

    engine = RiskEngine(None)
    assert engine.decide(GOOD, FLAT, at=NOW).status == "approved"
    older = NOW - timedelta(hours=1)
    state = FLAT.model_copy(update={"version": 1, "as_of": older})
    order = GOOD.model_copy(
        update={
            "data_as_of": GOOD.data_as_of - timedelta(hours=1),
            "idempotency_key": "backdated",
            "symbol": "ALT/USD",
        }
    )
    assert engine.decide(order, state, at=older).reasons == ("snapshot_version_stale",)


def test_m6_entry_quality_does_not_rescan_the_full_history(monkeypatch):
    import quant_ai.backtest.engine as replay_engine

    original = replay_engine.validate_ohlcv
    sizes = []

    def traced(bars, *args, **kwargs):
        sizes.append(len(bars))
        return original(bars, *args, **kwargs)

    monkeypatch.setattr(replay_engine, "validate_ohlcv", traced)
    source = market([QUIET] * 30 + [SIGNAL, QUIET, (100, 125, 99, 100, 0)] * 10)
    result = run_backtest(
        [source], Scripted(), risk_engine=RiskEngine(None), risk_assumed_edges={Style.DAY: 300}
    )
    assert len(result.trades) >= 5
    assert len(sizes) <= 1


def test_l1_edits_to_committed_decisions_are_detected():
    import quant_ai.risk.storage as storage

    engine = RiskEngine(None)
    assert engine.decide(GOOD, FLAT, at=NOW).status == "approved"
    with engine._journal.transaction() as db:
        db.execute("UPDATE risk_decisions SET decision = '{}'")
        assert not storage.verify_integrity(db)


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"net_per_trade": -0.01}, "nonpositive_validated_net_edge"),
        ({"cost_id": "unmatched"}, "edge_evidence_identity_mismatch"),
        ({"train_end": NOW + pd.Timedelta(minutes=1)}, "edge_evidence_not_yet_available"),
    ],
)
def test_h5_structured_evidence_must_match_and_precede_signal(change, reason):
    from quant_ai.backtest.costs import CostModel
    from quant_ai.risk import EdgeEvidence
    from quant_ai.risk.engine import cost_identity

    evidence = EdgeEvidence(
        train_end=NOW,
        strategy_id=GOOD.strategy_id,
        cost_id=cost_identity(CostModel().crypto),
        net_per_trade=0.01,
        uncertainty=0.005,
        n=40,
        source="synthetic frozen training",
        symbol=GOOD.symbol,
        timeframe=GOOD.timeframe,
    )
    base = {"assumed_edge_bps": 0, "evidence_status": EvidenceStatus.VALIDATED}
    assert (
        RiskEngine(None)
        .decide(
            GOOD.model_copy(update=base | {"edge_evidence": evidence}),
            FLAT,
            at=NOW,
        )
        .status
        == "approved"
    )
    assert (
        reason
        in RiskEngine(None)
        .decide(
            GOOD.model_copy(update=base | {"edge_evidence": evidence.model_copy(update=change)}),
            FLAT,
            at=NOW,
        )
        .reasons
    )


def test_m6_correlation_scale_smoke():
    from time import monotonic

    import numpy as np

    from quant_ai.risk.correlation import correlate

    rng = np.random.default_rng(56)
    clock = pd.date_range("2022-01-01", periods=20_000, freq="h", tz="UTC")
    series = {f"S{i:02}": pd.Series(rng.normal(0, 0.01, len(clock)), index=clock) for i in range(40)}
    started = monotonic()
    for cutoff in clock[-12:]:
        matrix = correlate(series, cutoff, window=60, threshold=0.7)
        assert matrix.overlap[0, 1] == 60
    assert monotonic() - started < 15


def test_h2_walk_forward_arms_and_leverage_pair_use_distinct_risk_state():
    from test_backtest_leverage import CAP, CONFIG, COSTS

    from quant_ai.backtest.adaptive_exits import compare_exits
    from quant_ai.backtest.leverage import run_leveraged

    source = market([QUIET] * 30 + [SIGNAL, QUIET, (100, 125, 99, 100, 0)] * 30)
    config = PortfolioConfig(profile="conservative")
    engine = RiskEngine(None, leverage=CONFIG, config=config)
    kwargs = dict(risk_engine=engine, risk_assumed_edges={Style.DAY: 300}, costs=COSTS)
    study = compare_exits(
        [source],
        Scripted(),
        train_bars=54,
        test_bars=24,
        max_holding_bars=3,
        min_trades=2,
        label="SYNTHETIC",
        **kwargs,
    )
    scores = study["windows"][0]["train"]
    assert scores["fixed"]["trade_count"] > 0
    assert scores["time_decay"]["trade_count"] > 0

    class Closer(Scripted):
        def compute(self, bars):
            return super().compute(bars).assign(stop_dist=3.0)

    high, low = [
        run_leveraged(
            [source],
            Closer(),
            config=CONFIG,
            capital=CAP,
            instrument_type="perp",
            multiplier=multiple,
            position_usd=15,
            **kwargs,
        )
        for multiple in (3, 2)
    ]
    assert not high.fills and high.rejections["risk_leverage_requires_replay"]
    assert low.fills
