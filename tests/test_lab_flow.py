"""Order flow: known answers for every detector, and proof that nothing changes when later data arrives."""

import struct

import numpy as np
import pandas as pd
import pytest

from quant_ai.lab.flow import bars, depth, detect, features, manage, market, mbo, profile, strategies

NS = 10**9


def tape(rows):
    """rows of (second, price, size, side)."""
    return pd.DataFrame(rows, columns=["ts", "price", "size", "side"]).assign(
        ts=lambda x: (x["ts"] * NS).astype("int64")
    )


def candle_tape(rows):
    """One minute per row: list of (price, buy, sell) in the order traded."""
    out = []
    for m, prints in enumerate(rows):
        step = 50 / max(2 * len(prints), 1)
        for k, (price, buy, sell) in enumerate(prints):
            if buy:
                out.append((m * 60 + 2 * k * step, price, buy, 1))
            if sell:
                out.append((m * 60 + (2 * k + 1) * step, price, sell, -1))
    return bars.build(tape(out), 0, until=len(rows) * 60 * NS)


def noise(n=20_000, seed=0, minutes=200):
    rng = np.random.default_rng(seed)
    price = 4000 + np.cumsum(rng.choice([-1, 0, 0, 1], n))
    return pd.DataFrame({"ts": np.sort(rng.integers(0, minutes * 60 * NS, n)), "price": price, "size": rng.geometric(0.4, n),
                         "side": rng.choice([-1, 1], n)})  # fmt: skip


# ---------------------------------------------------------------- book
def test_twenty_five_bought_of_thirty_three_leaves_eight():
    b = mbo.Book()
    b.apply("A", 1, "A", 100, 20)
    b.apply("A", 2, "A", 100, 13)
    assert b.ask[100] == 33
    b.apply("T", 0, "B", 100, 25)
    assert b.ask[100] == 33  # the trade print alone never changes the book
    for order, size in ((1, 20), (2, 5)):
        b.apply("F", order, "A", 100, size)
    out = b.apply("C", 1, "A", 100, 20) + b.apply("C", 2, "A", 100, 5)
    assert b.ask[100] == 8 and sum(q for k, _, _, q in out if k == "ejecutada") == 25
    assert not [k for k, *_ in out if k == "retirada"]


def test_cancel_modify_and_clear():
    b = mbo.Book()
    b.apply("A", 1, "B", 99, 10)
    assert b.apply("M", 1, "B", 99, 4) == [("retirada", "B", 99, 6)]
    assert b.apply("M", 1, "B", 98, 7) == [("retirada", "B", 99, 4), ("añadida", "B", 98, 7)]
    assert b.best() == (98, None) and 99 not in b.bid
    b.apply("C", 77, "B", 98, 1)
    assert b.unknown == 1 and b.bid == {98: 7}
    b.apply("R", 0, "N", 0, 0)
    assert not b.bid and not b.orders


def test_walk_book_through_levels_and_partial_fill():
    r = mbo.walk_book([(100, 10), (101, 5), (103, 20)], 25)
    assert r["fills"] == [(100, 10), (101, 5), (103, 10)] and r["remaining"] == [(103, 10)]
    assert r["average"] == pytest.approx((1000 + 505 + 1030) / 25) and r["slippage"] == pytest.approx(1.4)
    assert mbo.walk_book([(100, 10)], 12)["unfilled"] == 2
    assert mbo.walk_book([], 5)["average"] is None


def test_reading_a_real_format_file_rebuilds_depth_and_trades(tmp_path):
    day = "2024-06-04"
    open_ns = pd.Timestamp(f"{day} 09:30", tz="America/New_York").value
    rows = [(open_ns - NS, 1, 100, 5, b"A", b"B"), (open_ns - NS, 2, 101, 33, b"A", b"A"), (open_ns + 2 * NS, 0, 101, 25, b"T", b"B"),
            (open_ns + 2 * NS, 2, 101, 25, b"F", b"A"), (open_ns + 2 * NS, 2, 101, 25, b"C", b"A"), (open_ns + 9 * NS, 3, 102, 4, b"A", b"A")]  # fmt: skip
    a = np.zeros(len(rows) + 1, mbo.RECORD)
    a["length"], a["rtype"], a["instrument"] = 14, 160, 7
    for i, (ts, order, price, size, action, side) in enumerate(rows):
        a[i]["ts"], a[i]["order"], a[i]["price"], a[i]["size"], a[i]["action"], a[i]["side"] = (
            ts,
            order,
            price * 250_000_000,
            size,
            action,
            side,
        )
    a[-1]["ts"], a[-1]["instrument"], a[-1]["action"], a[-1]["price"] = (
        open_ns + 10 * NS,
        8,
        b"T",
        10**9,
    )  # another contract
    meta = b"NQM4\x00" + bytes(27)
    path = tmp_path / "x.dbn"
    path.write_bytes(b"DBN\x03" + struct.pack("<I", len(meta)) + meta + a.tobytes())
    got = mbo.process_day(path, day)
    assert got["trades"][["price", "size", "side"]].to_numpy().tolist() == [[101, 25, 1]]
    assert got["depth"][1, 1, :, 0].tolist() == [101, 33] and got["depth"][5, 1, :, 0].tolist() == [101, 8]
    assert got["depth"][-1, 1, 0, :2].tolist() == [101, 102] and got["report"]["symbols"] == ["NQM4"]
    e = got["events"]
    assert e["ejecutada"].sum() == 25 and e["retirada"].sum() == 0
    folder = mbo.save_day(tmp_path, "NQ-x", got)
    again = mbo.load_day(tmp_path, folder.name)
    assert np.array_equal(again["depth"], got["depth"]) and again["events"].equals(e)
    with pytest.raises(KeyError):
        mbo.load_day(tmp_path, "../x")
    path.write_bytes(path.read_bytes()[:-3])
    with pytest.raises(ValueError):
        list(mbo.read_mbo(path))


# ---------------------------------------------------------------- bars
def test_bar_kinds_reconcile_and_prefixes_agree():
    x = noise()
    for kind, size in (
        ("tiempo", 60),
        ("transacciones", 150),
        ("volumen", 400),
        ("rango", 12),
        ("reversión", 6),
    ):
        b = bars.build(x, 0, kind, size)
        n = b.trades.sum()
        assert len(b) > 10 and b.volume.sum() == x["size"][:n].sum() and (b.buy + b.sell == b.volume).all()
        assert np.array_equal(np.add.reduceat(b.cell_volume, b.first[:-1]), b.volume)
        assert (b.l <= np.minimum(b.o, b.c)).all() and (b.h >= np.maximum(b.o, b.c)).all()
        if kind == "rango":
            assert (b.h - b.l <= 12).all()
        if kind == "transacciones":
            assert (b.trades == 150).all()
        part = bars.build(x[:9_000], 0, kind, size)
        whole = b.head(len(part))
        for f in ("o", "h", "l", "c", "buy", "sell", "max_delta", "min_delta", "price", "cell_buy"):
            assert np.array_equal(getattr(part, f), getattr(whole, f)), (kind, f)


def test_trades_without_side_only_count_in_total():
    b = bars.build(tape([(0, 100, 5, 1), (1, 100, 3, 0), (2, 101, 2, -1)]), 0, until=60 * NS)
    assert (b.volume[0], b.buy[0], b.sell[0], b.delta[0], b.max_delta[0], b.min_delta[0]) == (
        10,
        5,
        2,
        3,
        5,
        0,
    )


def test_delta_table_and_cvd_reset():
    b = candle_tape([[(100, 10, 4)], [(101, 1, 9)], [(102, 7, 0)]])
    d = bars.delta_table(b)
    assert d["delta"].tolist() == [6, -8, 7] and d["cvd"].tolist() == [6, -2, 5]
    assert bars.delta_table(b, reset=np.array([True, True, False]))["cvd"].tolist() == [6, -8, -1]
    assert d["delta_pct"][0] == pytest.approx(6 / 14)


def test_imbalances_horizontal_diagonal_stacked_and_zero():
    cells = {
        "price": np.array([100, 101, 102, 103]),
        "buy": np.array([5, 40, 60, 90]),
        "sell": np.array([10, 15, 20, 0]),
    }
    r = bars.imbalances(cells, 3.0, 10, 3)
    assert [(d["price"], d["ratio"]) for d in r["diagonal"] if d["side"] == "compra"] == [
        (101, 4),
        (102, 4),
        (103, 4.5),
    ]
    assert r["stacked"] == [{"side": "compra", "low": 101, "high": 103, "levels": 3}]
    zero = [d for d in r["horizontal"] if d["price"] == 103][0]
    assert zero["ratio"] is None and zero["other"] == 0
    assert not bars.imbalances(cells, 3.0, 100)["horizontal"]
    assert len(bars.imbalances(cells, 1.5, 10)["horizontal"]) >= len(
        bars.imbalances(cells, 4.0, 10)["horizontal"]
    )


def test_large_trades_join_one_order_and_use_only_the_past():
    x = noise(6_000, 1)
    x.loc[4_000, ["size", "side"]] = [500, 1]
    twin = x.loc[[4_000]].assign(price=x["price"][4_000] + 1, size=100)
    x = pd.concat([x[:4_001], twin, x[4_001:]]).reset_index(drop=True)
    big = bars.large_trades(x, 0, 0.99)
    top = big.loc[big["size"].idxmax()]
    assert top["size"] >= 600 and top["levels"] == 2
    part = bars.large_trades(x[:4_500], 0, 0.99)
    assert part[:-1].equals(big[: len(part) - 1])


# ---------------------------------------------------------------- profile
def test_value_area_grows_toward_volume_and_covers_what_it_says():
    p = profile.Profile(100, np.array([1, 2, 10, 30, 20, 5, 2]))
    assert p.poc() == 103 and p.value_area(0.68) == (103, 104)
    assert p.value_area(0.8) == (102, 104) and p.value_area(1.0) == (100, 106)


@pytest.mark.parametrize("centres,shape", [([(50, 12)], "D"), ([(78, 9)], "P"), ([(22, 9)], "b"), ([(22, 7), (78, 7)], "doble"),
                                           ([(15, 5), (50, 5), (85, 5)], "múltiple")])  # fmt: skip
def test_profile_shapes(centres, shape):
    x = np.arange(100)
    v = sum(1000 * np.exp(-0.5 * ((x - m) / s) ** 2) for m, s in centres) + 5
    d = profile.Profile(0, np.round(v)).describe()
    assert d["shape"] == shape
    assert len(d["lvn"]) == len(centres) - 1
    if shape == "doble":
        assert 40 < d["lvn"][0]["price"] < 60


def test_flat_profile_is_thin_and_one_price_does_not_break():
    assert profile.Profile(0, np.full(60, 10)).describe()["shape"] == "delgado"
    assert profile.Profile(5, np.array([9])).describe()["poc"] == 5


def test_merging_migration_and_estimate():
    x = np.arange(100)
    bell = lambda m: profile.Profile(0, np.round(1000 * np.exp(-0.5 * ((x - m) / 8) ** 2)))  # noqa: E731
    assert [g["sessions"] for g in profile.merge_sessions([bell(40), bell(43), bell(80)])] == [[0, 1], [2]]
    a, b = bell(30).describe(), bell(70).describe()
    assert profile.migration(a, b)["bias"] == "alcista" and profile.migration(b, a)["bias"] == "bajista"
    assert profile.migration(a, bell(32).describe())["bias"] == "neutral"
    e = profile.estimated([10, 12], [8, 12], [30, 5])
    assert e.low == 8 and e.volume.tolist() == [10, 10, 10, 0, 5]


def test_developing_profile_matches_a_profile_of_each_prefix():
    b = bars.build(noise(), 0)
    v = profile.developing(b)
    for i in (0, 10, 77, len(b) - 1):
        p = profile.from_bars(b, 0, i + 1)
        assert (v["poc"][i], (v["val"][i], v["vah"][i])) == (p.poc(), p.value_area())
        assert v["vwap"][i] == pytest.approx(p.describe()["vwap"])


# ---------------------------------------------------------------- detectors
def quiet(n, price=100, seed=0):
    rng = np.random.default_rng(seed)
    out, p = [], price
    for _ in range(n):
        up = rng.random() < 0.5
        q = int(rng.integers(20, 40))
        prints = [(p + k, q if up else q - 6, q - 6 if up else q) for k in ((0, 1, 2) if up else (2, 1, 0))]
        out.append(prints)
    return out


def kinds(found, kind):
    return [e for e in found if e.kind == kind]


def test_effort_and_result_classes():
    base = quiet(40)
    cases = {"A": [(100, 300, 0), (105, 300, 0), (112, 300, 0)], "B": [(100, 0, 500), (99, 0, 500), (100, 0, 500)],
             "C": [(100, 1, 0), (112, 1, 0)], "D": [(101, 1, 0)]}  # fmt: skip
    for name, prints in cases.items():
        assert detect.effort_result(candle_tape([*base, prints]))["class"].iloc[-1] == name, name


def test_absorption_points_against_the_aggressors_only_when_price_holds():
    base = quiet(40)
    held = [[(101, 10, 40), (98, 10, 400), (97, 20, 600), (99, 30, 10)]] * 2 + [
        [(99, 10, 40), (97, 20, 700), (100, 60, 0), (101, 60, 0)]
    ]
    e = kinds(detect.absorption(candle_tape([*base, *held])), "absorción")
    assert e and e[-1].side == 1 and e[-1].known == 42 and e[-1].low == 97 and e[-1].measures["delta"] < 0
    fell = [[(101, 0, 400), (90, 0, 400)], [(90, 0, 400), (80, 0, 400)], [(80, 0, 400), (70, 0, 400)]]
    assert not [x for x in detect.absorption(candle_tape([*base, *fell])) if x.known >= 40]


def test_exhaustion_needs_weaker_push_and_an_answer():
    base = quiet(30)
    push = [
        [(103, 90, 0), (106, 90, 0)],
        [(105, 20, 30), (104, 20, 30)],
        [(105, 5, 1), (107, 4, 1)],
        [(107, 1, 20), (104, 1, 30)],
    ]
    e = detect.exhaustion(candle_tape([*base, *push]))
    assert [(x.side, x.known) for x in e if x.known >= 30] == [(-1, 33)]
    push[2] = [(105, 200, 1), (107, 200, 1)]
    assert not [x for x in detect.exhaustion(candle_tape([*base, *push])) if x.known >= 30]


def test_initiative_breaks_the_range_with_volume():
    e = detect.initiative(candle_tape([*quiet(40), [(102, 300, 0), (106, 300, 0), (112, 300, 5)]]))
    assert [(x.side, x.known) for x in e][-1] == (1, 40)


def test_divergence_price_up_delta_down():
    rows = [*quiet(25), [(103, 1, 200), (108, 1, 0)]]
    e = [x for x in detect.divergence(candle_tape(rows)) if x.known == 25]
    assert [x.side for x in e] == [-1]


def test_trapped_sellers_release_upward():
    wide = [[(100, 20, 15), (110, 15, 20), (103, 20, 20)] for _ in range(40)]
    stuck = [[(105, 10, 200), (104, 10, 200), (105, 10, 100)]] * 6
    e = detect.trapped(candle_tape([*wide, *stuck, [(105, 50, 0), (109, 90, 0)]]))
    assert [(x.side, x.known) for x in e if x.known >= 40] == [(1, 46)]
    down = detect.trapped(
        candle_tape([*wide, *stuck, [(104, 0, 50), (80, 0, 90)], [(99, 50, 0), (109, 90, 0)]])
    )
    assert not [x for x in down if x.side == 1 and x.known >= 40]


def test_finished_auction_at_a_tested_edge():
    legs = [(100, 103, 105), (105, 107, 110), (110, 107, 105), (105, 103, 100)] * 8 + [(100, 103, 105)]
    swing = [[(p, 20, 20) for p in leg] for leg in legs]
    last = [(108, 5, 60), (107, 5, 60), (110, 2, 0), (109, 5, 60), (106, 5, 60)]
    e = detect.finished_auction(candle_tape([*swing, last]))
    assert [(x.side, x.known) for x in e if x.known == 33] == [(-1, 33)] and e[-1].measures["targets"][
        "extremo opuesto"
    ] == 100
    full = [(108, 5, 60), (107, 5, 60), (110, 80, 0), (109, 5, 60), (106, 5, 60)]
    assert not [x for x in detect.finished_auction(candle_tape([*swing, full])) if x.known == 33]


def test_failed_auction_and_acceptance_are_different():
    value = {"val": 100, "vah": 110, "poc": 105}
    go = lambda prices: detect.failed_auction(candle_tape([[(p, 10, 12)] for p in prices]), value)  # noqa: E731
    e = go([105, 98, 97, 103])
    assert [(x.kind, x.side, x.known) for x in e] == [("subasta fallida", 1, 3)] and e[0].measures[
        "targets"
    ] == {"POC": 105.0, "lado opuesto": 110.0}
    e = go([105, *[97] * 25, 103, 105, 112, 108])
    assert [(x.kind, x.side, x.known) for x in e] == [
        ("aceptación fuera de valor", -1, 10),
        ("subasta fallida", -1, 29),
    ]


def two_areas():
    area = lambda a, b, buy, sell: [(p, buy, sell) for p in range(a, b)]  # noqa: E731
    first = [area(100, 105, 20, 19)] * 20
    move = [area(105, 116, 16, 1), area(116, 128, 16, 1)]
    second = [area(128, 133, 24, 23)] * 12 + [area(130, 137, 24, 8)]
    back = [area(131, 135, 3, 5)[::-1], area(129, 133, 3, 5)[::-1], area(128, 131, 3, 5)[::-1]]
    return [*first, *move, *second, *back, area(128, 134, 9, 1)]


def test_double_distribution_and_lvn_retest():
    b = candle_tape(two_areas())
    t = detect.Thresholds(range_bars=20, lvn_away=0.05)
    e = detect.double_distribution(b, t, step=1)
    assert e and e[-1].side == 1 and e[-1].known == len(b) - 1 and 104 < e[-1].low <= e[-1].high < 128
    # A pullback on heavy selling is not the setup.
    rows = two_areas()
    rows[-4:-1] = [
        [(132, 5, 400), (128, 5, 400)],
        [(128, 5, 400), (124, 5, 400)],
        [(124, 5, 400), (122, 5, 400)],
    ]
    assert not [
        x for x in detect.double_distribution(candle_tape(rows), t, step=1) if x.known == len(rows) - 1
    ]
    more = [*two_areas()[:-4], [(130, 5, 9), (118, 5, 9)], [(118, 50, 5), (129, 50, 5)]]
    hit = detect.low_volume_nodes(candle_tape(more), t, step=1)
    assert ("LVN rechazado", 1) in {(x.kind, x.side) for x in hit}
    lost = [*two_areas()[:-4], [(130, 5, 9), (118, 5, 9)], [(118, 5, 50), (103, 5, 50)]]
    assert ("LVN aceptado", -1) in {
        (x.kind, x.side) for x in detect.low_volume_nodes(candle_tape(lost), t, step=1)
    }


@pytest.mark.parametrize("seed", range(3))
def test_replay_no_detector_repaints(seed):
    """Running on what was known after n bars gives exactly the events known by then."""
    b = bars.build(noise(30_000, seed), 0)
    value = {"val": int(np.quantile(b.c, 0.3)), "vah": int(np.quantile(b.c, 0.7)), "poc": int(np.median(b.c))}
    whole = detect.scan(b, value)
    assert len({e.kind for e in whole}) >= 5
    for n in (40, 73, 120, 161, len(b) - 1):
        assert detect.scan(b.head(n), value) == [e for e in whole if e.known < n]
        assert detect.effort_result(b.head(n))["class"].equals(detect.effort_result(b)["class"][:n])
        old = features.compute(b.head(n))
        pd.testing.assert_frame_equal(old, features.compute(b)[:n])


def test_outcomes_and_precision_are_measured_after_the_event():
    b = candle_tape([[(100 + k, 5, 4)] for k in range(40)])
    e = [detect.Event("x", 1, 10, 9, 0, 0, {}), detect.Event("x", 1, 38, 9, 0, 0, {})]
    assert detect.outcomes(b, e, (5,)) == [{5: 5.0}, {5: None}]
    p = detect.precision(b, e, 5, cost_ticks=4)[0]
    assert (p["events"], p["hit"], p["base_hit"]) == (1, 1.0, 1.0)


# ---------------------------------------------------------------- depth
def book(seconds, bid=1000, size=10, levels=20):
    d = np.zeros((seconds, 2, 2, levels), np.int32)
    d[:, 0, 0], d[:, 1, 0] = bid - np.arange(levels), bid + 1 + np.arange(levels)
    d[:, :, 1] = size
    return d


def no_events():
    return pd.DataFrame(
        {"bucket": [0], "side": ["B"], "price": [0], "añadida": [0], "retirada": [0], "ejecutada": [0]}
    )


def test_imbalance_path_and_incomplete_books():
    d = book(400)
    d[200:, 0, 1] = 30
    d[300:, 1, 1, 4] = 0
    x = depth.imbalance(d, 5)
    assert (
        x[0] == 0
        and x[250] == pytest.approx(0.5)
        and np.isnan(x[350])
        and depth.imbalance(d, 3)[350] == pytest.approx(0.5)
    )
    p = depth.path(d, 5)
    assert p["path"][[0, 250, 350]].tolist() == ["equilibrado", "más fácil hacia arriba", "incompleto"]
    assert (
        depth.cost_to_move(d[0], 3) == {"abajo": 30, "arriba": 30}
        and depth.cost_to_move(d[0], 50)["arriba"] is None
    )


def wall(at=8, seconds=900):
    d = book(seconds)
    d[310:, 0, 1, at] = 200
    return d, 1000 - at


def test_large_level_that_leaves_before_contact_is_withdrawn():
    d, p = wall()
    d[400:, 0, 1, 8] = 10
    r = depth.behaviour(d, no_events())
    assert (
        r[["price", "kind", "contact"]].to_numpy().tolist()[0] == [p, "retirada", False]
        and r["known"][0] == 400
    )
    d[401:, 0, 1, 5] = 200
    assert depth.behaviour(d, no_events())["kind"][0] == "reubicada (candidata)"


def test_level_that_trades_is_absorbing_replenished_consumed_or_broken():
    def run(executed, added, passes):
        d, p = wall()
        for s in range(400, 900):
            bid = p if s < 450 else (p - 3 if passes else 1000)
            d[s, 0, 0], d[s, 1, 0] = bid - np.arange(20), bid + 1 + np.arange(20)
            d[s, 0, 1] = np.where(d[s, 0, 0] == p, 200, 10)
        e = pd.DataFrame(
            {
                "bucket": [82],
                "side": ["B"],
                "price": [p],
                "añadida": [added],
                "retirada": [0],
                "ejecutada": [executed],
            }
        )
        r = depth.behaviour(d, e)
        return r[r["price"] == p]["kind"].iloc[0]

    assert run(250, 10, False) == "absorbente" and run(300, 280, False) == "reposición"
    assert run(190, 0, True) == "consumida" and run(20, 0, True) == "ruptura"


def test_depth_stories_do_not_change_with_later_data():
    rng = np.random.default_rng(3)
    d = book(1500)
    d[:, :, 1] = rng.integers(1, 20, (1500, 2, 20))
    for _ in range(60):
        s, k, side = rng.integers(300, 1400), rng.integers(2, 19), rng.integers(0, 2)
        d[s : s + rng.integers(5, 120), side, 1, k] = 150
    whole = depth.behaviour(d, no_events())
    part = depth.behaviour(d[:1000], no_events())
    cols = [c for c in whole if c != "move_after_60s"]  # measured afterwards on purpose, for evaluation
    assert len(part) > 5
    old = whole[whole["known"] < 996][cols].reset_index(drop=True)
    pd.testing.assert_frame_equal(part[part["known"] < 996][cols].reset_index(drop=True), old)


# ---------------------------------------------------------------- management and markets
def path(prices):
    return candle_tape([[(p, 5, 4)] if isinstance(p, int) else [(q, 5, 4) for q in p] for p in prices])


def test_management_rules_and_the_stop_never_widens():
    up = path([100, 100, (100, 106), (106, 112), (112, 118), (118, 104), (104, 90)])
    fixed = manage.manage(up, 1, 1, 94, 130)
    assert (fixed["reason"], fixed["exit"], fixed["r"]) == ("stop", 93, pytest.approx(-7 / 6))
    e = [detect.Event("iniciativa", 1, 3, 3, 106, 112, {}), detect.Event("absorción", 1, 4, 4, 112, 114, {})]
    even = manage.manage(up, 1, 1, 94, 130, "equilibrio por iniciativa", e)
    assert (even["exit"], even["stops"]) == (99, [(1, 94), (4, 100)])
    assert manage.manage(up, 1, 1, 94, 130, "detrás de absorciones", e)["stops"][-1] == (5, 110)
    half = manage.manage(up, 1, 1, 94, 130, "parcial")
    assert half["partial"] == 3 and half["ticks"] == (6 - 7) / 2
    large = pd.DataFrame({"ts": [2 * 60 * NS + 1], "side": [1], "price": [103.0]})
    assert manage.manage(up, 1, 1, 94, 130, "detrás de ejecuciones grandes", large=large)["stops"][-1] == (
        3,
        101,
    )
    out = manage.manage(
        up, 1, 1, 94, 130, "salir por absorción contraria", [detect.Event("absorción", -1, 3, 3, 0, 0, {})]
    )
    assert (out["reason"], out["exit_bar"], out["exit"]) == ("absorción contraria", 4, 111)
    slow = path([100] * 20)
    assert manage.manage(slow, 1, 1, 94, 130, "salir sin continuación")["exit_bar"] == 11
    b, rng = bars.build(noise(20_000, 8), 0), np.random.default_rng(1)
    found, big = detect.scan(b), bars.large_trades(noise(20_000, 8), 0, 0.9)
    for rule in manage.RULES:
        for i in rng.integers(20, 150, 25):
            for side in (1, -1):
                r = manage.manage(
                    b, int(i), side, float(b.o[i] - side * 8), float(b.o[i] + side * 16), rule, found, big
                )
                assert (np.diff([side * s for _, s in r["stops"]]) > 0).all() and r["exit_bar"] >= i
    with pytest.raises(ValueError):
        manage.manage(b, 30, 1, float(b.o[30] + 1), 0)


def test_markets_only_see_bars_that_ended_and_mark_stale_values():
    f = lambda c: pd.DataFrame({"end": np.arange(1, 4) * 60 * NS, "close": c})  # noqa: E731
    x = market.align([60 * NS, 119 * NS, 180 * NS, 900 * NS], {"NQ": f([1, 2, 3.0]), "ES": f([4, 5, 6.0])})
    assert x["NQ"].tolist()[:3] == [1, 1, 3] and np.isnan(x["NQ"][3])
    rng = np.random.default_rng(0)
    es = rng.normal(0, 1e-3, 400)
    nq = np.r_[0, 0, es[:-2]] + rng.normal(0, 1e-5, 400)
    raw = pd.DataFrame(
        {"NQ": np.exp(np.cumsum(nq)), "ES": np.exp(np.cumsum(es)), "ZN": np.exp(-np.cumsum(es))}
    )
    c = market.context(raw)
    assert c["index_leads_by"].dropna().eq(2).all() and c["lead_strength"].iloc[-1] > 0.9
    assert set(c["mood"].dropna()) <= {"aversión al riesgo", "apetito por riesgo", "mixto"}
    pd.testing.assert_frame_equal(market.context(raw[:250]), c[:250])


def test_missing_order_book_is_flagged_and_never_filled():
    x = features.compute(bars.build(noise(5_000), 0))
    names = [n for n, (tier, _) in features.DEFINITIONS.items() if tier == 3]
    assert x[names].isna().all().all() and not x[[f"tiene_{n}" for n in names]].any().any()
    assert x["delta"].notna().all()
    status = {r["id"]: r["status"] for r in strategies.catalog(3)}
    assert status["A"] == "PROBADA" and all(status[k] == "FALTAN DATOS" for k in "CDEGHIJ")
