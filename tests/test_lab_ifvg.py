from dataclasses import replace

import numpy as np
import pytest

from quant_ai.lab import ifvg
from quant_ai.lab.families import assert_no_overlap
from quant_ai.lab.ifvg import DAY, OPEN, REFERENCE, Assumptions, Days, IfvgFamily, Level, Setup, enter, leave
from quant_ai.lab.presets import MNQ_ITEMISED
from quant_ai.lab.specs import instrument_from_dict

INST = instrument_from_dict(MNQ_ITEMISED)


def random_days(n=60, seed=0):
    rng = np.random.default_rng(seed)
    path = 64_000 + np.cumsum(rng.normal(0, 9, (n, DAY * 4)), axis=1).astype(np.int32).reshape(n, DAY, 4)
    o, c = path[:, :, 0], path[:, :, 3]
    h, l = path.max(2), path.min(2)  # noqa: E741
    cash = slice(OPEN, OPEN + 390)
    prev = np.stack([h.max(1), l.min(1), h[:, cash].max(1), l[:, cash].min(1)], 1)
    prev = np.r_[np.zeros((1, 4), int), prev[:-1]].astype(np.int32)
    dates = np.arange("2021-01-01", n, dtype="datetime64[D]")
    return Days(dates, o, h, l, c, np.full((n, DAY), 100, np.float32), np.zeros(n, np.int32), prev,
                np.full(n, 390, np.int32), 0.25)  # fmt: skip


def sweep_day():
    """Flat overnight at 1000 with a London low of 980; sweep to 970, bearish gap 984-990, close back above it."""
    price = np.full(DAY, 1000)
    o, h, l, c = price.copy(), price + 1, price - 1, price.copy()  # noqa: E741
    l[700] = 980
    for m, bar in {OPEN + 5: (1000, 1001, 990, 991), OPEN + 6: (991, 991, 978, 979), OPEN + 7: (979, 984, 970, 982),
                   OPEN + 8: (982, 989, 981, 988), OPEN + 9: (988, 996, 987, 995)}.items():  # fmt: skip
        o[m], h[m], l[m], c[m] = bar
    o[OPEN + 10 :], c[OPEN + 10 :], h[OPEN + 10 :], l[OPEN + 10 :] = 995, 995, 996, 994
    return o, h, l, c


def one_day(o, h, l, c, prev=(0, 0, 0, 0)):  # noqa: E741
    return Days(np.array(["2021-01-04"], "datetime64[D]"), *(x[None].astype(np.int32) for x in (o, h, l, c)),
                np.ones((1, DAY), np.float32), np.zeros(1, np.int32), np.array([prev], np.int32), np.array([390]), 0.25)  # fmt: skip


def test_the_sequence_sweep_recovery_inversion_is_found_once_with_exact_values():
    f = IfvgFamily(one_day(*sweep_day()), INST)
    setups, _ = f.detect(0, 1, 30)
    mine = [s for s in setups if "Londres" in s.levels]
    assert len(mine) == 1
    s = mine[0]
    assert (s.level, s.swept, s.low, s.lo, s.hi) == (980, OPEN + 6, 970, 984, 990)
    assert (s.formed, s.recovered, s.t, s.below) == (OPEN + 8, OPEN + 7, OPEN + 10, 1)


def test_no_inversion_means_no_setup_and_acceptance_below_is_reported():
    o, h, l, c = sweep_day()  # noqa: E741
    for x in (o, h, l, c):
        x[OPEN + 8 :] = 975
    f = IfvgFamily(one_day(o, h, l, c), INST)
    setups, failed = f.detect(0, 1, 30)
    assert not setups and any(x["level"] == "Londres" and x["accepted"] for x in failed)


def test_a_level_broken_before_the_open_is_not_a_sweep():
    o, h, l, c = sweep_day()  # noqa: E741
    l[OPEN - 1] = 979
    f = IfvgFamily(one_day(o, h, l, c, (1100, 979, 1100, 979)), INST)
    assert all(x.broken <= OPEN + 6 for x in f.levels(0)[0] if x.name == "día anterior")
    l[OPEN - 1], l[800] = 999, 975
    f = IfvgFamily(one_day(o, h, l, c, (1100, 979, 1100, 979)), INST)
    assert not any("día anterior" in s.levels for s in f.detect(0, 1, 30)[0])


@pytest.mark.parametrize("side", ["largo", "corto"])
@pytest.mark.parametrize("size", [1, 5])
def test_signals_do_not_repaint_when_the_future_changes(side, size):
    d = random_days(12, seed=3)
    f, rng, checked = IfvgFamily(d, INST, side), np.random.default_rng(1), 0
    for i in range(len(d)):
        for s in f.detect(i, size, 60)[0]:
            bars = {}
            noise = rng.integers(-400, 400, DAY - s.t)
            for k in "ohlc":
                x = getattr(d, k).copy()
                x[i, s.t :] += noise
                bars[k] = x
            again = IfvgFamily(replace(d, **bars), INST, side).detect(i, size, 60)[0]
            assert [x for x in again if x.t <= s.t] == [x for x in f.detect(i, size, 60)[0] if x.t <= s.t]
            checked += 1
    assert checked > 20


def test_short_is_the_exact_mirror_of_long():
    d, k = random_days(25, seed=5), 128_000
    m = replace(
        d,
        o=k - d.o,
        h=k - d.l,
        l=k - d.h,
        c=k - d.c,
        prev=np.where(d.prev[:, [1, 0, 3, 2]] > 0, k - d.prev[:, [1, 0, 3, 2]], 0),
    )
    # Relative tolerances see slightly different prices, so compare with absolute ones of the same size.
    a = Assumptions(near=1e-9, min_gap=1e-9, buffer=1e-9)
    x, y = IfvgFamily(d, INST, "largo", assumptions=a), IfvgFamily(m, INST, "corto", assumptions=a)
    q = REFERENCE | {"velas": 1}
    p, r = x.ledger(None, q), y.ledger(None, q)
    assert len(p) > 5 and [(t["date"], t["entry_time"], t["net"]) for t in p] == [
        (t["date"], t["entry_time"], t["net"]) for t in r
    ]


def setup(**more):
    base = dict(day=0, t=1000, levels=("Asia",), level=980.0, swept=990, low=970, recovered=992, below=1, lo=984, hi=990,
                formed=995, structure=975, targets=((1020, "Londres"),))  # fmt: skip
    return Setup(**(base | more))


def flat(price=995):
    x = np.full(DAY, price)
    return x.copy(), x + 1, x - 1, x.copy()


def test_a_limit_needs_the_price_to_go_through_and_dies_when_the_gap_fails():
    o, h, l, c = flat()  # noqa: E741
    a = Assumptions()
    l[1003] = 990
    assert enter(setup(), "primer retest", o, l, c, 1, a)[0] is None
    l[1004] = 989
    assert enter(setup(), "primer retest", o, l, c, 1, a) == (1004, 990, "límite")
    c[1004] = l[1004] = 983
    assert enter(setup(), "borde", o, l, c, 1, a) == (1004, 984, "límite")
    l[1004], c[1003] = 984, 983
    assert enter(setup(), "borde", o, l, c, 1, a)[1:] == (1004, "el gap falló antes de entrar")
    assert enter(setup(), "confirmación", o, l, c, 1, a) == (1000, 995, "mercado")


def test_stop_wins_a_tie_gaps_fill_worse_and_targets_never_fill_on_the_bar_of_a_limit():
    o, h, l, c = flat()  # noqa: E741
    h[1000] = 1200
    assert leave(o, h, l, c, 1000, 995, 980, 1010, False, 1314)[2] == "cierre del día"
    assert leave(o, h, l, c, 1000, 995, 980, 1010, True, 1314)[:3] == (1000, 1010, "objetivo")
    h[1000], h[1005], l[1005] = 996, 1200, 900
    assert leave(o, h, l, c, 1000, 995, 980, 1010, True, 1314) == (1005, 980, "stop", True)
    assert leave(o, h, l, c, 1000, 995, 980, 1010, True, 1314, True) == (1005, 1010, "objetivo", True)
    o[1005] = 950
    assert leave(o, h, l, c, 1000, 995, 980, 1010, True, 1314)[1] == 950
    h[1005], l[1005] = 1010, 994
    assert leave(o, h, l, c, 1000, 995, 980, 1010, True, 1314)[2] == "cierre del día"


def test_risk_budget_trade_limit_and_reconciliation():
    f = IfvgFamily(random_days(80, seed=7), INST)
    for q in (
        REFERENCE | {"velas": 1},
        REFERENCE | {"velas": 1, "por_dia": 2, "objetivo": "parcial", "entrada": "mitad"},
    ):
        trades = f.ledger(None, q)
        assert len(trades) > 20
        assert_no_overlap(trades)
        per_day = {}
        for t in trades:
            per_day.setdefault(t["date"], []).append(t)
            planned = t["quantity"] * ((t["entry"] - t["stop"]) * 2 + 2.74)
            assert planned <= 200 / q["por_dia"] + 1e-6 and t["quantity"] == int(t["quantity"]) >= 1
            assert t["stop"] < t["entry"] < t["target"]
        assert max(map(len, per_day.values())) <= q["por_dia"]
        rows = f.custom([q])
        assert rows.net.sum(dtype=float) == pytest.approx(sum(t["net"] for t in trades), abs=0.01)
        assert rows.entered.sum() == len(trades)


def test_targets_were_resting_above_and_unbroken_before_the_signal():
    f = IfvgFamily(random_days(30, seed=9), INST)
    for i in range(30):
        highs = f.levels(i)[1]
        for s in f.detect(i, 1, 30)[0]:
            for price, name in s.targets:
                assert any(
                    x.name == name and x.known <= s.t <= x.broken and x.at(s.t) <= price for x in highs
                )


def test_levels_wait_for_their_confirmation():
    low = np.array([9, 8, 7, 5, 7, 8, 9, 9, 9], float)
    assert list(ifvg.swing_lows(low, 3)) == [3]
    assert not len(ifvg.swing_lows(low[:6], 3))
    assert Level("x", 100, 10, slope=2).at(15) == 110


def test_windows_do_not_hold_later_days_and_explanations_match_the_ledger():
    f = IfvgFamily(random_days(40, seed=11), INST)
    w = f.window(0, 25)
    assert len(w.d) == 25 and not np.shares_memory(w.d.o, f.d.o)
    q = REFERENCE | {"velas": 1}
    trades = w.ledger(None, q)
    assert trades == [t for t in f.ledger(None, q) if t["session"] < 25]
    day = w.explain(trades[0]["session"], q)
    assert [x["trade"] for x in day["setups"] if x["accepted"]] == [
        t for t in trades if t["session"] == trades[0]["session"]
    ]
    assert all(x["why"] for x in day["setups"] if not x["accepted"])


def with_real_previous(d):
    """Make consecutive days belong to the same contract, as the profile needs."""
    cash = slice(OPEN, OPEN + 390)
    prev = np.stack([d.h.max(1), d.l.min(1), d.h[:, cash].max(1), d.l[:, cash].min(1)], 1)
    return replace(d, prev=np.r_[np.zeros((1, 4), np.int32), prev[:-1]].astype(np.int32))


def joined_days(n, seed):
    """Days that open where the last one closed, so price revisits yesterday's value."""
    d = random_days(n, seed)
    shift = np.cumsum(np.r_[0, d.c[:-1, -1] - d.o[1:, 0]]).astype(np.int32)[:, None]
    return with_real_previous(replace(d, o=d.o + shift, h=d.h + shift, l=d.l + shift, c=d.c + shift))


@pytest.mark.parametrize("side", ["largo", "corto"])
def test_failed_auction_does_not_repaint_and_returns_from_outside(side):
    from quant_ai.lab import auction

    d, q = joined_days(60, 2), auction.REFERENCE | {"velas": 1, "por_dia": 2}
    f = auction.FailedAuctionFamily(d, INST, side)
    assert len(f.ledger(None, q)) > 10
    assert_no_overlap(f.ledger(None, q))
    assert f.custom([q]).net.sum(dtype=float) == pytest.approx(
        sum(t["net"] for t in f.ledger(None, q)), abs=0.01
    )
    seen = 0
    for i, setups in f.found(q):
        near, _, far = f.value(i, 0.68)
        close = f.bars[3][i]
        for s in setups:
            assert close[s.swept] < near <= close[s.t - 1] and s.low < near < far and s.t - s.swept <= 32
            bars = {k: getattr(d, k).copy() for k in "ohlc"}
            for x in bars.values():
                x[i, s.t :] += 777
            again = dict(auction.FailedAuctionFamily(replace(d, **bars), INST, side).found(q))
            assert s in again[i]
            seen += 1
        if seen > 40:
            break
    assert seen > 10


def test_filters_catch_a_planted_edge_and_ignore_noise():
    import pandas as pd

    from quant_ai.lab import confluence

    rng = np.random.default_rng(0)

    def fake(n):
        good, junk = rng.random(n) < 0.4, rng.random(n) < 0.5
        x = pd.DataFrame(
            {
                "net": rng.normal(0, 100, n) + 60 * good,
                "r": 0.0,
                "date": np.datetime64("2016-01-04") + np.arange(n) * 2,
            }
        )
        for c in (*confluence.FILTERS, *confluence.FEATURES):
            x[c] = rng.normal(size=n) if c in confluence.FEATURES else junk
        x["fuera_de_valor"] = good
        x["profundidad"] = good + rng.normal(0, 0.1, n)
        return x

    dev, later = fake(1200), fake(400)
    got = {r["filter"]: r["adds"] for r in confluence.filters(dev, later, (2400, 800), draws=3000)}
    # 3,000 draws cannot reach 0.05/16 by luck alone but can for the planted one.
    assert got.pop("fuera_de_valor") and not any(got.values())
    a = confluence.ablation(dev, later)
    assert [g["group"] for g in a["groups"] if g["adds"]][:1] == ["barrido"] and a["all"][
        "validation_auc"
    ] > 0.55
    assert confluence.auc([1, 2, 3, 4], [0, 0, 1, 1]) == 1 and confluence.auc([1, 1], [0, 1]) == 0.5


def test_context_of_a_trade_only_uses_earlier_days():
    from quant_ai.lab import confluence

    d = joined_days(60, 4)
    q = REFERENCE | {"velas": 1}
    whole = confluence.trades_with_context(IfvgFamily(d, INST), None, q)
    part = confluence.trades_with_context(IfvgFamily(d.take(slice(0, 40)), INST), None, q)
    assert len(part) > 5
    assert part.equals(whole[whole["day"] < 40][part.columns].reset_index(drop=True))


def test_level_names_on_screen_match_their_side():
    from quant_ai.lab.ifvg import shown

    assert (
        shown("mínimos iguales", True) == "máximos iguales"
        and shown("mínimo confirmado", False) == "mínimo confirmado"
    )
