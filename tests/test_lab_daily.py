import numpy as np
import pandas as pd
import pytest

from quant_ai.lab import daily
from quant_ai.lab.data import synthetic_sessions
from quant_ai.lab.families import DailyFamilies, OrbFamily, assert_no_overlap
from quant_ai.lab.specs import INSTRUMENTS


def fake_panel(days=1300, seed=1):
    rng = np.random.default_rng(seed)
    n = len(daily.SYMBOLS)
    step = rng.normal(0.0002, 0.011, (n, days))
    c = 100 * np.exp(np.cumsum(step, 1))
    o = np.c_[c[:, :1], c[:, :-1]] * np.exp(rng.normal(0, 0.003, (n, days)))
    h, low = np.maximum(o, c) * 1.004, np.minimum(o, c) * 0.996
    v = rng.integers(1e6, 5e6, (n, days)).astype(float)
    dates = np.datetime64("2010-01-04") + np.arange(days)
    return daily.Panel(daily.SYMBOLS, dates, o, h, low, c, v)


def test_family_sizes_are_the_registered_ones():
    f = DailyFamilies(fake_panel(400))
    sizes = {name: len(space.valid_indices()) for name, (_, space) in daily.FAMILIES.items()}
    assert sizes == {"momentum": 80, "reversión": 180, "medias": 120, "ruptura": 80, "contracción": 90,
                     "régimen": 60, "existentes": 75, "ridge": 20, "pares": 108}  # fmt: skip
    assert f.size == 813 and f.possible > f.size


def test_every_family_ignores_the_future_and_never_overlaps():
    p = fake_panel()
    full, short = DailyFamilies(p), DailyFamilies(p).window(0, 1100)
    changed = p.head(1300)
    for k in "ohlc":
        getattr(changed, k)[:, 1100:] *= 3
    other = DailyFamilies(changed)
    traded = set()
    for i in range(0, full.size, 3):
        a, b, c = full.trades(i), other.trades(i), short.trades(i)
        closed = lambda x: [t for t in x if t["exit_day"] < 1099]  # noqa: E731
        assert closed(a) == closed(b) == closed(c), full.config(i)
        assert_no_overlap(full.ledger(i))
        row = full.rows([i])
        assert row.net.sum() == pytest.approx(row.booked.sum(), abs=0.02) == sum(t["net"] for t in a)
        if a:
            traded.add(full.config(i)["family"])
    assert traded == set(daily.FAMILIES)


def test_window_trades_only_inside():
    f = DailyFamilies(fake_panel()).window(900, 1200)
    assert len(f.dates) == 300 and f.rows([5]).net.shape == (1, 300)
    assert all(900 <= t["entry_day"] <= t["exit_day"] < 1200 for i in range(0, 813, 40) for t in f.trades(i))


def bars(rows):
    return pd.DataFrame(rows, columns=["open", "high", "low", "close"], dtype=float)


def signal(n, at, side=1, stop=5.0, **k):
    e = np.zeros(n, np.int8)
    e[at] = side
    no = np.zeros(n, bool)
    return daily.Signals(e, no, no, np.full(n, stop), **k)


INST = daily.Instrument("X", 0.01, 1.0, daily.Costs(), contracts=1)


def test_fill_next_open_then_gap_through_stop():
    f = bars([[100, 101, 99, 100], [102, 103, 101, 102], [90, 91, 89, 90], [90, 91, 89, 90]])
    (t,) = daily.simulate(f, signal(4, 0), INST, 0)
    assert (t["entry_day"], t["entry"], t["exit_day"], t["exit"], t["reason"]) == (
        1,
        102,
        2,
        90,
        "stop con salto",
    )


def test_stop_wins_when_both_are_touched():
    f = bars([[100, 101, 99, 100], [100, 120, 80, 100], [100, 101, 99, 100]])
    g = signal(3, 0, target=np.full(3, 5.0))
    (t,) = daily.simulate(f, g, INST, 0)
    assert t["exit"] == 95 and t["ambiguous"]
    (t,) = daily.simulate(f, g, INST, 0, optimistic=True)
    assert t["exit"] == 105


def test_short_time_exit_and_mark_to_market():
    f = bars([[100, 101, 99, 100], [100, 101, 98, 99], [98, 99, 97, 98], [96, 97, 95, 96]])
    (t,) = daily.simulate(f, signal(4, 0, side=-1, max_hold=2), INST, 0)
    assert t["exit_day"] == 3 and t["exit"] == 96 and t["gross"] == 4 and t["reason"] == "tiempo"
    net, entered, _, _, booked = daily.marks([t], 4, f["close"].to_numpy())
    assert (
        net.tolist() == [0, 1, 1, 2] and booked.tolist() == [0, 0, 0, 4] and entered.tolist() == [0, 0, 0, 1]
    )


def test_trailing_stop_only_tightens():
    f = bars([[100, 100, 100, 100], [100, 110, 100, 110], [110, 111, 104, 105], [105, 106, 104, 105]])
    (t,) = daily.simulate(f, signal(4, 0, trail=True), INST, 0)
    assert t["exit"] == 105 and t["exit_day"] == 2


def test_orb_family_chunks_match_rows():
    f = OrbFamily(synthetic_sessions(60), INSTRUMENTS["MNQ"])
    ids, block = next(iter(f.chunks()))
    pick = [3, 777, 4999]
    assert np.allclose(block.net[pick], f.rows(ids[pick]).net)
    assert len(f.window(10, 30).dates) == 20
    double = f.variant(costs=2).rows([777])
    assert np.allclose(double.cost, 2 * f.rows([777]).cost)


def test_existing_strategies_are_used_unchanged():
    p = fake_panel(400)
    f = p.frame("QQQ")
    q = {"strategy": "tendencia", "stop_atr": 2.0, "target_r": 2.0}
    want = daily.TrendFollowing(daily.TrendParams(stop_atr=2.0, tp_r=2.0)).compute(f)
    got = daily.existing(f, q)
    assert ((got.enter == 1) == (want["long_entry"] & ~want["short_entry"]).to_numpy()).all()
