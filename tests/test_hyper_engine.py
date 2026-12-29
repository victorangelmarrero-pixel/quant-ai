import numpy as np
import pytest

from quant_ai.hyper import audit as au
from quant_ai.hyper import rules
from quant_ai.hyper.data import BAR, Panel, funding_per_bar
from quant_ai.hyper.engine import Config, replay
from quant_ai.hyper.signals import BTC_MODELS, Features, breakouts, btc_direction

T0 = 1_600_000_000_000 // 86_400_000 * 86_400_000


def panel(close, *, coins=("BTC", "ETH", "SOL"), wick=0.004, paid=0.0, rate=0.0, volume=1e7):
    close = np.asarray(close, float)
    n = close.shape[1]
    op = np.c_[close[:, :1], close[:, :-1]]
    high, low = np.maximum(op, close) * (1 + wick), np.minimum(op, close) * (1 - wick)
    full = lambda v: np.full(close.shape, float(v))  # noqa: E731
    return Panel(tuple(coins), T0 + BAR * np.arange(n), op, high, low, close, full(volume), full(volume / 2), full(paid),
                 full(rate), np.ones(close.shape, bool), np.ones(close.shape, np.int8))  # fmt: skip


def walk(seed=0, n=1500, coins=3, scale=0.012):
    rng = np.random.default_rng(seed)
    common = rng.standard_t(4, n) * scale * 0.6
    return 100 * np.exp(np.cumsum(common + rng.standard_t(4, (coins, n)) * scale * 0.6, axis=1))


def check(p, r, capital=10_000.0):
    marks = {q["coin"]: q["mark"] for q in r.open_positions}
    return au.audit(capital=capital, fills=r.fills, funding=r.funding, marks=marks, final_equity=r.equity[-1],
                    positions=r.open_positions)  # fmt: skip


@pytest.mark.parametrize("exit", ["trail", "donchian", "btc", "time", "target", "opposite", "momentum", "structure", "partial", "chandelier"])
def test_every_exit_reconciles_and_never_overlaps(exit):
    p = panel(walk(3), paid=0.0001, rate=0.0002)
    r = replay(Features(p), Config(exit=exit, btc="none"), 400, 1500)
    a = check(p, r)
    assert a["verified"], a["problems"]
    assert a["statistics"]["trades"] > 3
    assert r.fills and r.funding


@pytest.mark.parametrize("stop", ["atr", "pct", "range", "candle", "swing", "structural", "chandelier"])
def test_every_stop_is_on_the_losing_side(stop):
    p = panel(walk(5))
    r = replay(Features(p), Config(stop=stop, btc="none", expansion=0), 400, 1500)
    assert check(p, r)["verified"] and r.fills


@pytest.mark.parametrize("model", BTC_MODELS)
def test_nothing_looks_ahead(model):
    p = panel(walk(7, 2600))
    whole, part = Features(p), Features(p.cut(2300))
    assert (btc_direction(p, model)[:2300] == btc_direction(p.cut(2300), model)).all()
    cfg = Config(btc=model, expansion=0, confirm="profile,flow", neutral="allow", volume=0.0)
    a, b = replay(whole, cfg, 400, 2300), replay(part, cfg, 400, 2300)
    assert a.fills == b.fills and np.array_equal(a.equity, b.equity)
    for name in ("atr", "expansion", "dollar_volume", "swings", "momentum", "volatility", "absorbed"):
        x, y = getattr(whole, name)[..., :2300], getattr(part, name)
        assert np.array_equal(x, y, equal_nan=x.dtype.kind == "f"), name


def test_breakout_formula_excludes_the_current_bar():
    close = np.full((1, 60), 100.0)
    close[0, 50] = 103
    p = panel(close, coins=("ETH",), wick=0.005)
    f = Features(p)
    side, strength = breakouts(f, 20, 0.25)
    top, atr = p.high[0, 30:50].max(), f.atr[0, 49]
    assert side[0, 50] == 1 and side[0, :50].sum() == 0
    assert strength[0, 50] == pytest.approx((103 - top) / atr)


def hand_made(after, *, side=1, paid=0.0):
    """Flat market, one breakout at bar 400, then the given closes."""
    n = 401 + len(after)
    close = np.full((2, n), 100.0)
    close[1, 400] = 100 + 4 * side
    close[1, 401:] = after
    return panel(close, coins=("BTC", "ETH"), wick=0.002, paid=paid)


def test_stop_fill_sizing_and_costs_by_hand():
    p = hand_made([104, 90, 90])
    f = Features(p)
    r = replay(f, Config(btc="none", expansion=1.5), 380, p.close.shape[1])
    first, last = r.fills[0], r.fills[1]
    stop = 104 - 2 * f.atr[1, 400]
    per_unit = (104 - stop) + 104 * 0.00075 + stop * 0.00125
    assert first["bar"] == 401 and first["price"] == pytest.approx(104 * 1.0003)
    assert first["quantity"] == rules.round_size(min(100 / per_unit, 15_000 / 104), 4)
    assert last["bar"] == 402 and last["price"] == pytest.approx(stop * (1 - 0.0008))  # opens at 104, falls through the stop
    lost = -check(p, r)["statistics"]["net"]
    assert lost == pytest.approx(100, abs=0.05)


def test_gap_beyond_the_stop_exits_at_the_open():
    p = hand_made([104, 104, 104])
    p.open[1, 402] = p.close[1, 402] = 80
    p.low[1, 402], p.high[1, 402] = 79, 81
    r = replay(Features(p), Config(btc="none"), 380, p.close.shape[1])
    assert r.fills[1]["reference"] == 80  # worse than the stop: the loss is bigger than planned
    assert check(p, r)["statistics"]["net"] < -100


@pytest.mark.parametrize("side,sign", [(1, -1), (-1, 1)])
def test_positive_funding_costs_longs_and_pays_shorts(side, sign):
    p = hand_made([100 + 4 * side] * 6, side=side, paid=0.0004)
    p.rate8h[:] = 0
    r = replay(Features(p), Config(btc="none"), 380, p.close.shape[1])
    q = r.fills[0]["quantity"]
    assert r.funding[0]["amount"] == pytest.approx(sign * q * p.open[1, 401] * 0.0004)
    free = replay(Features(p), Config(btc="none"), 380, p.close.shape[1], costs=rules.Costs(funding=False))
    assert not free.funding and free.fills == r.fills


def test_funding_stamp_at_the_open_belongs_to_the_previous_bar():
    import pandas as pd

    t = T0 + BAR * np.arange(3)
    stamps = [t[1] + 40, t[1] + 3_600_000, t[2] + 5]
    paid, rate, n = funding_per_bar(t, pd.DataFrame({"time": stamps, "rate": [1.0, 2.0, 4.0]}), np.ones(3))
    assert paid.tolist() == [1, 6, 0] and n.tolist() == [1, 2, 0]
    assert rate[0] == 8 and rate[1] == 32


def test_daily_loss_blocks_entries_until_the_next_utc_day_and_keeps_stops():
    p = panel(walk(11, scale=0.03), wick=0.01)
    lim = rules.Limits(daily_loss=0.01)
    r = replay(Features(p), Config(btc="none", expansion=0), 400, 1500, limits=lim)
    assert r.kills
    stops_later = 0
    for k in r.kills:
        end = (k["time"] // 86_400_000 + 1) * 86_400_000
        inside = [x for x in r.fills if k["time"] < x["time"] < end]
        assert not [x for x in inside if x["opening"]]
        stops_later += len(inside)
    assert stops_later and r.counts["límite diario activo"]


def test_never_more_than_three_positions_and_size_never_rounds_up():
    p = panel(walk(2, coins=9), coins=("BTC", "ETH", "SOL", "XRP", "DOGE", "HYPE", "AVAX", "LINK", "SUI"))
    r = replay(Features(p), Config(btc="none", expansion=0, buffer=0), 400, 1500)
    a = check(p, r)
    assert a["verified"], a["problems"]
    assert r.counts["máximo de posiciones"] or r.counts["sin riesgo disponible"]
    for x in r.fills:
        assert rules.valid_size(x["quantity"], rules.SIZE_DECIMALS[x["coin"]])


def test_order_of_the_coins_does_not_change_the_result():
    names = ("BTC", "ETH", "SOL", "XRP", "DOGE", "AVAX")
    x = walk(4, coins=6)
    cfg = Config(btc="none", expansion=0, buffer=0)
    a = replay(Features(panel(x, coins=names)), cfg, 400, 1500)
    b = replay(Features(panel(x[::-1], coins=names[::-1])), cfg, 400, 1500)
    assert sorted(map(str, a.fills)) == sorted(map(str, b.fills))


def test_auditor_finds_planted_errors():
    p = panel(walk(3))
    r = replay(Features(p), Config(btc="none"), 400, 1500)
    good = check(p, r)["statistics"]
    call = lambda **k: au.audit(**({"capital": 10_000, "fills": r.fills, "funding": r.funding,  # noqa: E731
                                    "marks": {q["coin"]: q["mark"] for q in r.open_positions}, "final_equity": r.equity[-1]} | k))  # fmt: skip
    assert not call(reported={"wins": good["wins"] - 1})["verified"]  # the 23 against 24 of the video
    assert not call(final_equity=r.equity[-1] + 1)["verified"]
    assert not call(fills=r.fills[1:])["verified"] if not r.open_positions else True
    assert not call(fills=[{**x, "id": 1} for x in r.fills])["verified"]
    assert call(reported={"wins": good["wins"]})["verified"]


def test_auditor_partial_exits_rebates_and_breakeven():
    x = lambda way, q, price, fee, t, o=False: {"trade": "a", "coin": "ETH", "time": t, "way": way, "quantity": q,  # noqa: E731
                                                "price": price, "fee": fee, "opening": o}  # fmt: skip
    rows = [x(1, 1, 100, 1, 1, True), x(1, 1, 110, 1, 2, True), x(-1, 0.5, 120, -0.5, 3), x(-1, 1.5, 100, 1, 4)]
    t = au.rebuild(rows, [{"trade": "a", "amount": -2.0}])[0]
    assert t["entry"] == 105 and t["exit"] == 105 and t["gross"] == 0 and t["fees"] == 2.5 and t["net"] == -4.5
    flat = au.statistics(au.rebuild([x(1, 1, 100, 0, 1, True), x(-1, 1, 100, 0, 2)], []))
    assert flat["breakeven"] == 1 and flat["wins"] == flat["losses"] == 0
    with pytest.raises(ValueError):
        au.rebuild([x(1, 1, 100, 0, 1, True), x(-1, 2, 100, 0, 2)], [])


def test_exchange_precision():
    assert rules.round_price(1234.56, 1) == 1234.6 and rules.round_price(0.0012345, 0) == 0.001234
    assert rules.round_price(0.012345, 1) == pytest.approx(0.01234, abs=1.1e-5)
    assert rules.round_price(123456.7, 0) == 123457
    assert rules.round_size(0.3, 1) == 0.3 and rules.round_size(1.2399, 2) == 1.23
    q, _, why = rules.size_position(equity=50, entry=100, stop=50, decimals=0, max_leverage=10, costs=rules.Costs(), limits=rules.Limits())
    assert q == 0 and "mínimo" in why


@pytest.mark.parametrize("state", [
    {}, {"mode": "portfolio", "collateral": "USDC"}, {"mode": "standard", "collateral": "USDC"},
    {"mode": "standard", "collateral": "USDC", "marginSummary": {"accountValue": "nan"}},
    {"mode": "standard", "collateral": "USDC", "marginSummary": {"accountValue": "0"}},
    {"mode": "unified", "collateral": "USDC", "marginSummary": {"accountValue": "5"}},
    {"mode": "unified", "collateral": "USDC", "spot": {"USDC": {"total": "5"}}},
    {"mode": "standard", "collateral": "USDT", "marginSummary": {"accountValue": "5"}},
])  # fmt: skip
def test_unknown_accounts_and_balances_are_rejected(state):
    with pytest.raises(rules.AccountError):
        rules.account_equity(state)


def test_supported_accounts():
    base = {"collateral": "USDC"}
    assert rules.account_equity(base | {"mode": "standard", "marginSummary": {"accountValue": "12.5"}}) == 12.5
    assert rules.account_equity(base | {"mode": "unified", "spot": {"USDC": {"total": "10"}}, "unrealized": 1}) == 11


def test_a_removed_coin_is_settled_and_frees_its_place():
    f, coin, bar = None, None, None
    for seed in range(20):
        f = Features(panel(walk(seed)))
        r = replay(f, Config(btc="none"), 400, f.p.close.shape[1])
        long_ones = [x for x in r.fills if x["opening"]]
        for x in long_ones:
            out = [y for y in r.fills if y["trade"] == x["trade"] and not y["opening"]]
            if out and out[0]["bar"] - x["bar"] > 6:
                coin, bar = f.p.coins.index(x["coin"]), x["bar"] + 3
                break
        if coin is not None:
            break
    assert coin is not None
    p = f.p
    for a in (p.open, p.high, p.low, p.close):
        a[coin, bar + 1 :] = np.nan
    r = replay(Features(p), Config(btc="none"), 400, p.close.shape[1])
    settled = [x for x in r.fills if x["kind"] == "moneda retirada"]
    assert [(x["coin"], x["bar"]) for x in settled] == [(p.coins[coin], bar)]
    assert p.coins[coin] not in [q["coin"] for q in r.open_positions]
