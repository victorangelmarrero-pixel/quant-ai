"""SYNTHETIC mechanics and statistical guard tests. No historical performance assertions."""

import json
from dataclasses import asdict, replace

import pandas as pd
import pytest
from pydantic import ValidationError
from test_backtest_engine import Scripted, entry, flat, free, market

from quant_ai.backtest.carry import planned_carry_fraction
from quant_ai.backtest.costs import CostModel
from quant_ai.backtest.engine import run_backtest
from quant_ai.backtest.leverage import (
    FUNDING_SCENARIOS,
    daily_reset_etf,
    leverage_metrics,
    ruin_bootstrap,
    run_leveraged,
)
from quant_ai.backtest.leverage_math import liquidation_price
from quant_ai.backtest.optimizer import (
    POSITIONS,
    REJECT_LEVERAGE,
    ResearchChoice,
    anomaly_profitability,
    configuration_grid,
    leverage_gate,
    optimize_leverage,
)
from quant_ai.config import INSTRUMENT_RULES, CapitalConfig, LeverageConfig
from quant_ai.data.calendar import expected_bar_starts
from quant_ai.data.models import AssetClass, Timeframe

CAP = CapitalConfig(min_cash_reserve_pct=0, max_position_pct_of_equity=100, max_trades_per_day=24)
COSTS = CostModel(crypto=free, equity=free)
CONFIG = LeverageConfig(leverage_simulation_enabled=True, max_simulated_leverage=10)
PERP = INSTRUMENT_RULES["perp"].model_copy(
    update={"funding_bps": 0, "taker_fee_bps": 0, "maker_fee_bps": 0, "liquidation_fee_bps": 0}
)


def replay(rows, **kwargs):
    return run_leveraged(
        [market(rows)],
        Scripted(),
        **(
            {
                "config": CONFIG,
                "instrument_type": "perp",
                "multiplier": 2,
                "rules": PERP,
                "costs": COSTS,
                "capital": CAP,
            }
            | kwargs
        ),
    )


def test_long_and_short_liquidation_prices_with_fees():
    assert liquidation_price(100, 4, 0.05) == pytest.approx(80)
    assert liquidation_price(100, 4, 0.05, direction=-1) == pytest.approx(120)
    assert liquidation_price(100, 4, 0.05, exit_fee_fraction=0.01, prepaid_fraction=0.01) == pytest.approx(
        81 / 0.99
    )
    assert liquidation_price(
        100, 4, 0.05, direction=-1, exit_fee_fraction=0.01, prepaid_fraction=0.01
    ) == pytest.approx(119 / 1.01)


def test_adverse_extreme_liquidates_before_target_at_maintenance():
    rules = PERP.model_copy(update={"liquidation_fee_bps": 50})
    result = replay([entry, (100, 125, 54, 110, 1), flat], rules=rules, position_usd=20)
    assert result.liquidation_count == 1
    assert len(result.fills) == 2
    trade = result.trades[0]
    assert trade.exit_reason == "liquidation"
    assert result.fills[-1].raw_price == pytest.approx(54.5 / 0.995)
    assert trade.liquidation_fee == pytest.approx(0.4 * result.fills[-1].raw_price * 0.005)
    assert not result.ruin
    assert result.shortfall_beyond_collateral == 0


def test_open_gap_liquidates_with_shortfall_clamp_and_ruin():
    result = replay([entry, flat, (25, 110, 24, 100, 1), flat], position_usd=100)
    trade = result.trades[0]
    assert trade.exit_reason == "liquidation_gap"
    assert result.fills[-1].raw_price == 25
    assert trade.net_pnl == pytest.approx(-150)
    assert result.shortfall_beyond_collateral == pytest.approx(50)
    assert result.risk_marks[-1].equity == 0
    assert result.risk_marks[-1].shortfall_writeoff == pytest.approx(50)
    assert result.ruin and result.halted
    assert leverage_metrics(result)["max_drawdown"] == 1
    assert set(result.gap_stress) == {5, 10, 20}


def test_short_requires_research_flag_and_mirrors_adverse_extreme():
    class Short(Scripted):
        def compute(self, df):
            return super().compute(df).assign(exit_short=False)

    rows = [(*flat[:4], -1), (100, 149, 75, 100, 0)]
    options = dict(instrument_type="perp", multiplier=2, costs=COSTS, rules=PERP, position_usd=20)
    assert not run_leveraged([market(rows)], Short(), config=CONFIG, **options).fills
    config = CONFIG.model_copy(update={"simulate_shorts": True})
    result = run_leveraged([market(rows)], Short(), config=config, **options)
    assert [fill.side for fill in result.fills] == ["sell", "buy"]
    assert result.trades[0].exit_reason == "liquidation"
    assert result.fills[-1].raw_price == pytest.approx(145.5)


def test_funding_amount_timestamp_and_ledger_identities():
    rules = PERP.model_copy(update={"funding_bps": 5, "taker_fee_bps": 10})
    rows = [entry, *([flat] * 6), (100, 112, 99, 110, 0), (110, 111, 109, 110, 0)]
    result = replay(rows, rules=rules, position_usd=20, max_holding_bars=7)
    funding = [event for event in result.audit if event.reason == "hypothetical_funding"]
    assert [(item.at.hour, item.amount) for item in funding] == [(8, pytest.approx(0.4 * 110 * 0.0005))]
    trade = result.trades[0]
    assert trade.funding == pytest.approx(0.022)
    assert trade.gross_pnl - trade.costs - trade.borrow - trade.funding == pytest.approx(trade.net_pnl)
    for mark in result.risk_marks + result.ledger:
        assert (
            mark.cash + mark.collateral + mark.marked_pnl + mark.receivables - mark.liabilities
            == pytest.approx(mark.equity)
        )
        assert (
            mark.gross_equity - mark.costs - mark.funding - mark.borrow + mark.shortfall_writeoff
            == pytest.approx(mark.equity)
        )
    assert any(mark.collateral == 20 and mark.borrowed_notional == 20 for mark in result.risk_marks)


def test_margin_borrow_amount_includes_elapsed_weekend():
    class NarrowStop(Scripted):
        def compute(self, df):
            return super().compute(df).assign(stop_dist=5.0)

    source = market([entry, (*flat[:4], 2), flat], AssetClass.EQUITY)
    rules = INSTRUMENT_RULES["margin"].model_copy(
        update={"borrow_rate_annual": 0.365, "liquidation_fee_bps": 0}
    )
    result = run_leveraged(
        [source],
        NarrowStop(),
        config=CONFIG,
        multiplier=2,
        instrument_type="margin",
        rules=rules,
        costs=COSTS,
        capital=CAP,
        position_usd=20,
    )
    assert result.trades[0].borrow == pytest.approx(20 * 0.365 * 3 / 365)
    assert result.risk_marks[-1].equity == pytest.approx(100 - 0.06)


@pytest.mark.parametrize(
    ("start", "end", "days"),
    [("2025-01-02", "2025-01-06", 3), ("2025-01-16", "2025-01-21", 4)],
)
def test_planned_margin_carry_covers_scheduled_exit_open(start, end, days):
    class NarrowStop(Scripted):
        def compute(self, df):
            return super().compute(df).assign(stop_dist=5.0)

    source = market([entry, flat, flat], AssetClass.EQUITY)
    clock = expected_bar_starts(
        source.asset_class,
        source.timeframe,
        pd.Timestamp(start, tz="UTC"),
        pd.Timestamp(end, tz="UTC") + pd.Timedelta(days=1),
    )
    source = replace(source, bars=source.bars.assign(ts=clock))
    rules = INSTRUMENT_RULES["margin"]
    result = run_leveraged(
        [source],
        NarrowStop(),
        config=CONFIG,
        multiplier=2,
        instrument_type="margin",
        rules=rules,
        costs=COSTS,
        capital=CAP,
        position_usd=20,
        max_holding_bars=1,
    )
    planned = 40 * planned_carry_fraction(rules, 2, 1, source.asset_class, source.timeframe, clock[1], 1)
    assert result.trades, (result.rejections, result.audit)
    assert result.trades[0].exit_reason == "time_exit"
    assert result.fills[-1].at == clock[2]
    assert result.trades[0].borrow == pytest.approx(20 * 0.12 * days / 365)
    assert planned == pytest.approx(result.trades[0].borrow)


def test_margin_entry_rejected_when_scheduled_carry_consumes_reward():
    class ThinTarget(Scripted):
        def compute(self, df):
            return super().compute(df).assign(stop_dist=5.0, tp_dist=0.1)

    # Ten US sessions include a holiday closure. The $0.04 gross target on
    # $40 notional is smaller than the scheduled borrow on the $20 debt.
    source = market([entry] + [(100, 100.05, 99, 100, 0)] * 11, AssetClass.EQUITY)
    clock = expected_bar_starts(
        source.asset_class,
        source.timeframe,
        pd.Timestamp("2025-01-13", tz="UTC"),
        pd.Timestamp("2025-02-05", tz="UTC"),
    )[: len(source.bars)]
    source = replace(source, bars=source.bars.assign(ts=clock))
    options = dict(config=CONFIG, costs=COSTS, capital=CAP, position_usd=20, max_holding_bars=10)
    baseline = run_leveraged([source], ThinTarget(), **options)
    assert baseline.trades[0].exit_reason == "time_exit"
    assert (
        40
        * planned_carry_fraction(
            INSTRUMENT_RULES["margin"], 2, 1, source.asset_class, source.timeframe, clock[1], 10
        )
        > 0.04
    )

    financed = run_leveraged([source], ThinTarget(), multiplier=2, instrument_type="margin", **options)
    assert not financed.fills
    assert financed.rejections == {"edge_consumed_by_scheduled_carry": 1}


def test_margin_stop_budget_records_planned_carry_and_keeps_charged_borrow():
    class NarrowStop(Scripted):
        def compute(self, df):
            return super().compute(df).assign(stop_dist=5.0)

    source = market([entry, flat, flat], AssetClass.EQUITY)
    result = run_leveraged(
        [source],
        NarrowStop(),
        config=CONFIG,
        multiplier=2,
        instrument_type="margin",
        costs=COSTS,
        capital=CAP,
        risk_pct=2,
        max_holding_bars=1,
    )
    trade = result.trades[0]
    notional = result.fills[0].shares * 100
    borrow_rate = 0.12 * 3 / 365 / 2
    assert notional == pytest.approx(2 / (0.05 + borrow_rate))
    assert trade.initial_risk == pytest.approx(2)
    assert trade.borrow == pytest.approx(notional * borrow_rate)


def test_margin_liquidation_buffer_includes_scheduled_carry_at_entry():
    class NearBuffer(Scripted):
        def compute(self, df):
            return super().compute(df).assign(stop_dist=9.85)

    result = run_leveraged(
        [market([entry, flat, flat], AssetClass.EQUITY)],
        NearBuffer(),
        config=CONFIG,
        multiplier=2,
        instrument_type="margin",
        costs=COSTS,
        capital=CAP,
        position_usd=20,
        max_holding_bars=10,
    )
    # With entry-only financing the minimum stop is about $90.10. The
    # scheduled carry moves that minimum above the proposed $90.15 stop.
    assert not result.fills
    assert result.rejections == {"stop_beyond_liquidation_buffer": 1}


def test_daily_reset_known_answer_and_drag():
    rows = [(100, 110, 100, 110, 0), (110, 110, 99, 99, 0)]
    source = market(rows, AssetClass.ETF)
    rules = INSTRUMENT_RULES["leveraged_etf"]
    free_rules = rules.model_copy(update={"etf_expense_ratio": 0, "etf_financing_drag_annual": 0})
    assert daily_reset_etf(source, 2, free_rules).bars.close.tolist() == pytest.approx([120, 96])
    drag = (rules.etf_expense_ratio + rules.etf_financing_drag_annual) / 252
    assert daily_reset_etf(source, 2, rules).bars.close.iloc[-1] == pytest.approx(
        100 * (1.2 - drag) * (0.8 - drag)
    )
    etf = run_leveraged([source], Scripted(), config=CONFIG, multiplier=2, instrument_type="leveraged_etf")
    assert etf.liquidation_count == 0


def test_one_x_result_serializes_identically_to_audited_engine():
    source = market([entry, flat, (100, 125, 85, 101, 0)])
    options = dict(costs=COSTS, capital=CAP, position_usd=20)
    plain = run_backtest([source], Scripted(), **options)
    lever = run_leveraged(
        [source], Scripted(), config=CONFIG, instrument_type="perp", multiplier=1, **options
    )
    assert asdict(plain) == asdict(lever)
    assert json.dumps(asdict(plain), default=str).encode() == json.dumps(asdict(lever), default=str).encode()


def test_leveraged_replay_is_causal_at_unfinished_bar_cutoff():
    rows = [entry, flat, (102, 1010, 1, 200, 1), flat]
    source = market(rows)
    cutoff = source.bars.ts.iloc[2] + pd.Timedelta(minutes=15)
    prefix = source.bars.iloc[:3].astype({name: float for name in ("high", "low", "close", "signal")})
    prefix.loc[2, ["high", "low", "close", "signal", "volume"]] = float("nan")
    opts = dict(config=CONFIG, instrument_type="perp", multiplier=2, costs=COSTS, rules=PERP)
    result = run_leveraged([source], Scripted(), as_of=cutoff, **opts)
    truncated = run_leveraged([replace(source, bars=prefix)], Scripted(), as_of=cutoff, **opts)
    full = run_leveraged([source], Scripted(), **opts)
    assert result == truncated
    assert result.fills == [f for f in full.fills if f.at < cutoff]
    assert result.risk_marks == [r for r in full.risk_marks if r.at < cutoff]


def test_stop_buffer_and_leverage_limits_fail_closed():
    assert replay([entry, flat], multiplier=10).rejections["stop_beyond_liquidation_buffer"] == 1
    with pytest.raises(ValidationError):
        LeverageConfig(live_leverage_allowed=True)
    with pytest.raises(ValidationError, match="explicitly"):
        LeverageConfig(max_simulated_leverage=2)
    assert not LeverageConfig().leverage_simulation_enabled
    with pytest.raises(ValueError, match="limits"):
        replay([entry, flat], config=LeverageConfig())
    with pytest.raises(ValueError, match="limits"):
        replay([entry, flat], config=CONFIG.model_copy(update={"max_simulated_leverage": 2}), multiplier=3)
    with pytest.raises(ValueError, match="limits"):
        run_leveraged(
            [market([entry, flat], AssetClass.EQUITY)],
            Scripted(),
            config=CONFIG,
            instrument_type="margin",
            multiplier=3,
        )


def test_leverage_gate_rejects_thin_or_worse_ruin():
    choice = ResearchChoice(20, 2)
    one = {
        "trade_count": 40,
        "insufficient_sample": False,
        "calmar": 1,
        "sortino": 1,
        "resampled_ruin_fraction": 0.01,
    }
    assert leverage_gate(choice, one, one, None)["verdict"] == REJECT_LEVERAGE
    result = leverage_gate(choice, one | {"resampled_ruin_fraction": 0.02}, one, [0.02, 0.05])
    assert result["verdict"] == REJECT_LEVERAGE
    assert "resampled_ruin_fraction worsened" in result["failed_gates"]
    assert leverage_gate(choice, one | {"trade_count": 10}, one, [0.02, 0.05])["verdict"] == REJECT_LEVERAGE


def test_nested_profiles_include_full_aggressive_grid_and_no_pass():
    grids = [
        set(configuration_grid(POSITIONS, profile, PERP, CONFIG, 100))
        for profile in (CONFIG.conservative, CONFIG.balanced, CONFIG.aggressive)
    ]
    assert grids[0] < grids[1] < grids[2]
    assert ResearchChoice(100, 10) in grids[2]
    result = optimize_leverage(
        [market([flat] * 25)],
        Scripted(),
        config=CONFIG,
        profiles=("aggressive",),
        instrument_types=("perp",),
        positions=(100,),
        max_holding_bars=2,
    )
    row = result["instruments"]["perp"]["profiles"]["aggressive"]
    assert row["status"] == "NO CONFIGURATION PASSES"
    assert row["selection_rejections"]["insufficient closed trades"] == 10
    assert [r["funding_bps_per_interval"] for r in row["funding_sensitivity"]] == list(FUNDING_SCENARIOS)


def test_ruin_resampling_seed_and_explicit_horizon():
    source = market([entry, flat, (20, 102, 19, 100, 0)] * 18)
    config = CONFIG.model_copy(
        update={"ruin_horizon_bars": 12, "bootstrap_samples": 15, "bootstrap_block_bars": 3}
    )
    args = dict(
        config=config,
        seed=72,
        instrument_type="perp",
        multiplier=2,
        rules=PERP,
        costs=COSTS,
        capital=CAP,
        position_usd=100,
    )
    first = ruin_bootstrap([source], Scripted(), **args)
    assert first == ruin_bootstrap([source], Scripted(), **args)
    assert first["source_bars"] == 54
    assert first["samples"] == 15 and first["horizon_bars"] == 12
    assert 0 < first["resampled_ruin_fraction"] <= 1
    assert first["terminal_pnl_cvar_05_usd"] is not None


def test_train_selection_frozen_against_validation_and_test_changes():
    source = market([entry, (100, 125, 99, 100, 0), flat] * 55)
    changed = source.bars.copy()
    changed.loc[100:, "high"] = 102
    changed.loc[100:, "low"] = 85
    config = CONFIG.model_copy(
        update={
            "ruin_horizon_bars": 8,
            "bootstrap_block_bars": 3,
            "bootstrap_samples": 8,
            "max_simulated_leverage": 2,
        }
    )
    options = dict(
        config=config,
        capital=CAP,
        profiles=("aggressive",),
        instrument_types=("perp",),
        positions=(10,),
        costs=COSTS,
        min_trades=2,
        max_holding_bars=2,
    )
    profiles = []
    for candidate in (source, replace(source, bars=changed)):
        report = optimize_leverage([candidate], Scripted(), **options)
        profiles.append(report["instruments"]["perp"]["profiles"]["aggressive"])
    first, second = profiles
    assert first["train_selection"] is not None
    assert first["train_selection"] == second["train_selection"]
    assert first["train_grid"] == second["train_grid"]
    assert first["test"]["selected"]["net_return"] != second["test"]["selected"]["net_return"]
    assert first["test"]["one_x"]["trade_count"] >= 2
    assert first["test"]["paired_terminal_return_difference_ci"] is not None


def test_synthetic_anomaly_candidate_replays_all_charges_and_reports_thin():
    source = market([flat] * 10)
    at = source.bars.ts.iloc[1]
    report = {
        "hypotheses": [
            {
                "verdict": "candidate evidence",
                "detector": "synthetic",
                "symbol": "TEST",
                "timeframe": Timeframe.H1,
                "horizon": 7,
                "direction": "continuation_up",
                "short_research_only": False,
                "holdout_boundary": at,
                "independent_outcomes": [{"entry_at": at, "event": {"known_at": at}}],
            }
        ]
    }
    rules = PERP.model_copy(update={"funding_bps": 10, "taker_fee_bps": 10})
    result = anomaly_profitability(
        report,
        [source],
        Scripted(),
        config=CONFIG,
        min_trades=30,
        selected=[("perp", ResearchChoice(20, 2), CAP, rules)],
        costs=COSTS,
    )
    assert result["status"] == "insufficient sample"
    metrics = result["results"][0]["metrics"]
    assert metrics["trade_count"] == 1
    assert metrics["net_profit_usd"] == pytest.approx(-0.12)
    assert metrics["funding_drag_usd"] == pytest.approx(0.04)


def test_no_cash_reserve_allows_requested_100_collateral_at_10x_when_feasible():
    class TightStop(Scripted):
        def compute(self, df):
            return super().compute(df).assign(stop_dist=1.0, tp_dist=2.0)

    result = run_leveraged(
        [market([entry, (100, 100.5, 99.5, 100, 0)])],
        TightStop(),
        config=CONFIG,
        instrument_type="perp",
        multiplier=10,
        rules=PERP,
        capital=CAP,
        costs=COSTS,
        position_usd=100,
    )
    assert result.fills[0].shares == pytest.approx(10)
    assert result.risk_marks[-1].collateral == pytest.approx(100)
    assert result.risk_marks[-1].borrowed_notional == pytest.approx(900)


def test_missing_effective_funding_mark_fails_closed():
    source = market([entry, flat, *([flat] * 9)])
    source.bars = source.bars.drop(index=range(2, 10))
    with pytest.raises(ValueError, match="missing effective funding mark"):
        run_leveraged(
            [source],
            Scripted(),
            config=CONFIG,
            instrument_type="perp",
            multiplier=2,
            costs=COSTS,
        )


def test_negative_funding_is_carried_as_receivable_until_position_closes():
    rules = PERP.model_copy(update={"funding_bps": -10})
    result = replay([entry, *([flat] * 9)], rules=rules, position_usd=20, max_holding_bars=8)
    assert any(
        mark.liabilities == 0 and mark.receivables == pytest.approx(0.04) for mark in result.risk_marks
    )
    assert result.risk_marks[-1].receivables == 0
    assert result.risk_marks[-1].cash == pytest.approx(100.04)


def test_funding_cutoff_at_close_excludes_next_open_gap_from_close_ledger():
    rows = [entry, *([flat] * 7), (25, 110, 24, 100, 0), flat]
    rules = PERP.model_copy(update={"funding_bps": 5})
    source = market(rows)
    cutoff = source.bars.ts.iloc[8]
    through_close = replay(rows, rules=rules, position_usd=20, as_of=cutoff)
    full = replay(rows, rules=rules, position_usd=20)
    assert through_close.ledger == [row for row in full.ledger if row.at <= cutoff]
    assert through_close.ledger[-1].equity == pytest.approx(99.98)
    assert through_close.liquidation_count == 0
    assert full.trades[0].exit_reason == "liquidation_gap"
