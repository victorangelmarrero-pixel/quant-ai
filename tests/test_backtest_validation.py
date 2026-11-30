"""SYNTHETIC tests for causal features, statistics, and research risk gates."""

from dataclasses import replace

import numpy as np
import pandas as pd
import pytest
from conftest import synth
from pydantic import ValidationError
from test_backtest_engine import Scripted, entry, flat, market

from quant_ai.backtest import NO_CLAIM, SYNTHETIC
from quant_ai.backtest.anomaly_validation import benjamini_hochberg, permutation_pvalue, validate_anomalies
from quant_ai.backtest.engine import SPLIT_ADJUSTED, BacktestResult, Ledger, MarketSeries, run_backtest
from quant_ai.backtest.metrics import periods_per_year, summarize
from quant_ai.backtest.smallaccount import pareto_efficient, small_account_study
from quant_ai.backtest.validation import (
    _random_benchmark,
    bootstrap_report,
    chronological_split,
    claim_verdict,
    moving_blocks,
    validate_strategy,
    walk_forward_windows,
)
from quant_ai.config import CapitalConfig, Settings
from quant_ai.data.models import AssetClass, Timeframe
from quant_ai.strategies import default_strategies


@pytest.mark.parametrize("flag", ["leverage_enabled", "allow_shorts"])
def test_capital_defaults_and_disabled_flags(flag):
    with pytest.raises(ValidationError, match="unavailable"):
        CapitalConfig(**{flag: True})
    cap = Settings().capital
    assert cap.starting_capital_usd == 100
    assert cap.position_sizes_usd == (5, 10, 15, 20, 25, 50)
    assert cap.account_sizes_usd == (25, 50, 100, 250, 500, 1000)
    assert cap.min_cash_reserve_pct == 20
    assert cap.max_position_pct_of_equity == 25
    assert cap.drawdown_halt_pct == 30
    assert cap.max_open_positions == 4
    assert cap.max_trades_per_day == 3
    assert cap.fractional_assumed is True
    assert cap.min_order_usd == 1.0
    assert not cap.leverage_enabled and not cap.allow_shorts


@pytest.mark.parametrize("strategy", default_strategies(), ids=lambda s: s.name)
def test_exit_predicates_and_prefix_recompute(strategy):
    bars = synth(n=300, seed=22)
    features = strategy.compute(bars)
    for i in (0, 47, 66, 129, 237):
        pd.testing.assert_series_equal(features.iloc[i], strategy.compute(bars.iloc[: i + 1]).iloc[-1])
    if strategy.name == "trend_following":
        assert features["exit_long"].equals(features["close"] < features["ema_fast"])
        assert features["exit_short"].equals(features["close"] > features["ema_fast"])
    elif strategy.name == "mean_reversion":
        assert features["exit_long"].equals(features["close"] >= features["mid"])
        assert features["exit_short"].equals(features["close"] <= features["mid"])
    else:
        assert features["exit_long"].equals(features["macd"] < 0)
        assert features["exit_short"].equals(features["macd"] > 0)


def test_metrics_numpy_reference_and_insufficient_sample():
    clock = pd.date_range("2025-01-02", periods=5, tz="UTC")
    values = np.array([100, 110, 99, 88, 99, 121], dtype=float)
    result = run_backtest([market([entry, flat, (125, 130, 100, 120, 0)])], Scripted())
    fake = BacktestResult(100, Timeframe.D1, (AssetClass.EQUITY,), SYNTHETIC, {}, trades=result.trades)
    fake.ledger = [
        Ledger(at, eq * 0.8, eq * 0.2, eq, eq + 2, 2, 20, False, True)
        for at, eq in zip(clock, values[1:], strict=True)
    ]
    summary = summarize(fake, min_trades=1, min_periods=1, period_block=1)
    returns = values[1:] / values[:-1] - 1
    assert summary["max_drawdown"] == pytest.approx(0.20)
    assert summary["max_drawdown_duration"] == 3
    assert summary["net_return"] == pytest.approx(0.21)
    assert summary["gross_return"] == pytest.approx(0.23)
    assert summary["cost_drag"] == pytest.approx(0.02)
    assert summary["annualized_return"] == pytest.approx(1.21 ** (252 / 5) - 1)
    assert summary["sharpe"] == pytest.approx(np.sqrt(252) * returns.mean() / returns.std(ddof=1))
    downside = np.sqrt(np.mean(np.minimum(returns, 0) ** 2))
    assert summary["sortino"] == pytest.approx(np.sqrt(252) * returns.mean() / downside)
    assert summary["win_rate"] == 1
    assert summary["idle_cash_pct"] == pytest.approx(80)
    assert summary["exposure"] == 1
    guarded = summarize(fake)
    assert guarded["insufficient_sample"]
    assert guarded["sharpe"] is guarded["sortino"] is guarded["profit_factor"] is None
    assert periods_per_year(Timeframe.H1, AssetClass.ETF) == 252 * 7
    assert periods_per_year(Timeframe.H1, AssetClass.CRYPTO) == 365 * 24


def test_bh_known_vector_and_ties():
    assert benjamini_hochberg([0.04, 0.002, 0.06, 0.01]).tolist() == pytest.approx(
        [0.0533333, 0.008, 0.06, 0.02]
    )
    assert benjamini_hochberg([0.02, 0.02, 1]).tolist() == pytest.approx([0.03, 0.03, 1])
    with pytest.raises(ValueError):
        benjamini_hochberg([np.nan])


def test_permutation_detects_injected_effect_after_fdr():
    rng = np.random.default_rng(12)
    indices = rng.choice(2500, size=70, replace=False)
    values = rng.normal(0, 1, size=2500)
    values[indices] += 2.5
    effect = permutation_pvalue(values, indices, seed=2)
    assert effect < 0.002
    assert benjamini_hochberg([effect, 0.11, 0.36, 0.75, 1])[0] < 0.10


@pytest.mark.parametrize("seed", [3, 10, 31, 57])
def test_permutation_noise_family(seed):
    rng = np.random.default_rng(seed)
    values = np.convolve(rng.normal(size=900), [0.5, 1, 0.5], mode="same")
    p = [
        permutation_pvalue(values, rng.choice(900, size=40, replace=False), permutations=399, seed=seed)
        for _ in range(20)
    ]
    assert np.count_nonzero(benjamini_hochberg(p) <= 0.10) <= 1


def test_anomaly_replay_next_open_and_complete_family():
    bars = synth(n=310, seed=7, tf_s=3600)
    i = 204
    bars.loc[i, ["open", "high", "low", "close"]] = [100, 112, 98, 112]
    bars.loc[i + 1, ["open", "high", "low", "close"]] = [110, 116, 109, 115]
    # A wick recovers to the prior close. It appears in the artefact group.
    j = 253
    bars.loc[j, "low"] = 65
    bars.loc[j, "close"] = bars.loc[j - 1, "close"]
    bars.loc[j, "high"] = max(bars.loc[j, "high"], bars.loc[j, "close"])
    series = MarketSeries("TEST", AssetClass.CRYPTO, Timeframe.H1, bars, price_basis=SPLIT_ADJUSTED)
    report = validate_anomalies([series], horizons=(1, 3), permutations=19)
    assert report["label"] == SYNTHETIC
    assert report["family_size"] == 2 * (4 * 4 + 2 * 2 + 1)
    target = next(
        row
        for row in report["hypotheses"]
        if row["detector"] == "abnormal_move"
        and row["direction"] == "continuation_up"
        and row["horizon"] == 1
    )
    found = next(outcome for outcome in target["independent_outcomes"] if outcome["entry_index"] == i + 1)
    assert found["entry_at"] == found["event"]["known_at"]
    assert found["gross_return"] == pytest.approx(115 / 110 - 1)
    assert found["net_return"] == pytest.approx((115 / 110 - 1) - 0.003 * (1 + 115 / 110))
    assert any("possible_bad_print" in row["event"]["rejected_reason"] for row in report["artefacts"])
    assert all(row["n_independent"] <= row["n_eligible"] for row in report["hypotheses"])
    assert all(row["verdict"].startswith("rejected:") for row in report["hypotheses"])


def test_moving_block_reproducibility_and_ruin_summary():
    values = np.arange(11, dtype=float)
    blocks = moving_blocks(values, block_size=4, samples=20, seed=83)
    assert np.array_equal(blocks, moving_blocks(values, block_size=4, samples=20, seed=83))
    assert np.all(np.diff(blocks[:, :4], axis=1) == 1)
    assert np.all(np.diff(blocks[:, 4:8], axis=1) == 1)
    returns = np.repeat(-0.10, 15)
    report = bootstrap_report(returns, np.ones(15), block_size=3, samples=30)
    assert report["resampled_ruin_fraction"] == 1
    assert report["return_ci"] == pytest.approx([0.9**15 - 1] * 2)
    assert report["max_drawdown_ci"] == pytest.approx([1 - 0.9**15] * 2)
    assert report["expected_value_usd_ci"] == [1, 1]


def test_split_purge_and_walk_forward_chronology():
    train, validation, test = chronological_split(100, 4)
    assert (train, validation, test) == (range(0, 60), range(64, 80), range(84, 100))
    windows = list(walk_forward_windows(100, 30, 10, 4, anchored=False))
    assert windows[0] == (range(0, 30), range(34, 44))
    for train_window, test_window in windows:
        assert test_window.start - train_window.stop == 4
        assert len(set(train_window) & set(test_window)) == 0
    assert len({i for _, w in windows for i in w}) == sum(len(w) for _, w in windows)
    assert all(a.start == 0 for a, _ in walk_forward_windows(100, 30, 10, 4))


class TestGridStrategy(Scripted):
    __test__ = False

    def __init__(self, candidate):
        self.candidate = candidate

    def params_dict(self):
        return {"candidate": self.candidate}

    def compute(self, df):
        return super().compute(df.assign(signal=np.where(df["signal"] == self.candidate, 1, 0)))


def test_train_selection_cannot_use_test_rows_and_walk_is_stitched():
    rows = [flat] * 150
    rows[20:22] = [entry, (100, 125, 99, 110, 0)]
    rows[40:42] = [(*flat[:4], 3), (100, 102, 85, 99, 0)]
    rows[110:112] = [entry, (100, 125, 99, 110, 0)]
    rows[132:134] = [entry, (100, 125, 99, 110, 0)]
    series = market(rows)
    alt = series.bars.copy()
    alt.loc[111, ["low", "high", "close"]] = [83, 101, 89]
    alt.loc[133, ["low", "high", "close"]] = [83, 101, 89]
    params = dict(
        grid=[TestGridStrategy(3), TestGridStrategy(1)],
        train_bars=65,
        test_bars=25,
        max_holding_bars=2,
        random_trials=1,
    )
    first = validate_strategy([series], TestGridStrategy(1), **params)
    second = validate_strategy([replace(series, bars=alt)], TestGridStrategy(1), **params)
    assert first["selected_params"] == second["selected_params"] == {"candidate": 1}
    assert first["parameter_sensitivity"] == second["parameter_sensitivity"]
    assert first["test"]["metrics"]["net_return"] != second["test"]["metrics"]["net_return"]
    walk = first["walk_forward"]
    wealth = np.prod([1 + w["test"]["metrics"]["net_return"] for w in walk["windows"]])
    assert walk["stitched"]["net_return"] == pytest.approx(wealth - 1)
    fold_costs = [w["test"]["metrics"]["cost_drag_usd"] for w in walk["windows"]]
    assert sum(cost > 0 for cost in fold_costs) >= 2
    stitched = walk["stitched"]
    assert stitched["cost_drag_usd"] == pytest.approx(sum(fold_costs))
    assert stitched["cost_drag_usd"] == pytest.approx(stitched["costs_usd"])
    assert stitched["gross_return"] == pytest.approx(wealth - 1 + sum(fold_costs) / 100)
    assert first["claim"]["verdict"] == NO_CLAIM


def test_stitched_walk_forward_requires_complete_coverage_in_every_fold():
    rows = [flat] * 28
    rows[7:9] = [entry, (100, 125, 99, 110, 0)]
    primary = market(rows, symbol="PRIMARY")
    secondary = market([flat] * len(rows), symbol="SECONDARY")
    strategy = TestGridStrategy(1)
    options = dict(train_bars=6, test_bars=7, max_holding_bars=1, min_trades=1, block_size=1, random_trials=1)

    complete = validate_strategy([primary, secondary], strategy, **options)["walk_forward"]
    assert not complete["stitched"]["insufficient_sample"]
    assert complete["stitched"]["sharpe"] is not None

    gapped = replace(secondary, bars=secondary.bars.drop(index=[15, 16]))
    walk = validate_strategy([primary, gapped], strategy, **options)["walk_forward"]
    assert [fold["test"]["metrics"]["return_clock"]["coverage"] for fold in walk["windows"]] == [
        1.0,
        pytest.approx(6 / 7),
        1.0,
    ]
    stitched = walk["stitched"]
    assert stitched["return_clock"]["observed_periods"] == stitched["return_clock"]["expected_periods"]
    assert stitched["return_clock"]["coverage"] == pytest.approx(6 / 7)
    assert stitched["insufficient_sample"]
    assert stitched["sharpe"] is None
    assert [fold["bar_coverage"] for fold in walk["windows"]] == pytest.approx([1, 6 / 7, 1])


def test_claim_gates_for_insufficient_negative_and_concentrated():
    result = run_backtest([market([entry, (100, 125, 99, 110, 0)])], Scripted())
    trade = result.trades[0]
    thin = claim_verdict([trade], -0.02, None, None, [-2])
    assert thin.verdict == NO_CLAIM
    assert len(thin.failed_gates) == 6
    dependent = [replace(trade, net_pnl=1)] * 29 + [replace(trade, net_pnl=50)]
    assert (
        "positive profits lack diversification across trades"
        in claim_verdict(dependent, 1, [1, 2], 0.02, [12, 67]).failed_gates
    )
    assert claim_verdict(dependent, -0.01, [1, 2], 0.02, [30, 30]).verdict == NO_CLAIM


def test_small_account_shared_path_and_cash_baseline():
    source = market([entry, (100, 125, 99, 110, 0)])
    capital = CapitalConfig(account_sizes_usd=(25, 250), position_sizes_usd=(50,))
    study = small_account_study([source], Scripted(), capital=capital)
    cash, small, cash_large, large = study["rows"]
    assert cash["baseline"] == cash_large["baseline"] == "cash/no trade"
    assert cash["net_profit_usd"] == 0
    assert study["data"]["TEST"]["bars"] == 2
    assert small["trades_taken"] == large["trades_taken"] == 1
    # Both replay the same signal and bracket, $6.25 versus $50 of actual raw notional.
    assert small["net_profit_usd"] / large["net_profit_usd"] == pytest.approx(6.25 / 50)
    assert not small["accessibility"][0]["small_account_accessible"]
    assert large["accessibility"][0]["small_account_accessible"]


def test_pareto_no_dominance_under_tradeoffs():
    rows = [
        dict(net_return=r, max_drawdown=d, average_capital_committed=c)
        for r, d, c in [(0, 0, 0), (0.10, 0.05, 12), (0.08, 0.08, 14), (0.07, 0.02, 10)]
    ]
    assert pareto_efficient(rows) == [True, True, False, True]


def test_mixed_calendar_returns_have_no_empty_leading_day():
    result = BacktestResult(100, Timeframe.D1, (AssetClass.ETF, AssetClass.CRYPTO), SYNTHETIC, {})
    result.ledger = [
        Ledger(at, eq, 0, eq, eq, 0, 0, False)
        for at, eq in zip(
            pd.to_datetime(
                ["2026-08-10T20:00Z", "2026-08-11T00:00Z", "2026-08-11T20:00Z", "2026-08-12T00:00Z"]
            ),
            [100, 101, 102, 104],
            strict=True,
        )
    ]
    report = summarize(result)
    assert report["periods_per_year"] == 365
    assert report["periods"] == 2
    assert report["net_return"] == pytest.approx(0.04)


def test_detected_synthetic_effect_passes_all_anomaly_gates():
    n = 2600
    bars = synth(n=n, seed=21, tf_s=3600, vol=0.0007)
    rng = np.random.default_rng(473)
    starts = np.arange(130, n - 20, 20) + rng.integers(0, 12, size=len(np.arange(130, n - 20, 20)))
    bars.loc[starts, ["open", "high", "low", "close"]] = [100, 125, 98, 125]
    bars.loc[starts + 1, ["open", "high", "low", "close"]] = [120, 130, 119, 130]
    series = MarketSeries("TEST", AssetClass.CRYPTO, Timeframe.H1, bars, price_basis=SPLIT_ADJUSTED)
    report = validate_anomalies([series], horizons=(1,))
    target = next(
        row
        for row in report["hypotheses"]
        if row["detector"] == "abnormal_move" and row["direction"] == "continuation_up"
    )
    assert target["n_independent"] >= 30
    assert target["bh_significant"]
    assert target["out_of_sample_mean_net"] > 0
    assert target["verdict"] == "candidate evidence"
    assert report["claim"] == NO_CLAIM


def test_oos_market_with_shorter_cache_does_not_block_other_symbols():
    rows = [flat] * 150
    rows[131:133] = [entry, (100, 125, 99, 110, 0)]
    active = market(rows, symbol="ACTIVE")
    stale = market([flat] * 100, symbol="STALE")
    report = validate_strategy([stale, active], TestGridStrategy(1), max_holding_bars=2, random_trials=1)
    assert report["test"]["metrics"]["breakdowns"]["symbol"]["ACTIVE"]["trade_count"] == 1


def test_seeded_random_baseline_has_matched_trials_and_finite_rank():
    rows = [flat] * 140
    rows[119] = entry
    rows[125] = entry
    report = validate_strategy(
        [market(rows)],
        TestGridStrategy(1),
        max_holding_bars=2,
        random_trials=20,
        seed=50,
    )
    random = report["benchmarks"]["random_entry"]
    assert report["test"]["metrics"]["trade_count"] == 2
    assert random["matched_trials"] == len(random["net_returns"]) == 20
    assert random["p_value"] == random["rank"] / 21
    assert 1 <= random["rank"] <= 21


def test_futile_random_baseline_cannot_pass_the_fixed_trial_test():
    rows = [entry, (100, 101, 85, 91, 0), *([flat] * 10)]
    source = market(rows)
    strategy = TestGridStrategy(1)
    actual = run_backtest([source], strategy, max_holding_bars=2)
    options = dict(
        seed=4,
        trials=99,
        capital=CapitalConfig(),
        deadlines={},
        engine_options={"max_holding_bars": 2},
    )
    start, end = source.bars.ts.iloc[0], source.bars.ts.iloc[-1] + pd.Timedelta(hours=1)
    full = _random_benchmark([source], strategy, actual, start, end, **options)
    stopped = _random_benchmark(
        [source], strategy, actual, start, end, **options, stop_if_p_exceeds=0.02, minimum_trials=3
    )
    assert stopped["matched_trials"] == stopped["executed_trials"] == 3
    assert stopped["stopped_for_futility"]
    assert stopped["minimum_achievable_p_value"] == 0.01
    assert len(stopped["closed_trade_counts"]) == 3
    assert len(stopped["average_commitment_usd"]) == 3
    assert stopped["net_returns"] == full["net_returns"][:3]
    assert stopped["p_value"] is None
    assert 0.02 < stopped["p_value_lower_bound"] <= full["p_value"]


def test_missing_crypto_cache_preserves_equity_annualization():
    stock = market([entry, flat, flat], asset=AssetClass.EQUITY, symbol="STOCK")
    empty_crypto = replace(market([flat]), timeframe=Timeframe.D1)
    empty_crypto = replace(empty_crypto, bars=empty_crypto.bars.iloc[:0])
    result = run_backtest([stock, empty_crypto], Scripted())
    assert result.asset_classes == (AssetClass.EQUITY,)
    assert summarize(result)["periods_per_year"] == 252
