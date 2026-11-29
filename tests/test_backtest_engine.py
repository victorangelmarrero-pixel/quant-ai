"""SYNTHETIC, hand-computed checks for the simulation contract."""

import pandas as pd
import pytest

from quant_ai.backtest.costs import AssetCosts, CostModel
from quant_ai.backtest.engine import SPLIT_ADJUSTED, MarketSeries, run_backtest
from quant_ai.config import CapitalConfig
from quant_ai.data.models import AssetClass, Timeframe


class Scripted:
    name = "scripted"
    warmup_bars = 1
    entry_indicators = ()

    def compute(self, df):
        return df.assign(
            atr=1.0,
            long_entry=df["signal"] == 1,
            short_entry=df["signal"] == -1,
            exit_long=df["signal"] == 2,
            stop_dist=10.0,
            tp_dist=20.0,
        )


def market(rows, asset=AssetClass.CRYPTO, symbol="TEST"):
    ts = (
        pd.date_range("2025-01-02", periods=len(rows), freq="h", tz="UTC")
        if asset == AssetClass.CRYPTO
        else pd.date_range("2025-01-02 14:30", periods=len(rows), freq="B", tz="UTC")
    )
    df = pd.DataFrame(rows, columns=["open", "high", "low", "close", "signal"])
    df = df.assign(ts=ts, volume=10_000.0, dividend=float("nan"), split_ratio=float("nan"))
    return MarketSeries(
        symbol,
        asset,
        Timeframe.H1 if asset == AssetClass.CRYPTO else Timeframe.D1,
        df,
        price_basis=SPLIT_ADJUSTED,
    )


flat = (100, 101, 99, 100, 0)
entry = (*flat[:4], 1)
free = AssetCosts(half_spread_bps=0, slippage_bps=0, participation_cap=1)


def simulate(rows, *, cost=free, **kwargs):
    return run_backtest([market(rows)], Scripted(), costs=CostModel(crypto=cost), **kwargs)


def test_next_open_costs_and_ledger():
    # $20 at a raw $100 buys 0.2 shares. 50+50 bps => buy $101, sell $118.80.
    # Gross $4, spread/slip $0.44 and two $0.10 commissions => net $3.36.
    costs = AssetCosts(half_spread_bps=50, slippage_bps=50, commission_usd=0.1)
    result = simulate([entry, (100, 125, 99, 110, 0)], cost=costs, position_usd=20)
    buy, sell = result.fills
    assert buy.at == result.ledger[0].at
    assert buy.price == pytest.approx(101)
    assert sell.price == pytest.approx(118.80)
    trade = result.trades[0]
    assert trade.gross_pnl == pytest.approx(4)
    assert trade.costs == pytest.approx(0.64)
    assert trade.net_pnl == pytest.approx(3.36)
    assert result.ledger[-1].equity == pytest.approx(103.36)
    for row in result.ledger:
        assert row.cash + row.market_value == pytest.approx(row.equity)
        assert row.gross_equity - row.costs == pytest.approx(row.equity)


@pytest.mark.parametrize(
    ("bar", "price", "reason"),
    [
        ((85, 100, 80, 90, 0), 85, "stop_gap"),
        ((130, 135, 125, 131, 0), 120, "target_gap"),
        ((100, 125, 85, 101, 0), 90, "stop"),
        ((100, 125, 99, 110, 0), 120, "target"),
    ],
)
def test_absolute_brackets(bar, price, reason):
    result = simulate([entry, flat, bar])
    assert result.fills[-1].raw_price == price
    assert result.trades[0].exit_reason == reason


@pytest.mark.parametrize(("predicate", "reason"), [(2, "strategy_exit"), (0, "time_exit")])
def test_close_exit_waits_until_open(predicate, reason):
    result = simulate([entry, (*flat[:4], predicate), (106, 110, 100, 101, 0)], max_holding_bars=1)
    assert result.fills[-1].raw_price == 106
    assert result.trades[0].exit_reason == reason
    assert result.trades[0].holding_bars == 1


def test_flat_by_session_close_uses_same_session_close_when_exit_open_is_missing():
    bars = market([entry, (100, 105, 99, 104, 0), (106, 109, 105, 108, 0)]).bars
    bars["ts"] = pd.DatetimeIndex(
        ["2025-01-02 13:30", "2025-01-02 14:30", "2025-01-03 09:30"], tz="America/New_York"
    ).tz_convert("UTC")
    source = MarketSeries("TEST", AssetClass.EQUITY, Timeframe.H1, bars, price_basis=SPLIT_ADJUSTED)
    session_end = pd.Timestamp("2025-01-02 16:00", tz="America/New_York")
    cost = AssetCosts(half_spread_bps=50, slippage_bps=50, commission_usd=0.1)
    options = dict(max_holding_bars=1, position_usd=20, costs=CostModel(equity=cost))

    legacy = run_backtest([source], Scripted(), **options)
    assert legacy.trades[0].exit_at == bars.ts.iloc[-1]
    assert legacy.trades[0].exit_reason == "time_exit"

    options["flat_by_session_close"] = True
    before_close = run_backtest([source], Scripted(), as_of=session_end - pd.Timedelta(minutes=1), **options)
    assert [fill.side for fill in before_close.fills] == ["buy"]
    result = run_backtest([source], Scripted(), **options)
    at_close = run_backtest([source], Scripted(), as_of=session_end, **options)
    assert result.fills == at_close.fills
    assert result.trades == at_close.trades
    buy, sell = result.fills
    assert buy.at == bars.ts.iloc[1]
    assert sell.at == result.trades[0].exit_at == session_end
    assert sell.phase == "close"
    assert sell.raw_price == 104
    assert sell.price == pytest.approx(102.96)
    assert sell.fee == pytest.approx(0.1)
    assert result.trades[0].exit_reason == "time_exit_session_forced"
    assert at_close.ledger[-1].at == session_end
    assert at_close.ledger[-1].market_value == 0
    assert at_close.ledger[-1].equity == pytest.approx(100.192)
    assert at_close.bar_coverage == pytest.approx(2 / 3)
    assert not at_close.pending_orders


@pytest.mark.parametrize("missing_exit_open", [False, True])
def test_flat_by_session_close_preserves_available_scheduled_open(missing_exit_open):
    bars = market([entry, (100, 103, 99, 102, 0), (103, 105, 102, 104, 0), (104, 107, 103, 106, 0)]).bars
    bars["ts"] = pd.date_range("2025-01-02 12:30", periods=4, freq="h", tz="America/New_York").tz_convert(
        "UTC"
    )
    scheduled_open = bars.ts.iloc[2]
    if missing_exit_open:
        bars = bars.drop(index=2)
    source = MarketSeries("TEST", AssetClass.EQUITY, Timeframe.H1, bars, price_basis=SPLIT_ADJUSTED)
    result = run_backtest(
        [source],
        Scripted(),
        flat_by_session_close=True,
        max_holding_bars=1,
        costs=CostModel(equity=free),
    )
    sell = result.fills[-1]
    if missing_exit_open:
        assert sell.at == pd.Timestamp("2025-01-02 16:00", tz="America/New_York")
        assert sell.raw_price == 106
        assert sell.reason == "time_exit_session_forced"
    else:
        assert sell.at == scheduled_open
        assert sell.raw_price == 103
        assert sell.reason == "time_exit"


@pytest.mark.parametrize("missing_final_bar", [False, True])
def test_flat_by_session_close_uses_nyse_early_close(missing_final_bar):
    bars = market([entry, (100, 105, 99, 104, 0), (104, 108, 103, 107, 0)]).bars
    bars["ts"] = pd.DatetimeIndex(
        ["2025-11-28 10:30", "2025-11-28 11:30", "2025-11-28 12:30"], tz="America/New_York"
    ).tz_convert("UTC")
    if missing_final_bar:
        bars = bars.iloc[:-1]
    source = MarketSeries("TEST", AssetClass.EQUITY, Timeframe.H1, bars, price_basis=SPLIT_ADJUSTED)
    session_end = pd.Timestamp("2025-11-28 13:00", tz="America/New_York")
    result = run_backtest(
        [source], Scripted(), as_of=session_end, flat_by_session_close=True, costs=CostModel(equity=free)
    )
    trade = result.trades[0]
    assert trade.exit_at == session_end
    assert trade.holding_bars == (1 if missing_final_bar else 2)
    assert trade.exit_reason == "time_exit_session_forced"
    assert result.fills[-1].raw_price == (104 if missing_final_bar else 107)


def test_flat_by_session_close_is_ignored_for_crypto():
    rows = [entry, flat, flat]
    assert simulate(rows, max_holding_bars=1, flat_by_session_close=True) == simulate(
        rows, max_holding_bars=1
    )


def test_reserve_and_adversarial_sizing():
    capital = CapitalConfig(max_position_pct_of_equity=100, min_cash_reserve_pct=70)
    result = simulate([entry, flat], capital=capital, position_usd=1e200)
    assert result.fills[0].shares == pytest.approx(0.30)
    assert result.ledger[-1].cash == pytest.approx(70)


def test_open_beyond_bracket_and_short_candidate():
    result = simulate([entry, (120, 125, 100, 120, -1), flat])
    assert result.rejections == {"gap_invalidated": 1, "short_not_supported": 1}
    assert not result.fills


def test_fractional_minimum_and_whole_shares():
    assert simulate([entry, flat], position_usd=5).fills[0].shares == pytest.approx(0.05)
    whole = CapitalConfig(fractional_assumed=False, max_position_pct_of_equity=100, starting_capital_usd=500)
    assert simulate([entry, flat], position_usd=150, capital=whole).fills[0].shares == 1
    result = simulate([entry, flat], position_usd=15, capital=whole)
    assert result.rejections == {"min_order": 1}
    assert simulate([entry, flat], position_usd=0.9).rejections == {"min_order": 1}
    crypto = CapitalConfig(crypto_min_notional_usd=6)
    assert simulate([entry, flat], capital=crypto, position_usd=5).rejections == {"min_order": 1}


def test_reserve_rejects_and_risk_based_sizing():
    assert simulate([entry, flat], capital=CapitalConfig(min_cash_reserve_pct=100)).rejections == {
        "reserve": 1
    }
    result = simulate([entry, flat], risk_pct=1)
    # $100 x 1% = $1 initial risk at a $10 stop distance, or 0.1 shares.
    assert result.fills[0].shares == pytest.approx(0.1)


def test_participation_uses_known_dollar_volume_only():
    series = market([entry, flat])
    series.bars["volume"] = [2.0, 0.0]
    cost = AssetCosts(half_spread_bps=0, slippage_bps=0, participation_cap=0.01)
    # $200 of lagged volume at a 1% cap = $2. The fill bar's zero volume is unavailable.
    reduced = run_backtest([series], Scripted(), costs=CostModel(crypto=cost))
    assert reduced.fills[0].shares == pytest.approx(0.02)
    assert reduced.fills[0].reason == "participation_reduced"
    strict = cost.model_copy(update={"participation_policy": "reject"})
    assert run_backtest([series], Scripted(), costs=CostModel(crypto=strict)).rejections == {
        "participation": 1
    }


def test_edge_consumed_by_costs():
    # $0.60 round trip on $5 costs 12%, more than a quarter of the 20% reward.
    cost = AssetCosts(half_spread_bps=0, slippage_bps=0, commission_usd=0.30)
    assert simulate([entry, flat], position_usd=5, cost=cost).rejections == {"edge_consumed_by_costs": 1}


def test_fee_cash_reserved_even_when_gap_exit_yields_less_than_commission():
    capital = CapitalConfig(min_cash_reserve_pct=0, max_position_pct_of_equity=100)
    cost = AssetCosts(half_spread_bps=0, slippage_bps=0, commission_usd=1)
    result = simulate(
        [entry, flat, (0.01, 0.02, 0.005, 0.01, 0)], position_usd=100, cost=cost, capital=capital
    )
    assert result.fills[0].shares == pytest.approx(0.98)
    assert result.ledger[-1].cash == pytest.approx(0.0098)
    assert min(row.cash for row in result.ledger) >= 0


def test_dividend_for_prior_session_holder_only():
    market_data = market([entry, flat, flat, flat], asset=AssetClass.EQUITY)
    market_data.bars["dividend"] = [float("nan"), 9, 2, float("nan")]
    result = run_backtest(
        [market_data], Scripted(), position_usd=20, costs=CostModel(equity=free), max_holding_bars=2
    )
    # Entry at session two's open excludes its $9 dividend. Session three recognizes $2 x 0.2.
    assert result.dividends == pytest.approx(0.40)
    assert result.trades[0].gross_pnl == pytest.approx(0.40)
    assert result.ledger[1].cash == pytest.approx(80)
    assert result.ledger[2].cash == pytest.approx(80)
    assert result.ledger[2].receivables == pytest.approx(0.40)


def test_max_trades_per_day_across_portfolio_and_max_open_positions():
    a, b = market([entry, flat, flat], symbol="A"), market([entry, flat, flat], symbol="B")
    costs = CostModel(crypto=free)
    once = run_backtest([b, a], Scripted(), costs=costs, capital=CapitalConfig(max_trades_per_day=1))
    assert [f.symbol for f in once.fills] == ["A"]
    assert once.rejections == {"max_trades_per_day": 1}
    limit = run_backtest([b, a], Scripted(), costs=costs, capital=CapitalConfig(max_open_positions=1))
    assert limit.rejections == {"max_open_positions": 1}


def test_drawdown_halt_stays_latched_after_gap():
    result = simulate(
        [entry, flat, (50, 52, 49, 50, 1), (50, 55, 49, 52, 1), (52, 55, 49, 52, 0)],
        position_usd=80,
        capital=CapitalConfig(max_position_pct_of_equity=100),
    )
    assert result.halted
    assert result.ledger[2].equity == pytest.approx(60)
    assert result.rejections == {"drawdown_halt": 2}
    assert len(result.fills) == 2


def test_entry_skips_missing_open():
    series = market([entry, flat, flat])
    series.bars = series.bars.drop(index=1)
    assert run_backtest([series], Scripted()).rejections == {"missing_next_bar": 1}


def test_cutoff_and_mutated_future_trade_log():
    rows = [entry, (100, 125, 99, 110, 1), (110, 115, 105, 110, 0), (110, 115, 95, 110, 0)]
    source = market(rows)
    as_of = source.bars["ts"].iloc[2]
    full = simulate(rows)
    prefix = simulate(rows[:2])
    revised = simulate([*rows[:2], (200, 210, 190, 200, -1), *([flat] * 4)], as_of=as_of)
    assert revised == prefix
    assert full.ledger[:2] == prefix.ledger
    assert [f for f in full.fills if f.at < as_of or (f.at == as_of and f.phase == "close")] == prefix.fills
    assert [t for t in full.trades if t.exit_at <= as_of] == prefix.trades
    assert simulate(rows) == full
    assert prefix.pending_orders == ("TEST",)


def test_forming_bar_exposes_only_its_open():
    data = market([entry, flat])
    cutoff = data.bars["ts"].iloc[1] + pd.Timedelta(minutes=1)
    result = run_backtest([data], Scripted(), as_of=cutoff)
    assert [fill.side for fill in result.fills] == ["buy"]
    assert result.span["TEST"]["bars"] == 1
    assert not result.trades


def test_intraday_dividend_attributes_after_exit_without_changing_prior_ledger():
    daily = market([flat, flat], asset=AssetClass.EQUITY).bars
    daily["dividend"] = [float("nan"), 2.0]
    a, b = daily["ts"]
    one_hour = pd.Timedelta(hours=1)
    rows = [entry, flat, (80, 81, 79, 80, 0), (80, 81, 79, 80, 0)]
    bars = market(rows).bars
    bars["ts"] = [a + 5 * one_hour, a + 6 * one_hour, b, b + one_hour]
    market_data = MarketSeries(
        "TEST", AssetClass.EQUITY, Timeframe.H1, bars, daily, price_basis=SPLIT_ADJUSTED
    )
    opts = dict(position_usd=20, costs=CostModel(equity=free))
    early = run_backtest([market_data], Scripted(), as_of=b + 2 * one_hour, **opts)
    later = run_backtest([market_data], Scripted(), as_of=b + pd.Timedelta(hours=6, minutes=30), **opts)
    assert len(early.trades) == len(later.trades) == 1
    assert later.trades[0].net_pnl == pytest.approx(early.trades[0].net_pnl + 0.40)
    assert early.ledger == later.ledger[: len(early.ledger)]
    assert early.dividends == 0.0
    assert later.dividends == pytest.approx(0.40)
    assert later.risk_marks[-1].equity == pytest.approx(96.40)
    assert later.risk_marks[-1].cash == pytest.approx(96.0)


def test_next_open_can_differ_from_signal_close():
    result = simulate([entry, (105, 111, 103, 110, 0)], position_usd=21)
    buy = result.fills[0]
    assert buy.raw_price == 105
    assert buy.shares == pytest.approx(0.20)
    assert result.ledger[0].cash == 100
    assert result.ledger[-1].cash == pytest.approx(79)
    assert result.audit[0].at == buy.at
    assert result.audit[0].action == "order"
    assert buy.phase == "open"


@pytest.mark.parametrize(("requested", "filled"), [(1, True), (1 - 1e-8, False)])
def test_risk_replay_fractional_minimum_accepts_only_dollar_roundoff(requested, filled):
    from quant_ai.risk import RiskEngine, Style

    quiet = (20.05, 20.05, 20.05, 20.05, 0)
    result = simulate(
        [quiet] * 30 + [(*quiet[:4], 1), quiet],
        position_usd=requested,
        risk_engine=RiskEngine(None, costs=CostModel(crypto=free)),
        risk_assumed_edges={Style.DAY: 300},
    )
    assert bool(result.fills) is filled, result.rejections
