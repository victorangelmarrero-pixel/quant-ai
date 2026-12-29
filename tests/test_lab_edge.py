"""Order-flow edge engine: known answers, no look-ahead, honest execution, and no discoveries in pure noise."""

import gzip
import json

import numpy as np
import pandas as pd
import pytest

from quant_ai.lab.flow import mbo
from quant_ai.lab.flow.edge import (
    classify,
    collect,
    context,
    execute,
    features,
    latency,
    measure,
    models,
    study,
    tape,
)
from quant_ai.lab.flow.edge.features import NAMES, Day, L
from quant_ai.lab.store import clean

NS = 10**9


def make_day(name="X 1", seconds=1500, rate=40, seed=0, push=0.0, spread=2, wait=0.0):
    """Random book. With `push`, the best-offer imbalance moves the price `wait` seconds later."""
    rng = np.random.default_rng(seed)
    n = seconds * rate
    ts = np.sort(rng.choice(seconds * 1000, n, replace=False)).astype(np.int64) * 1_000_000 + 1
    lean = np.repeat(rng.choice([-1, 1], n // rate + 1), rate)[:n]
    qb = rng.integers(1, 20, (L, n)) + 30 * (lean > 0) * (push > 0)
    qa = rng.integers(1, 20, (L, n)) + 30 * (lean < 0) * (push > 0)
    late = np.maximum(np.searchsorted(ts, ts - int(wait * NS), side="right") - 1, 0)
    step = rng.choice([-1, 0, 0, 0, 0, 0, 0, 1], n) + (rng.random(n) < push) * lean[late]
    bid = 10_000 + np.cumsum(step)
    ask = bid + spread
    k = np.sort(rng.choice(n, n // 4, replace=False))
    side = rng.choice([-1, 1], len(k)).astype(np.int8)
    down = np.arange(L)[:, None]
    flows = {f: np.cumsum(rng.integers(0, 3, n)) for f in tape.FLOWS}
    return Day(name, ts, bid, ask, qb, qa, bid - down, ask + down, flows, ts[k] + 1, np.where(side > 0, ask[k], bid[k]), rng.integers(1, 5, len(k)), side, 0, seconds * NS, 0.25)


# ---------------------------------------------------------------- the imbalance itself
def test_ofi_follows_the_published_formula_on_every_kind_of_change():
    b, qb = [100, 100, 101, 101, 100], [10, 14, 5, 5, 8]
    a, qa = [102, 102, 102, 103, 103], [7, 7, 9, 4, 1]
    want = [0]
    for i in range(1, 5):
        want.append((b[i] >= b[i - 1]) * qb[i] - (b[i] <= b[i - 1]) * qb[i - 1] - (a[i] <= a[i - 1]) * qa[i] + (a[i] >= a[i - 1]) * qa[i - 1])
    assert want == [0, 4, 3, 9, -2]  # more bid, better bid, ask lifted, bid lost and ask thinner
    assert tape.ofi(b, qb, a, qa).tolist() == want
    assert tape.ofi(np.array(b), np.array(qb, float), np.array(a), np.array(qa, float)).dtype.kind == "f"


def test_best_five_levels_match_a_full_sort_through_random_orders():
    rng, book = np.random.default_rng(1), mbo.Book()
    touch, alive = tape.Touch(book), {}
    for k in range(6000):
        if alive and rng.random() < 0.5:
            order = int(rng.choice(list(alive)))
            s, p, q = alive.pop(order)
            if rng.random() < 0.3:
                new = (s, p + int(rng.integers(-2, 3)), int(rng.integers(1, 9)))
                alive[order] = new
                got = book.apply("M", order, *new)
            else:
                got = book.apply("C", order, s, p, q)
        else:
            s = "B" if rng.random() < 0.5 else "A"
            alive[k] = (s, int(rng.integers(60, 100) if s == "B" else rng.integers(101, 141)), int(rng.integers(1, 9)))
            got = book.apply("A", k, *alive[k])
        for _, side, p, _ in got:
            touch.saw(0 if side == "B" else 1, p)
        touch.refresh()
        full = book.top(L)
        assert [list(touch.levels[0][0]), list(touch.levels[0][1])] == full[0].tolist()
        assert [list(touch.levels[1][0]), list(touch.levels[1][1])] == full[1].tolist()


def test_building_a_tape_from_a_real_format_file(tmp_path):
    day = "2024-06-04"
    start = pd.Timestamp(f"{day} 09:30", tz="America/New_York").value
    rows = [(start - NS, 1, 100, 5, b"A", b"B", 128), (start - NS, 2, 101, 33, b"A", b"A", 128), (start + NS, 0, 101, 25, b"T", b"B", 0),
            (start + NS, 2, 101, 25, b"F", b"A", 0), (start + NS, 2, 101, 25, b"C", b"A", 128), (start + 2 * NS, 1, 100, 2, b"C", b"B", 128)]  # fmt: skip
    a = np.zeros(len(rows), mbo.RECORD)
    a["length"], a["rtype"], a["instrument"] = mbo.RECORD.itemsize // 4, 160, 7
    for i, (ts, order, price, size, action, side, flags) in enumerate(rows):
        a[i]["ts"], a[i]["order"], a[i]["price"], a[i]["size"], a[i]["action"], a[i]["side"], a[i]["flags"] = ts, order, price * 250_000_000, size, action, side, flags
    path = tmp_path / "x.dbn"
    path.write_bytes(b"DBN\x01" + (0).to_bytes(4, "little") + a.tobytes())
    s, t, r = tape.build(path, day, instrument=7)
    assert s["qa0"].tolist() == [8, 8] and s["qb0"].tolist() == [5, 3]
    assert s["fil_a"].tolist() == [25, 25] and s["can_a"].tolist() == [0, 0] and s["can_b"].tolist() == [0, 2]  # a fill is not a cancellation
    assert t[["price", "size", "side"]].values.tolist() == [[101, 25, 1]] and r["volume"] == 25


# ---------------------------------------------------------------- nothing sees the future
def test_signals_and_context_do_not_change_when_the_future_is_cut_off():
    d = make_day(seconds=900)
    cut = 700 * NS
    k, j = np.searchsorted(d.ts, cut, "right"), np.searchsorted(d.tts, cut, "right")
    early = Day(d.name, d.ts[:k], d.bid[:k], d.ask[:k], d.qb[:, :k], d.qa[:, :k], d.pb[:, :k], d.pa[:, :k], {f: v[:k] for f, v in d.flows.items()},
                d.tts[:j], d.tprice[:j], d.tsize[:j], d.tside[:j], 0, cut, 0.25)  # fmt: skip
    t, X, e = features.compute(d)
    t2, X2, e2 = features.compute(early)
    assert len(NAMES) == 45 and np.isfinite(X).all()
    np.testing.assert_allclose(X[:, : len(t2)], X2, rtol=1e-5, atol=1e-5)
    a, b = context.compute(d, t, e, (10_100, 9_900)), context.compute(early, t2, e2, (10_100, 9_900))
    for name in a:
        np.testing.assert_allclose(a[name][: len(t2)], b[name], rtol=1e-6, atol=1e-6, err_msg=name)


def test_one_event_at_a_time_gives_the_same_ofi_as_the_batch():
    d = make_day(seconds=700)
    live = features.Live(10)
    path = np.array([live.update(*map(int, x)) for x in zip(d.ts, d.bid, d.qb[0], d.ask, d.qa[0], strict=True)])
    t = d.ts[d.ts > 300 * NS][::50]
    c = np.concatenate([[0], np.cumsum(tape.ofi(d.bid, d.qb[0], d.ask, d.qa[0]))])
    batch = c[np.searchsorted(d.ts, t, "right")] - c[np.searchsorted(d.ts, t - 10 * NS, "right")]
    assert (path[np.searchsorted(d.ts, t)] == batch).all()


def test_future_moves_start_at_the_delay_and_stop_at_the_close():
    d = make_day(seconds=700)
    t = d.grid()[:50]
    h = {"ms": 1000, "jumps": None}
    want = [d.mid[d.ts <= x + 1_250_000_000][-1] - d.mid[d.ts <= x + 250_000_000][-1] for x in t]
    assert measure.future(d, t, h, 250_000_000).tolist() == want
    assert np.isnan(measure.future(d, np.array([d.end - NS // 2]), h)).all()
    first = measure.future(d, t, {"ms": None, "jumps": 1})
    assert (first != 0).all() and first[0] == d.jump_mid[d.jump_ts > t[0]][0] - d.mid[d.at(t[0])]


# ---------------------------------------------------------------- execution
def flat_day(bid, ask, ts, trades=()):
    n = len(ts)
    five = lambda x: np.tile(np.asarray(x), (L, 1))  # noqa: E731
    tr = np.array(trades, float).reshape(-1, 4)
    return Day("X 1", np.array(ts, np.int64) * NS, np.array(bid), np.array(ask), five([5] * n), five([5] * n), five(bid), five(ask), {},
               (tr[:, 0] * NS).astype(np.int64), tr[:, 1], tr[:, 2], tr[:, 3].astype(int), 0, 100 * NS, 0.25)  # fmt: skip


def test_market_orders_pay_the_spread_found_on_arrival_and_never_overlap():
    d = flat_day([10, 11, 15], [12, 13, 17], [0, 2, 6])
    t, side = np.array([1, 2, 5, 7], np.int64) * NS, np.array([1, 1, -1, -1])
    r = execute.taker(d, t, side, NS, 5 * NS)
    assert r["signal"].tolist() == [NS, 7 * NS]  # the ones at 2 and 5 seconds come while the first is open
    assert r["entry"][0] == 2 * NS and r["buy_sell"][0] == 15 - 13 and r["gross"][0] == 4
    assert r["buy_sell"][1] == -2 and execute.overlapping(r) == 0
    assert execute.net_ticks(r, "NQ")[0] == pytest.approx(2 - 0.9)


def test_limit_orders_wait_behind_the_whole_queue():
    quotes = ([10, 10], [12, 12], [0, 50])
    one = lambda trades: execute.maker(flat_day(*quotes, trades), np.array([NS]), np.array([1]), 0, 3 * NS)  # noqa: E731
    assert len(one([(2, 10, 5, -1)])[0]) == 0  # exactly the five ahead of us: not ours yet
    r, sent = one([(2, 10, 5, -1), (4, 10, 1, -1)])
    assert sent == 1 and r["entry"][0] == 4 * NS and r["buy_sell"][0] == 0
    assert len(one([(4, 10, 9, 1)])[0]) == 0  # buyers do not fill a resting buy
    assert one([(3, 9, 1, -1)])[0]["entry"][0] == 3 * NS  # traded through our price
    assert len(one([(12, 10, 50, -1)])[0]) == 0  # after the ten-second limit


def test_bigger_orders_walk_the_levels_and_leave_the_rest_unfilled():
    d = flat_day([10], [12], [0])
    d.pa = d.pa + np.arange(L)[:, None]
    d.pb = d.pb - np.arange(L)[:, None]
    assert execute.size_cost(d, np.array([NS]), 5) == {"quantity": 5, "extra_ticks": 0.0, "filled": 1.0}
    r = execute.size_cost(d, np.array([NS]), 50)
    assert r["extra_ticks"] == 2.0 and r["filled"] == 0.5


# ---------------------------------------------------------------- statistics
def test_rank_correlation_by_blocks_adds_up_and_ties_share_their_rank():
    x = np.array([[3.0, 1, 1, 7]])
    assert np.allclose(measure.ranks(x)[0] * np.sqrt(1.125) + 2.5, [3, 1.5, 1.5, 4])
    rng = np.random.default_rng(0)
    a = rng.normal(size=(1, 6000))
    y = a[0] + rng.normal(size=6000)
    c = measure.by_block(measure.ranks(a), measure.ranks(y)[0])
    assert c.shape == (1, 2)
    assert c.mean() == pytest.approx(pd.Series(a[0]).rank().corr(pd.Series(y).rank()), abs=1e-5)


def test_benjamini_hochberg_known_answer():
    assert measure.benjamini_hochberg(np.array([0.01, 0.04, 0.03, 0.5])).round(4).tolist() == [0.04, 0.0533, 0.0533, 0.5]


def test_half_life_change_point_and_information():
    assert measure.half_life([0, 10, 50, 100], [4, 3, 1, 0]) == pytest.approx(30)
    assert measure.half_life([0, 10], [4, 3]) is None and measure.half_life([0, 10], [-1, 0]) is None
    rng = np.random.default_rng(0)
    assert measure.change_point(np.r_[rng.normal(0, 1, 40), rng.normal(3, 1, 40)])["p"] < 0.01
    assert measure.change_point(rng.normal(0, 1, 80))["p"] > 0.05
    x = rng.normal(size=20_000)
    e = np.quantile(x, np.arange(0.1, 1, 0.1))
    assert measure.mutual_information(x, x, e) > 0.8 and abs(measure.mutual_information(x, rng.normal(size=20_000), e)) < 0.005


def test_linear_models_recover_known_weights_and_folds_are_purged():
    rng = np.random.default_rng(0)
    z = rng.normal(size=(4, 8000)).astype(np.float32)
    y = 2 * z[0] - z[1] + rng.normal(size=8000)
    for kind in ("mínimos cuadrados", "ridge", "lasso"):
        assert models.fit(z, y, kind, 50)["w"] == pytest.approx([2, -1, 0, 0], abs=0.06)
    w = models.fit(z, np.sign(y), "logística", 50)["w"]
    assert w[0] > 0 > w[1] and abs(w[2]) < 0.15
    for keep, part in models.folds(100, 7):
        used = np.flatnonzero(keep)
        assert np.abs(used[:, None] - part[None]).min() > 7


# ---------------------------------------------------------------- the whole plan
LATE = {"realistic_ms": 100.0, "pessimistic_ms": 200.0}


@pytest.fixture(scope="module")
def planted():
    d = study.Sample.of([make_day("X 1", 3300, seed=1, push=0.15, wait=1.0)])
    return d, study.explore("X", "NQ", d, study.Sample.of([make_day("X 2", 3300, seed=2, push=0.15, wait=1.0)]), LATE)


def test_a_planted_signal_is_found_and_repeats(planted):
    design, r = planted
    row = next(s for s in r["signals"] if s["name"] == "desbalance_mejor")
    assert row["first_pass"] and r["tests"]["familywise_p"] == pytest.approx(1 / 8)  # beats all seven rotations of ten blocks
    best = row["horizons"][row["best"]]
    assert best["r2"] > 0.02 and best["hit"] > 0.6
    c = study.confirm(r, study.Sample.of([make_day("X 3", 3300, seed=3, push=0.15, wait=1.0)]), design)
    assert any(x["ok"] for x in c["signals"]["desbalance_mejor"])
    third = study.Sample.of([make_day("X 3", 3300, seed=3, push=0.15, wait=1.0)])
    test = study.Sample.of([make_day("X 2", 3300, seed=2, push=0.15, wait=1.0)])
    found = study.by_context(json.loads(json.dumps(clean(r))), design, test, third)
    assert "desbalance_mejor" not in found  # it already predicts in general
    tag, why = classify.label(row, c["signals"], r["simulations"], r["luck"], 3)
    assert tag != "VALIDATED EXECUTABLE EDGE" and why  # three days can never validate


def test_pure_noise_gives_no_signals():
    r = study.explore("X", "NQ", study.Sample.of([make_day("X 1", 3300, seed=11)]), study.Sample.of([make_day("X 2", 3300, seed=12)]), LATE)
    found = [s["name"] for s in r["signals"] if s["first_pass"]]
    assert len(found) <= 2, found
    assert all((v["test_real"]["net"] or -1) < 0 for v in r["simulations"] if v["mode"] == "taker" and v["test_real"]["trades"] > 200)


def test_labels_follow_the_written_order():
    h = {"enough": True, "t_design": 1.0}
    base = {"name": "s", "available": True, "needs": "libro", "horizons": [h], "first_pass": False, "explains_r2": 0.4}
    luck = {"pbo": 0.01, "deflated_sharpe": 0.99}
    get = lambda row, sims=(), days=3, res=None: classify.label(row, res, list(sims), luck, days)[0]  # noqa: E731
    assert get(base) == "EXPLANATORY ONLY"  # explaining never counts as predicting
    assert get(base | {"explains_r2": 0.01}) == "STATISTICALLY INSIGNIFICANT"
    assert get(base | {"available": False}) == "INSUFFICIENT DATA"
    p = base | {"first_pass": True}
    assert get(p, res={"s": [{"ok": False}]}) == "OVERFITTED"
    bad, good = {"net": -1, "t": -9, "gross": 0.2, "cost": 1.2}, {"net": 2.0, "t": 5, "gross": 3.0, "cost": 1.0}
    v = {"signal": "s", "mode": "taker"}
    assert get(p, [v | {"test_real": bad, "test_0": bad}]) == "NEGATIVE AFTER COSTS"
    assert get(p, [v | {"test_real": bad, "test_0": good}]) == "PREDICTIVE BUT TOO FAST TO EXECUTE"
    win = [v | {"test_real": good, "test_0": good, "reserve_real": good}]
    lost = [v | {"test_real": good, "test_0": good, "reserve_real": bad}]
    assert get(p, lost, res={"s": [{"ok": True}]}) == "REJECTED"  # won the test day only
    assert get(p, win) == "INSUFFICIENT DATA" and get(p, win, 80) == "VALIDATED EXECUTABLE EDGE"


def test_decline_needs_enough_days():
    few = classify.deteriorating([(f"{i:03}", 1.0) for i in range(10)])
    assert few["windows"] == {"7": None, "30": None, "90": None} and not few["falling"]
    rng = np.random.default_rng(0)
    r = classify.deteriorating([(f"{i:03}", (1.0 if i < 30 else 0.2) + rng.normal(0, 0.1)) for i in range(60)])
    assert r["windows"]["30"]["falling"] and r["falling"]


# ---------------------------------------------------------------- recording and delay
def test_recordings_survive_a_cut_and_delay_needs_a_checked_clock(tmp_path):
    at = pd.Timestamp("2026-12-25T00:00:00.100Z").value
    lines = [[at, "coinbase", {"type": "match", "time": "2026-12-25T00:00:00.000Z"}], [at, "reloj", {"venue": "coinbase", "trip": 0.08, "ok": True}]]
    whole = tmp_path / "a.jsonl.gz"
    with gzip.open(whole, "wt") as f:
        f.write("\n".join(map(json.dumps, lines)) + "\n[17982")
    assert list(collect.replay(whole)) == lines
    assert latency.network([whole])["arrival_ms"] == {}
    lines.append([at, "reloj", {"venue": "ntp", "offset": -0.01, "error": 0.02}])
    with gzip.open(whole, "wt") as f:
        f.write("\n".join(map(json.dumps, lines)))
    r = latency.network([whole])
    assert r["arrival_ms"]["coinbase operaciones"]["p50"] == pytest.approx(90)
    assert latency.total(r, {"total": {"p50": 1, "p95": 2}})["realistic_ms"] == pytest.approx(131)


# ---------------------------------------------------------------- halts and heavier models
def test_nothing_fills_while_the_book_is_crossed():
    n = 40
    ts = np.arange(n) * NS
    states = pd.DataFrame({"ts": ts} | {f"{s}{i}": np.full(n, v) for i in range(L) for s, v in (("pb", 10 - i), ("qb", 5), ("pa", 12 + i), ("qa", 5))})
    states.loc[10:14, "pb0"] = 90  # five seconds with the bid far above the ask
    trades = pd.DataFrame({"ts": [NS], "price": [10], "size": [1], "side": [1]})
    d = features.from_tape("X", states, trades, {"start": 0, "end": n * NS, "tick": 0.25})
    assert d.closed == ((10 * NS, 15 * NS),) and (d.ask > d.bid).all()
    r = execute.taker(d, np.array([9 * NS, 11 * NS]), np.array([1, 1]), 0, 2 * NS)
    assert r["entry"].tolist() == [9 * NS] and r["exit"].tolist() == [15 * NS]  # the exit waits for the reopening
    r = execute.taker(d, np.array([11 * NS]), np.array([1]), 0, 2 * NS)
    assert (r["entry"][0], r["exit"][0], r["buy_sell"][0]) == (15 * NS, 17 * NS, -2)


@pytest.mark.parametrize("kind", models.trees.KINDS)
def test_heavier_models_learn_a_curve_and_find_nothing_in_noise(kind):
    rng = np.random.default_rng(0)
    z = rng.normal(size=(5, 20_000)).astype(np.float32)
    y = np.where(z[0] > 0, z[1], -z[1]) + rng.normal(size=20_000)  # no straight line can see this
    m = models.fit(z[:, :15_000], y[:15_000], kind, 100)
    assert measure.r2(models.score(m, z[:, 15_000:]), y[15_000:], 0) > 0.1
    noise = rng.normal(size=20_000)
    m = models.fit(z[:, :15_000], noise[:15_000], kind, 100)
    assert measure.r2(models.score(m, z[:, 15_000:]), noise[15_000:], 0) < 0.002


def test_halves_use_every_stretch_once_and_in_order():
    from dataclasses import dataclass

    from quant_ai.lab.flow.edge import sources

    @dataclass
    class Piece:
        name: str
        start: int
        end: int

    block = 300 * 10**9
    days = [Piece("a", 0, 3 * block), Piece("b", 5 * block, 15 * block), Piece("c", 17 * block, 24 * block)]
    first, second = sources.halves(days)
    size = lambda ds: sum(d.end - d.start for d in ds) // block  # noqa: E731
    assert (size(first), size(second)) == (10, 10)
    assert max(d.end for d in first) <= min(d.start for d in second)
