"""Opening Range Breakout: hand-checked trades, execution edge cases and fast engine = plain simulator."""

import numpy as np
import pytest

from quant_ai.lab.data import MINUTES, Sessions, synthetic_sessions
from quant_ai.lab.orb import REFERENCE, SPACE, OrbEngine, assert_no_overlap, ledger
from quant_ai.lab.specs import INSTRUMENTS, Costs

NQ = INSTRUMENTS["NQ"]
T = 4  # ticks per point


def session(bars: dict[int, tuple], flat: float, close_min=MINUTES, first=30, high=20_020, low=20_000):
    """Range high/low inside the first `first` minutes, then quiet until
    the first given (o, h, l, c) minute, then `flat`."""
    p = np.full((4, MINUTES), flat * T)
    quiet = max(first, min((m for m in bars if m >= first), default=first))
    p[:, :quiet] = 20_010 * T
    p[1, 3], p[2, 4] = high * T, low * T
    for m, bar in bars.items():
        p[:, m] = np.array(bar) * T
    p[:, close_min:] = p[3, close_min - 1]
    p = np.rint(p).astype(np.int32)[:, None]
    v = np.ones((1, MINUTES), np.float32)
    return Sessions(np.array(["2024-03-05"], "datetime64[D]"), *p, v, np.array([close_min], np.int32), 0.25)


def run(s, inst=NQ, **changes):
    q = REFERENCE | changes
    net, entered, cost, ambiguous = OrbEngine(s, inst).matrix([q])
    trades = ledger(s, inst, q)
    assert len(trades) == entered.sum()
    assert net[0].sum() == pytest.approx(sum(t["net"] for t in trades), abs=0.01)
    assert ambiguous[0].sum() == sum(t["ambiguous"] for t in trades)
    return trades[0] if trades else None


def test_exactly_100000_unique_configurations():
    assert SPACE.size == 100_000 and SPACE.shape == (20, 20, 10, 5, 5)
    assert len({tuple(SPACE.config(i).values()) for i in range(SPACE.size)}) == 100_000
    assert (
        SPACE.values[0] == tuple(range(5, 101, 5)) and SPACE.values[1][-1] == 10 and SPACE.values[2][0] == 0.2
    )
    assert SPACE.config(SPACE.index(REFERENCE)) == REFERENCE


def test_manual_long_example_target_and_stop():
    up = {40: (20_015, 20_021, 20_015, 20_021), 60: (20_100, 20_125, 20_100, 20_122)}
    t = run(session(up, 20_050))
    assert (t["entry"], t["stop"], t["target"]) == (20_020.25, 19_980.25, 20_120.25)
    assert t["net"] == pytest.approx(1985.50) and t["reason"] == "objetivo"
    down = {40: (20_015, 20_021, 20_015, 20_021), 60: (19_990, 19_995, 19_975, 19_980)}
    t = run(session(down, 20_010))
    assert t["net"] == pytest.approx(-814.50) and t["exit"] == 19_980.25


def test_manual_short_example_target_and_stop():
    down = {40: (20_005, 20_005, 19_999, 19_999), 60: (19_920, 19_920, 19_895, 19_898)}
    t = run(session(down, 19_970))
    assert (t["entry"], t["stop"], t["target"]) == (19_999.75, 20_039.75, 19_899.75)
    assert t["side"] == "corto" and t["net"] == pytest.approx(1985.50)
    up = {40: (20_005, 20_005, 19_999, 19_999), 60: (20_030, 20_045, 20_030, 20_044)}
    assert run(session(up, 20_010))["net"] == pytest.approx(-814.50)


def test_mnq_uses_its_own_multiplier_and_cost():
    up = {40: (20_015, 20_021, 20_015, 20_021), 60: (20_100, 20_125, 20_100, 20_122)}
    assert run(session(up, 20_050), INSTRUMENTS["MNQ"])["net"] == pytest.approx(200 - 2.22)


def test_gap_through_trigger_and_stop_fill_at_the_worse_open():
    bars = {40: (20_030, 20_035, 20_029, 20_032), 60: (19_900, 19_910, 19_890, 19_905)}
    t = run(session(bars, 20_010))
    assert t["entry"] == 20_030 and t["stop"] == 19_990
    assert t["exit"] == 19_900 and t["reason"] == "stop con salto" and not t["ambiguous"]


def test_target_never_fills_better_than_its_price():
    bars = {40: (20_015, 20_021, 20_015, 20_021), 60: (20_500, 20_510, 20_490, 20_500)}
    assert run(session(bars, 20_050))["exit"] == 20_120.25


def test_stop_and_target_in_one_minute_counts_the_stop_and_is_reported():
    bars = {40: (20_015, 20_021, 20_015, 20_021), 60: (20_050, 20_130, 19_970, 20_050)}
    s = session(bars, 20_050)
    t = run(s)
    assert t["reason"] == "stop" and t["ambiguous"]
    assert ledger(s, NQ, REFERENCE, optimistic=True)[0]["reason"] == "objetivo"
    assert OrbEngine(s, NQ, optimistic=True).matrix([REFERENCE])[0].sum() == pytest.approx(1985.5)


def test_both_triggers_in_one_minute_takes_the_worse_trade():
    bars = {40: (20_010, 20_022, 19_998, 20_021)}
    t = run(session(bars, 20_060))
    assert t["ambiguous"] and t["side"] == "corto" and t["net"] < 0


def test_time_exit_uses_the_exit_minute_open_and_cancels_pending_entries():
    bars = {40: (20_015, 20_021, 20_015, 20_021), 300: (20_033, 20_200, 19_000, 20_000)}
    t = run(session(bars, 20_050))
    assert t["exit"] == 20_033 and t["exit_time"] == "14:30" and t["reason"] == "hora"
    late = {300: (20_015, 20_030, 20_015, 20_030)}
    assert run(session(late, 20_010)) is None
    assert run(session(late, 20_010), exit_time="16:00") is not None


def test_early_close_ends_the_trade_at_the_close():
    bars = {40: (20_015, 20_021, 20_015, 20_021), 209: (20_050, 20_061, 20_050, 20_060)}
    t = run(session(bars, 20_050, close_min=210))
    assert t["exit"] == 20_060 and t["exit_time"] == "13:00"


def test_no_breakout_and_zero_range_do_not_trade():
    assert run(session({}, 20_010)) is None
    assert run(session({40: (20_015, 20_030, 20_015, 20_030)}, 20_010, high=20_010, low=20_010)) is None


def test_direction_filters_use_only_the_opening_range():
    bars = {29: (20_010, 20_012, 20_010, 20_012), 40: (20_015, 20_021, 20_015, 20_021)}
    s = session(bars, 20_050)
    assert run(s, direction="a_favor")["side"] == "largo" and run(s, direction="en_contra") is None
    tie = session({40: bars[40]}, 20_050)
    assert run(tie, direction="a_favor") is None and run(tie, direction="en_contra") is None


@pytest.mark.parametrize("optimistic", [False, True])
def test_fast_engine_matches_the_plain_simulator(optimistic):
    s = synthetic_sessions(60, 7)
    s.close_min[5] = 210
    for a in (s.o, s.h, s.l, s.c):
        a[5, 210:] = s.c[5, 209]
    rng = np.random.default_rng(1)
    configs = [SPACE.config(i) for i in rng.choice(SPACE.size, 250, replace=False)]
    net, entered, cost, ambiguous = OrbEngine(s, NQ, optimistic=optimistic).matrix(configs)
    for k, q in enumerate(configs):
        trades = ledger(s, NQ, q, optimistic=optimistic)
        assert_no_overlap(trades)
        slow = np.zeros(len(s))
        for t in trades:
            slow[t["session"]] = t["net"]
        np.testing.assert_allclose(net[k], slow, atol=0.01, err_msg=str(q))
        assert entered[k].sum() == len(trades)
        if not optimistic:
            assert ambiguous[k].sum() == sum(t["ambiguous"] for t in trades), q


def test_batch_grid_matches_single_configurations():
    s = synthetic_sessions(40, 3)
    engine = OrbEngine(s, NQ)
    r, targets, stops, exits, dirs = SPACE.values
    block = engine.evaluate(r[4], targets, stops, exits, dirs)[0].reshape(-1, len(s))
    start = SPACE.index(SPACE.config(4 * 5000))
    for i in (0, 17, 1234, 4999):
        np.testing.assert_array_equal(block[i], engine.matrix([SPACE.config(start + i)])[0][0])


def test_future_prices_cannot_change_an_earlier_decision():
    s = synthetic_sessions(30, 11)
    q = REFERENCE | {"stop_mult": 0.6, "target_mult": 1.0}
    before = ledger(s, NQ, q)
    changed = s.take(slice(None))
    for a in (changed.o, changed.h, changed.l, changed.c):
        a[20:] += 4000
        for t in before:
            if t["session"] < 20:
                a[t["session"], t["exit_bar"] + 1 :] -= 999
    after = [t for t in ledger(changed, NQ, q) if t["session"] < 20]
    assert after == [t for t in before if t["session"] < 20]


def test_costs_never_double_count():
    with pytest.raises(ValueError):
        Costs(flat=14.5, commission=1)
    itemised = NQ.with_costs(Costs(commission=4.5, spread_ticks=1, slippage_ticks=1))
    assert itemised.cost(80_000) == pytest.approx(4.5 + 2 * 5)
    assert INSTRUMENTS["QQQ"].cost(50_000) == pytest.approx(3 * 0.10)  # 0.02% of $500 beats 2 cents
