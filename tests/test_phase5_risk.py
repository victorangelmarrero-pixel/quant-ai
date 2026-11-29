"""SYNTHETIC risk controls, persistence and decision invariants."""

import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from math import nan

import duckdb
import pandas as pd
import pytest

from quant_ai.anomaly.base import QualityGate
from quant_ai.backtest.costs import CostModel
from quant_ai.config import LeverageConfig, PortfolioConfig
from quant_ai.data.models import AssetClass, Timeframe
from quant_ai.indicators import corwin_schultz_spread
from quant_ai.modes import TradingMode
from quant_ai.risk import EvidenceStatus, OrderProposal, PortfolioState, PositionExposure, RiskEngine, Style
from quant_ai.risk.storage import RiskJournal, engage

NOW = datetime(2026, 11, 26, 12, tzinfo=UTC)
FLAT = PortfolioState(
    account_id="test",
    session_id="test",
    version=0,
    as_of=NOW,
    equity=100,
    cash=100,
    peak_equity=100,
    starting_equity=100,
    day_start_equity=100,
)
GOOD = OrderProposal(
    symbol="BTC/USD",
    asset_class=AssetClass.CRYPTO,
    timeframe=Timeframe.H1,
    strategy_id="test",
    style=Style.DAY,
    side=1,
    collateral_usd=15,
    leverage=1,
    entry_ref=100,
    stop=95,
    target=120,
    data_as_of=NOW - timedelta(hours=1),
    spread_proxy_bps=5,
    spread_baseline_bps=5,
    dollar_volume=10_000,
    quality_gate=QualityGate(ok=True, quality=1),
    sample_size=150,
    conflicts=0,
    assumed_edge_bps=200,
    idempotency_key="one",
    cluster="crypto",
)


@pytest.mark.parametrize(
    ("update", "reason"),
    [
        ({"data_as_of": NOW - timedelta(hours=4)}, "stale_or_incomplete_data"),
        ({"data_as_of": NOW - timedelta(minutes=30)}, "stale_or_incomplete_data"),
        ({"data_as_of": NOW}, "stale_or_incomplete_data"),
        ({"quality_gate": QualityGate(ok=False, quality=0, reasons=("stale",))}, "quality_gate_failed"),
        ({"spread_proxy_bps": 35}, "abnormal_spread_proxy"),
        ({"spread_proxy_bps": 125, "spread_baseline_bps": 130}, "abnormal_spread_proxy"),
        ({"dollar_volume": 999}, "insufficient_liquidity"),
        ({"sample_size": 29}, "insufficient_sample"),
        ({"evidence_status": EvidenceStatus.VALIDATED, "evidence_trades": 29}, "insufficient_sample"),
        ({"conflicts": 3}, "conflicting_evidence"),
        ({"higher_timeframe_trend": -1}, "opposite_higher_timeframe"),
        ({"assumed_edge_bps": 0}, "unvalidated_edge"),
        ({"assumed_edge_bps": 10}, "edge_consumed_by_costs"),
        ({"instrument": "perp"}, "leverage_simulation_off"),
        ({"side": -1}, "shorts_not_supported_for_instrument_model"),
        ({"stop": 100}, "invalid_bracket"),
        ({"spread_proxy_bps": nan}, "invalid_input_or_state"),
        ({"dollar_volume": None}, "invalid_input_or_state"),
    ],
)
def test_each_order_gate(update, reason):
    decision = RiskEngine(None).decide(GOOD.model_copy(update=update), FLAT, at=NOW)
    assert decision.status == "rejected"
    assert reason in decision.reasons
    assert decision.collateral_usd == 0


def test_spread_known_value_and_causality():
    high = pd.Series([101.0, 101.0, 103.0])
    low = pd.Series([99.0, 99.0, 102.0])
    spread = corwin_schultz_spread(high, low)
    assert pd.isna(spread.iloc[0])
    assert spread.iloc[1] == pytest.approx(2 * (101 - 99) / (101 + 99))
    pd.testing.assert_series_equal(spread.iloc[:2], corwin_schultz_spread(high.iloc[:2], low.iloc[:2]))
    assert pd.isna(spread.iloc[2])


@pytest.mark.parametrize("mode", [TradingMode.READ_ONLY, TradingMode.ASSISTED_LIVE])
def test_only_research_and_paper_modes(mode):
    assert RiskEngine(None, mode=mode).decide(GOOD, FLAT, at=NOW).reasons == ("mode_unavailable",)
    paper = RiskEngine(None, mode=TradingMode.PAPER).decide(GOOD, FLAT, at=NOW)
    assert paper.status == "approved" and paper.label == "HYPOTHETICAL"


def test_rejects_unknown_profile_invalid_account_and_exceptions(monkeypatch):
    config = PortfolioConfig().model_copy(update={"profile": "unknown"})
    assert RiskEngine(None, config=config).decide(GOOD, FLAT, at=NOW).status == "rejected"
    engine = RiskEngine(None)
    for state, at in ((FLAT.model_copy(update={"cash": 99}), NOW), (FLAT, NOW.replace(tzinfo=None))):
        assert engine.decide(GOOD, state, at=at).reasons == ("invalid_input_or_state",)
    monkeypatch.setattr(engine, "_check", lambda *a, **kw: 1 / 0)
    assert engine.decide(GOOD, FLAT, at=NOW).reasons == ("risk_check_error",)


@pytest.mark.parametrize(
    ("limit", "reason", "equity", "day", "peak", "initial"),
    [
        ("daily_loss", "daily_loss_limit", 80, 100, 100, 100),
        ("drawdown", "drawdown_halt", 50, 50, 100, 100),
        ("total_loss", "total_loss_limit", 25, 25, 25, 25),
    ],
)
def test_loss_limits_latch_and_persist(tmp_path, limit, reason, equity, day, peak, initial):
    base = PortfolioConfig()
    if limit == "total_loss":
        initial, peak = 100, 100
    state = PortfolioState(
        account_id="test",
        session_id="test",
        version=0,
        as_of=NOW,
        equity=equity,
        cash=equity,
        peak_equity=peak,
        day_start_equity=day,
        starting_equity=initial,
        realised_pnl_today=equity - day,
    )
    result = RiskEngine(tmp_path, config=base).decide(GOOD, state, at=NOW)
    assert result.reasons[0] == "kill_switch_engaged"
    assert reason in result.reasons
    later = RiskEngine(tmp_path, config=base).decide(GOOD, FLAT, at=NOW)
    assert later.reasons == ("kill_switch_engaged",)


def position(notional, *, symbol="ETH/USD", cluster="crypto", side=1):
    return PositionExposure(
        symbol=symbol, cluster=cluster, notional=notional, collateral=10, marked_value=10, side=side
    )


def account(*positions, trades=1):
    return FLAT.model_copy(
        update={
            "positions": positions,
            "cash": 100 - 10 * len(positions),
            "trades_today": trades,
            "total_trades": max(trades, len(positions)),
        }
    )


@pytest.mark.parametrize(
    ("updates", "existing", "reason"),
    [
        ({"allocation": 0.1}, (), "max_position"),
        ({"asset_exposure": 0.3}, (position(25, symbol="BTC/USD"),), "asset_exposure"),
        ({"cluster_exposure": 0.3}, (position(25),), "cluster_exposure"),
        ({"gross_exposure": 0.28}, (position(25),), "gross_exposure"),
        ({"net_exposure": 0.28}, (position(25),), "net_exposure"),
        ({"trade_risk": 0.002}, (), "per_trade_risk"),
        ({"reserve": 0.95}, (), "cash_reserve"),
    ],
)
def test_exposure_caps_only_reduce(updates, existing, reason):
    base = PortfolioConfig(profile="conservative")
    varied = base.conservative.model_dump() | updates
    config = PortfolioConfig(profile="conservative", conservative=varied)
    engine = RiskEngine(None, config=config)
    order = GOOD.model_copy(update={"stop": 98})
    result = engine.decide(order, account(*existing, trades=len(existing)), at=NOW)
    assert result.status == "reduced"
    assert reason in result.reasons
    assert 0 < result.collateral_usd < order.collateral_usd
    assert result.leverage <= order.leverage


def test_daily_frequency_and_position_count():
    config = PortfolioConfig(profile="conservative")
    decision = RiskEngine(None, config=config).decide(GOOD, account(trades=3), at=NOW)
    assert decision.reasons == ("max_trades_per_day",)
    state = account(*(position(5, symbol=str(i)) for i in range(4)), trades=0)
    assert "max_open_positions" in RiskEngine(None, config=config).decide(GOOD, state, at=NOW).reasons


def test_participation_and_leverage_caps_and_liquidation():
    result = RiskEngine(None).decide(GOOD.model_copy(update={"dollar_volume": 1000}), FLAT, at=NOW)
    assert result.status == "reduced"
    assert result.collateral_usd == 10
    assert result.reasons[0] == "participation_cap"

    leverage = LeverageConfig(leverage_simulation_enabled=True, max_simulated_leverage=10)
    order = GOOD.model_copy(update={"instrument": "perp", "leverage": 8})
    engine = RiskEngine(None, config=PortfolioConfig(profile="conservative"), leverage=leverage)
    decision = engine.decide(order, FLAT, at=NOW)
    assert decision.leverage == 2 and "leverage_cap" in decision.reasons

    margin = order.model_copy(
        update={
            "asset_class": AssetClass.EQUITY,
            "symbol": "SPY",
            "instrument": "margin",
            "data_as_of": NOW.replace(day=25, hour=20, minute=30),
        }
    )
    decision = RiskEngine(None, leverage=leverage).decide(margin, FLAT, at=NOW)
    assert decision.leverage == 2 and "leverage_cap" in decision.reasons

    tight = order.model_copy(update={"leverage": 10})
    result = RiskEngine(None, leverage=leverage).decide(tight, FLAT, at=NOW)
    assert "stop_to_liquidation_buffer" in result.reasons


def test_duplicate_both_keys_and_append_only(tmp_path):
    engine = RiskEngine(tmp_path)
    assert engine.decide(GOOD, FLAT, at=NOW).status == "approved"
    assert (
        "duplicate_order"
        in engine.decide(
            GOOD.model_copy(
                update={
                    "idempotency_key": "two",
                    "collateral_usd": 5,
                }
            ),
            FLAT,
            at=NOW,
        ).reasons
    )
    assert (
        "duplicate_order"
        in RiskEngine(tmp_path)
        .decide(
            GOOD.model_copy(
                update={
                    "data_as_of": NOW,
                }
            ),
            FLAT.model_copy(update={"version": 1, "as_of": NOW + timedelta(hours=1)}),
            at=NOW + timedelta(hours=1),
        )
        .reasons
    )
    with duckdb.connect(str(tmp_path / "risk.duckdb"), read_only=True) as connection:
        rows = connection.execute(
            "SELECT inputs_hash, decision FROM risk_decisions ORDER BY rowid"
        ).fetchall()
    assert len(rows) == 3 and all(len(row[0]) == 64 for row in rows)
    assert [json.loads(row[1])["status"] for row in rows] == ["approved", "rejected", "rejected"]


def test_concurrent_retry_reserves_a_single_decision(tmp_path):
    engines = [RiskEngine(tmp_path), RiskEngine(tmp_path)]
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda engine: engine.decide(GOOD, FLAT, at=NOW), engines))
    assert sorted(result.status for result in results) == ["approved", "rejected"]


def test_kill_switch_rollback_and_only_cli_reset(tmp_path):
    engine = RiskEngine(tmp_path)
    with pytest.raises(RuntimeError), RiskJournal(tmp_path).transaction() as connection:
        engage(connection, "interrupted")
        raise RuntimeError("simulated transaction interruption")
    assert engine.decide(GOOD, FLAT, at=NOW).status == "approved"
    with pytest.raises(AttributeError):
        engine.config = PortfolioConfig()
    with pytest.raises(ValueError):
        engine.config.aggressive.daily_loss = 1
    assert not hasattr(engine, "reset") and not hasattr(engine, "reset_kill_switch")
    cli = [sys.executable, "-m", "quant_ai.risk", "kill-switch"]
    env = os.environ | {"QUANT_AI_DATA_DIR": str(tmp_path)}
    assert "engaged" in subprocess.check_output([*cli, "engage"], text=True, env=env)
    result = subprocess.run([*cli, "reset", "--confirm", "wrong"], capture_output=True, env=env, check=False)
    assert result.returncode
    assert engine.decide(GOOD, FLAT, at=NOW).reasons == ("kill_switch_engaged",)
    assert "clear" in subprocess.check_output(
        [*cli, "reset", "--confirm", "RESET-RISK-KILL-SWITCH"], text=True, env=env
    )
    assert "duplicate_order" in engine.decide(GOOD, FLAT, at=NOW).reasons


def test_broken_journal_rejects(tmp_path):
    (tmp_path / "risk.duckdb").write_text("corrupt")
    assert RiskEngine(tmp_path).decide(GOOD, FLAT, at=NOW).reasons == ("risk_journal_unavailable",)


def test_profiles_nest_and_aggressive_is_the_research_default():
    cfg = PortfolioConfig()
    assert cfg.limits is cfg.aggressive
    assert [cfg.conservative.trade_risk, cfg.balanced.trade_risk, cfg.aggressive.trade_risk] == [
        0.01,
        0.025,
        0.10,
    ]
    assert [cfg.conservative.drawdown, cfg.balanced.drawdown, cfg.aggressive.drawdown] == [0.15, 0.30, 0.50]
    with pytest.raises(ValueError, match="nested"):
        PortfolioConfig(conservative=cfg.conservative.model_dump() | {"drawdown": 0.5})
    requested = GOOD.model_copy(update={"collateral_usd": 100, "stop": 98})
    amounts = [
        RiskEngine(None, config=PortfolioConfig(profile=name)).decide(requested, FLAT, at=NOW).collateral_usd
        for name in ("conservative", "balanced", "aggressive")
    ]
    assert amounts[0] < amounts[1] < amounts[2]
    assert CostModel().crypto.half_spread_bps == 15


@pytest.mark.parametrize(("requested", "filled"), [(1, True), (1 - 1e-8, False)])
def test_fractional_minimum_accepts_only_dollar_roundoff(requested, filled):
    price = 20.05
    order = GOOD.model_copy(
        update={
            "entry_ref": price,
            "stop": 19,
            "target": 24,
            "collateral_usd": (requested / price) * price,
        }
    )
    assert (RiskEngine(None).decide(order, FLAT, at=NOW).status != "rejected") is filled
