"""The 40 safety tests that Victor asked for, in the same order, plus the ones that came up while building."""

import json
import sqlite3

import numpy as np
import pandas as pd
import pytest
from test_hyper_engine import check, hand_made, panel, walk

from quant_ai.hyper import audit as au
from quant_ai.hyper import rules
from quant_ai.hyper.client import InfoClient, RateLimit
from quant_ai.hyper.data import BAR, check_candles
from quant_ai.hyper.engine import Config, replay
from quant_ai.hyper.exchange import Disconnected, SimExchange
from quant_ai.hyper.machine import MOVES, Machine
from quant_ai.hyper.signals import Features

DAY = 86_400_000
NOW = 20_000 * DAY + 3_600_000
PRICES = {"ETH": 2000.0, "SOL": 100.0, "XRP": 1.0, "DOGE": 0.1, "LINK": 10.0}


@pytest.fixture
def desk(tmp_path):
    return Desk(tmp_path)


class Desk:
    def __init__(self, path, **k):
        self.path, self.k = path, k
        self.x = SimExchange(path=path / "exchange.json")
        self.x.tick(PRICES, NOW)
        self.m = Machine(path / "bot.sqlite", self.x, **k)

    def restart(self):
        """A new process: nothing survives in memory, on either side."""
        self.m.db.close()
        faults, prices, online = self.x.faults, self.x.prices, self.x.online
        self.x = SimExchange(path=self.path / "exchange.json")
        self.x.faults, self.x.prices, self.x.online = faults, prices, online
        self.m = Machine(self.path / "bot.sqlite", self.x, **self.k)
        return self.m

    def enter(self, coin="ETH", side=1, signal=1, distance=0.05, now=NOW, **k):
        stop = self.x.prices[coin] * (1 - side * distance)
        return self.m.enter(coin=coin, side=side, signal=signal, stop=stop, now=now, price_time=now, **k)

    def move(self, now=NOW + 60_000, **prices):
        self.x.tick(self.x.prices | prices, now)
        self.m.sync(now)

    def stops(self, coin="ETH"):
        return [o for o in self.x.state["orders"].values() if o["coin"] == coin and o["kind"] == "stop" and o["status"] == "open"]

    def entries(self):
        return [o for o in self.x.state["orders"].values() if not o["reduce_only"]]

    def events(self, kind):
        return self.m.rows("SELECT * FROM events WHERE kind=?", kind)

    def safe(self, coin="ETH"):
        size = self.x.state["positions"][coin]["size"]
        stops = self.stops(coin)
        return len(stops) == 1 and stops[0]["quantity"] == abs(size) and stops[0]["reduce_only"] and stops[0]["way"] * size < 0

    def audited(self):
        fills, funding = self.m.ledger()
        return au.audit(capital=10_000, fills=fills, funding=funding, marks=self.x.prices, final_equity=self.x.equity(),
                        positions=[{"trade": q["trade"], "quantity": abs(q["size"])} for q in self.m.positions().values()])  # fmt: skip


def test_01_long_entry(desk):
    assert desk.enter() == "PROTECTED"
    assert desk.x.state["positions"]["ETH"]["size"] > 0 and desk.safe() and desk.audited()["verified"]


def test_02_short_entry(desk):
    assert desk.enter(side=-1) == "PROTECTED"
    assert desk.x.state["positions"]["ETH"]["size"] < 0 and desk.safe() and desk.audited()["verified"]


def test_03_duplicate_signal(desk):
    desk.enter()
    assert desk.enter() == "señal repetida" and len(desk.entries()) == 1
    desk.m.leave("ETH", "prueba")
    assert desk.enter() == "señal repetida"  # also after closing


def test_04_duplicate_order(desk):
    desk.enter()
    assert "ya hay posición" in desk.enter(signal=2) and len(desk.entries()) == 1


def test_05_maximum_positions(desk):
    for k, coin in enumerate(("ETH", "SOL", "XRP")):
        assert desk.enter(coin, signal=k) == "PROTECTED"
    assert desk.enter("LINK", signal=9) == "máximo de posiciones"


def test_06_maximum_risk(desk):
    desk.enter()
    order = desk.m.rows("SELECT * FROM orders WHERE role='entry'")[0]
    assert order["risk"] <= 100.0001
    # The open-risk limit counts entry to stop. Whatever is left only allows a tiny order, and then none.
    desk.m.limits = rules.Limits(open_risk=0.01, positions=9)
    for k, coin in enumerate(("SOL", "XRP", "LINK", "DOGE")):
        desk.enter(coin, signal=2 + k)
        total = sum(abs(q["entry"] - q["stop"]) * abs(q["size"]) for q in desk.m.positions().values())
        assert total <= 100.0001
    desk.m.limits = rules.Limits(open_risk=0.005, positions=9)
    assert desk.m.enter(coin="BTC", side=1, signal=9, stop=1, now=NOW, price_time=NOW) == "sin precio"
    desk.x.prices["AVAX"] = 20.0
    assert desk.enter("AVAX", signal=10) == "sin riesgo disponible"


def lock(desk, now=NOW + 60_000):
    desk.m.check_day(NOW, 10_000)
    desk.m.check_day(now, 9_700)


def test_07_daily_loss_limit(desk):
    desk.m.check_day(NOW, 10_000)
    desk.m.check_day(NOW + 1, 9_701)
    assert not desk.m.locked()
    desk.m.check_day(NOW + 2, 9_700)
    assert desk.m.locked() and desk.enter() == "límite diario activo"
    kill = desk.m.rows("SELECT * FROM kills")[0]
    assert kill["time"] == NOW + 2 and kill["prevented"] == 1


def test_08_lock_survives_restart_and_recovery(desk):
    lock(desk)
    assert desk.restart().locked()
    desk.m.check_day(NOW + 120_000, 10_500)
    assert desk.m.locked() and desk.enter() == "límite diario activo"


def test_09_lock_resets_at_the_utc_day(desk):
    lock(desk)
    midnight = (NOW // DAY + 1) * DAY
    desk.m.check_day(midnight - 1, 9_900)
    assert desk.m.locked()
    desk.m.check_day(midnight, 9_900)
    assert not desk.m.locked() and desk.m.get("day_start") == 9_900
    assert desk.enter(now=midnight) == "PROTECTED"


def test_09b_no_reset_while_something_is_unresolved(desk):
    lock(desk)
    desk.x.online = False
    midnight = (NOW // DAY + 1) * DAY
    desk.m.check_day(midnight, 9_900)
    assert desk.m.locked()
    desk.x.online = True
    desk.m.check_day(midnight + 1, 9_900)
    assert not desk.m.locked()


def test_10_stops_stay_during_the_lock(desk):
    desk.enter()
    lock(desk)
    assert desk.safe()
    desk.move(ETH=1880.0)
    assert not desk.x.state["positions"] and desk.audited()["verified"]


def test_11_pending_entries_are_cancelled_by_the_lock(desk):
    assert desk.enter(price=1950.0) == "SUBMITTED"
    lock(desk)
    assert desk.m.rows("SELECT state FROM orders")[0]["state"] == "CANCELLED"
    desk.move(ETH=1900.0)
    assert not desk.x.state["positions"]


def test_12_connection_fails_before_submission(desk):
    desk.x.fail("submit", "before")
    assert desk.enter() == "CANCELLED"
    assert not desk.x.state["orders"] and not desk.m.positions() and not desk.m.blocked()


def test_13_connection_fails_after_submission(desk):
    desk.x.fail("submit", "after")
    assert desk.enter() == "PROTECTED"
    assert len(desk.entries()) == 1 and desk.safe() and desk.x.calls.count("submit") == 2  # the entry and its stop


def test_14_missing_acknowledgment_blocks_new_exposure(desk):
    desk.x.fail("submit", "after")
    desk.x.fail("query", "before")
    assert desk.enter() == "ACKNOWLEDGMENT_UNKNOWN"
    assert desk.enter("SOL", signal=2) == "hay una orden sin confirmar"
    desk.m.sync(NOW + 1)
    assert desk.safe() and len(desk.entries()) == 1
    assert desk.enter("SOL", signal=3) == "PROTECTED"


def test_15_recovery_of_a_filled_order_after_restart(desk):
    desk.x.fail("submit", "after")
    desk.x.fail("query", "before")
    desk.enter()
    desk.restart().sync(NOW + 1)
    assert desk.safe() and len(desk.entries()) == 1 and desk.audited()["verified"]


def test_16_partial_fill(desk):
    desk.x.fail("submit", "partial", 0.4)
    assert desk.enter() == "PROTECTED"
    order = desk.entries()[0]
    assert 0 < order["filled"] < order["quantity"] and desk.safe() and desk.audited()["verified"]


def test_16b_a_later_fill_grows_the_stop(desk):
    desk.x.fail("submit", "partial", "0.4")
    desk.enter()
    o = desk.entries()[0]
    o["status"] = "open"
    desk.x._fill(o, round(o["quantity"] - o["filled"], 4), 2000.0)
    o["status"] = "filled"
    desk.m.sync(NOW + 1)
    assert desk.safe() and desk.audited()["verified"]


def test_17_duplicate_fill_event(desk):
    desk.enter()
    desk.x.fail("fills", "duplicate")
    desk.m.sync(NOW + 1)
    assert len(desk.m.ledger()[0]) == 1 and desk.safe()


def test_18_out_of_order_events(desk):
    desk.enter()
    desk.m.leave("ETH", "prueba", sync=False)
    desk.x.fail("fills", "reversed")
    desk.m.sync(NOW + 1)
    assert not desk.m.positions() and not desk.x.state["positions"] and desk.audited()["verified"]


@pytest.mark.parametrize("where", ["submit", "fills", "positions", "open_orders"])
def test_19_crash_during_entry(desk, where):
    def crash(*a, **k):
        raise KeyboardInterrupt

    original = getattr(desk.x, where)
    setattr(desk.x, where, crash)
    with pytest.raises(KeyboardInterrupt):
        desk.enter()
    setattr(desk.x, where, original)
    desk.restart().sync(NOW + 1)
    if where == "submit":
        assert not desk.x.state["orders"]  # it never left, and it is not sent late
    else:
        assert desk.safe() and len(desk.entries()) == 1
    assert not desk.m.blocked() and desk.audited()["verified"]


@pytest.mark.parametrize("sent", [False, True])
def test_20_crash_during_exit(desk, sent):
    desk.enter()
    original = desk.x.submit

    def crash(order):
        if sent:
            original(order)
        raise KeyboardInterrupt

    desk.x.submit = crash
    with pytest.raises(KeyboardInterrupt):
        desk.m.leave("ETH", "prueba")
    desk.restart().sync(NOW + 1)
    assert bool(desk.x.state["positions"]) != sent
    assert desk.safe() if not sent else not desk.stops()
    assert desk.audited()["verified"]


def test_21_restart_with_positions(desk):
    desk.enter()
    desk.enter("SOL", side=-1, signal=2)
    before = desk.m.positions()
    desk.restart().sync(NOW + 1)
    assert desk.m.positions() == before and desk.safe("ETH") and desk.safe("SOL")
    assert len(desk.x.state["orders"]) == 4


def test_22_missing_stop(desk):
    desk.enter()
    desk.stops()[0]["status"] = "canceled"
    desk.m.sync(NOW + 1)
    assert desk.safe() and desk.events("safety:missing")


def test_22b_no_protection_in_time_closes_the_position(desk):
    original = desk.x.submit
    desk.x.submit = lambda o: original(o) if o["kind"] != "stop" else (_ for _ in ()).throw(Disconnected("stop"))
    desk.enter()
    assert desk.x.state["positions"]
    desk.m.sync(NOW + 30_000)
    assert desk.x.state["positions"]
    desk.m.sync(NOW + 61_000)
    desk.m.sync(NOW + 62_000)
    assert not desk.x.state["positions"] and desk.events("safety:unprotected") and "sin protección" in desk.m.blocked()


@pytest.mark.parametrize("quantity", [0.0001, 99.0])
def test_23_wrong_stop_quantity(desk, quantity):
    desk.enter()
    desk.stops()[0]["quantity"] = quantity
    desk.m.sync(NOW + 1)
    assert desk.safe() and desk.events("safety:wrong_quantity")


def test_23b_duplicate_and_orphan_stops(desk):
    desk.enter()
    twin = desk.stops()[0] | {"cloid": "0xtwin"}
    desk.x.state["orders"]["0xtwin"] = dict(twin)
    desk.m.sync(NOW + 1)
    assert desk.safe() and desk.events("safety:duplicate")
    desk.x.state["orders"]["0xorphan"] = twin | {"cloid": "0xorphan", "coin": "SOL", "status": "open"}
    desk.m.sync(NOW + 2)
    assert not desk.stops("SOL") and desk.events("safety:orphan")


def test_24_expensive_funding():
    p = hand_made([104] * 5)
    p.rate8h[:] = 0.0006
    r = replay(Features(p), Config(btc="none"), 380, p.close.shape[1])
    assert not r.fills and r.counts["funding muy caro"] == 1
    p.rate8h[:] = -0.0006  # the same rate is an income for this side
    assert replay(Features(p), Config(btc="none"), 380, p.close.shape[1]).fills


@pytest.mark.parametrize("side", [1, -1])
@pytest.mark.parametrize("rate", [0.0001, -0.0001])
def test_25_and_26_funding_accounting(desk, side, rate):
    desk.enter(side=side)
    size = desk.x.state["positions"]["ETH"]["size"]
    cash = desk.x.state["cash"]
    for _ in range(3):  # delivered three times, charged once
        desk.x.charge_funding("ETH", rate, 2000.0, NOW + 3_600_000)
    desk.m.sync(NOW + 3_600_001)
    assert desk.x.state["cash"] - cash == pytest.approx(-size * 2000 * rate)
    assert (desk.m.ledger()[1][0]["amount"] > 0) == (side * rate < 0)
    assert desk.audited()["verified"]


def test_27_unsupported_account(desk):
    desk.x.account = lambda: {"mode": "portfolio", "collateral": "USDC", "marginSummary": {"accountValue": 10_000}}
    with pytest.raises(rules.AccountError, match="tipo de cuenta"):
        desk.enter()
    assert not desk.x.state["orders"]


@pytest.mark.parametrize("value", [None, 0, -5, "nan"])
def test_28_invalid_balance(desk, value):
    desk.x.account = lambda: {"mode": "standard", "collateral": "USDC", "marginSummary": {"accountValue": value}}
    with pytest.raises(rules.AccountError):
        desk.enter()
    assert not desk.x.state["orders"]


def test_29_quantity_precision(desk):
    assert not rules.valid_size(1.23456, 4) and rules.valid_size(1.2345, 4)
    with pytest.raises(Exception, match="precisión"):
        desk.x.submit({"cloid": "a", "coin": "XRP", "way": 1, "quantity": 10.5, "kind": "market", "price": None, "reduce_only": False})
    desk.enter("XRP")
    assert desk.entries()[0]["quantity"] == int(desk.entries()[0]["quantity"])


def test_30_minimum_size_is_skipped_not_raised(desk):
    desk.x.state["cash"] = 20.0
    assert desk.enter(distance=0.05) == "menor que el mínimo del exchange"
    assert not desk.x.state["orders"]


def test_31_stale_price(desk):
    assert desk.m.enter(coin="ETH", side=1, signal=1, stop=1900, now=NOW, price_time=NOW - 121_000) == "precio viejo"
    assert not desk.x.state["orders"]


def candles(n=50):
    t = np.arange(n) * BAR
    return pd.DataFrame({"time": t, "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0, "volume": 5.0})


def test_32_missing_candle():
    assert check_candles(candles())["missing"] == 0
    assert check_candles(candles().drop(index=[10, 11]))["missing"] == 2
    p = hand_made([104] * 5)
    for a in (p.open, p.high, p.low, p.close):
        a[1, 401] = np.nan
    r = replay(Features(p), Config(btc="none"), 380, p.close.shape[1])
    assert not r.fills and r.counts["falta la vela de entrada"] == 1


@pytest.mark.parametrize("column,value", [("high", 90.0), ("low", 100.5), ("close", -1.0), ("open", np.nan), ("volume", -1.0)])
def test_33_invalid_prices(column, value):
    f = candles()
    f.loc[7, column] = value
    assert check_candles(f)["invalid"] == 1


def test_34_rate_limits(desk):
    desk.x.fail("submit", "rate_limit")
    assert desk.enter() == "REJECTED"
    assert not desk.x.state["orders"] and not desk.m.blocked()
    waits, clock = [], [0.0]

    def sleep(s):
        waits.append(s)
        clock[0] += s

    limit = RateLimit(100, lambda: clock[0], sleep)
    for _ in range(6):
        limit.take(20)
    assert waits and clock[0] >= 60


def test_34b_client_retries_429_and_never_invents(monkeypatch):
    import httpx

    answers = [httpx.Response(429), httpx.Response(200, json={"ETH": "1"})]
    http = httpx.Client(transport=httpx.MockTransport(lambda r: answers.pop(0)))
    assert InfoClient(http=http, sleep=lambda s: None).post({"type": "allMids"}) == {"ETH": "1"}
    http = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(500)))
    with pytest.raises(httpx.HTTPStatusError):
        InfoClient(http=http, sleep=lambda s: None).post({"type": "allMids"})


def test_35_database_failure_sends_nothing(desk):
    desk.m.db.execute("CREATE TRIGGER full BEFORE INSERT ON orders BEGIN SELECT RAISE(ABORT, 'disk full'); END")
    with pytest.raises(sqlite3.DatabaseError):
        desk.enter()
    assert not desk.x.state["orders"]
    desk.m.db.execute("DROP TRIGGER full")
    assert desk.enter() == "PROTECTED"


def test_35b_corrupt_database_is_rebuilt_from_the_exchange(desk):
    desk.enter()
    stop, size = desk.stops()[0]["price"], desk.x.state["positions"]["ETH"]["size"]
    desk.m.db.close()
    for tail in ("-wal", "-shm"):
        (desk.path / f"bot.sqlite{tail}").unlink(missing_ok=True)
    (desk.path / "bot.sqlite").write_bytes(b"not a database" * 500)
    desk.m = Machine(desk.path / "bot.sqlite", desk.x)
    assert "dañada" in desk.m.blocked() and list(desk.path.glob("*.damaged-1"))
    desk.m.sync(NOW + 1)
    q = desk.m.positions()["ETH"]
    assert q["size"] == size and q["stop"] == stop and desk.safe() and not desk.m.blocked()
    assert desk.audited()["verified"]


def test_36_bitcoin_against():
    x = walk(9, 900, 2)
    x[0] = np.linspace(200, 100, 900)  # Bitcoin falls all the time
    p = panel(x, coins=("BTC", "ETH"))
    r = replay(Features(p), Config(btc="A", expansion=0), 400, 900)
    assert r.counts["Bitcoin en contra"]
    assert all(f["way"] == -1 for f in r.fills if f["opening"])


def test_37_simultaneous_signals_take_the_strongest():
    n = 406
    x = np.full((5, n), 100.0)
    for k, jump in ((1, 3), (2, 6), (3, 5), (4, 4)):
        x[k, 400:] = 100 + jump
    names = ("BTC", "AVAX", "SUI", "ETH", "LINK")
    r = replay(Features(panel(x, coins=names, wick=0.002)), Config(btc="none"), 380, n)
    assert [f["coin"] for f in r.fills if f["opening"]][:3] == ["SUI", "ETH", "LINK"]
    assert r.counts["máximo de posiciones"] == 1


def test_38_fees_and_slippage(desk):
    desk.enter()
    f = desk.x.state["fills"][0]
    assert f["price"] == pytest.approx(2000 * 1.0003) and f["fee"] == pytest.approx(f["quantity"] * f["price"] * 0.00045)
    a = desk.audited()
    assert a["trades"][0]["slippage"] == pytest.approx(f["quantity"] * 0.6) and a["verified"]  # reported, not charged twice


def test_38b_a_thin_book_costs_more_and_never_less(desk):
    desk.x.tick(PRICES, NOW, {"ETH": {"bids": [(1999, 5)], "asks": [(2001, 0.1), (2010, 50)]}})
    desk.enter()
    assert desk.x.state["fills"][0]["price"] > 2008
    desk.x.tick(PRICES, NOW, {"SOL": {"bids": [(99.99, 1e6)], "asks": [(100, 1e6)]}})
    desk.enter("SOL", signal=2)
    assert desk.x.state["fills"][1]["price"] == pytest.approx(100 * 1.0003)


def test_39_independent_reconciliation_catches_a_wrong_label():
    p = panel(walk(3))
    r = replay(Features(p), Config(btc="none"), 400, 1500)
    truth = check(p, r)["statistics"]["wins"]
    marks = {q["coin"]: q["mark"] for q in r.open_positions}
    bad = au.audit(capital=10_000, fills=r.fills, funding=[], marks=marks, final_equity=r.equity[-1], reported={"wins": truth - 1})
    assert not bad["verified"] and "wins" in bad["problems"][0]


def test_40_final_equity():
    p = panel(walk(13), paid=0.0001)
    r = replay(Features(p), Config(btc="none", expansion=0), 400, 1500)
    a = check(p, r)
    assert a["verified"] and abs(a["difference"]) < 1e-6
    assert a["rebuilt_equity"] == pytest.approx(10_000 + a["realised"] + a["unrealised"])


# ---------------------------------------------------------------- found while building
def test_41_market_offline_keeps_the_exchange_stop_working(desk):
    desk.enter()
    desk.x.online = False
    assert desk.m.sync(NOW + 1) is False and desk.enter("SOL", signal=2) != "PROTECTED"
    desk.x.tick(PRICES | {"ETH": 1890.0}, NOW + 2)
    desk.x.online = True
    desk.m.sync(NOW + 3)
    assert not desk.m.positions() and desk.audited()["verified"]


def test_42_trailing_stop_moves_one_way_without_gaps(desk):
    desk.enter()
    assert desk.m.raise_stop("ETH", 1950.0) and desk.safe() and desk.stops()[0]["price"] == 1950.0
    assert not desk.m.raise_stop("ETH", 1900.0) and desk.stops()[0]["price"] == 1950.0
    order = [c for c in desk.x.calls if c in ("submit", "cancel")]
    assert order == ["submit", "submit", "submit", "cancel"]  # entry, stop, new stop, only then the old one goes
    assert not desk.m.rows("SELECT * FROM events WHERE kind LIKE 'safety:%'")


def test_43_failed_stop_replacement_keeps_the_old_one(desk):
    desk.enter()
    desk.x.fail("submit", "reject", "no")
    desk.m.raise_stop("ETH", 1950.0)
    assert [o["price"] for o in desk.stops()] == [1900.0]
    desk.m.sync(NOW + 1)
    assert desk.safe() and desk.stops()[0]["price"] == 1950.0


def test_44_impossible_state_changes_raise(desk):
    desk.enter()
    cloid = desk.entries()[0]["cloid"]
    with pytest.raises(ValueError, match="imposible"):
        desk.m.move(cloid, "CREATED")
    assert all(b in MOVES for v in MOVES.values() for b in v)


def test_45_position_of_unknown_origin_blocks_entries(desk):
    desk.x.state["positions"]["SOL"] = {"size": 3.0}
    desk.m.sync(NOW)
    assert "no coinciden" in desk.enter()


def test_46_random_faults_never_duplicate_nor_leave_a_position_bare(tmp_path):
    """Six hundred steps with random failures; the invariants are checked after each recovery."""
    rng = np.random.default_rng(1)
    d = Desk(tmp_path)
    now = NOW
    for step in range(600):
        now += 60_000
        for _ in range(rng.integers(0, 3)):
            d.x.fail(*[("submit", "before"), ("submit", "after"), ("submit", "partial", 0.5), ("query", "before"), ("cancel", "after"),
                       ("cancel", "before"), ("fills", "duplicate"), ("fills", "reversed"), ("positions", "before"), ("submit", "rate_limit"),
                       ("submit", "reject"), ("open_orders", "before")][rng.integers(0, 12)])  # fmt: skip
        d.x.tick({k: v * float(np.exp(rng.normal(0, 0.012))) for k, v in d.x.prices.items()}, now)
        coin = list(PRICES)[rng.integers(0, 5)]
        d.m.sync(now)
        what = rng.random()
        if what < 0.5:
            d.enter(coin, side=int(rng.choice([-1, 1])), signal=step, now=now)
        elif what < 0.6:
            d.m.leave(coin, "azar")
        elif what < 0.75:
            q = d.m.positions().get(coin)
            if q:
                d.m.raise_stop(coin, d.x.prices[coin] * (0.97 if q["size"] > 0 else 1.03))
        elif what < 0.8:
            d.restart()
        d.x.faults.clear()
        d.m.sync(now)
        d.m.sync(now)
        if d.m.get("entries_off"):
            d.m.set("entries_off", "")
        assert len(d.x.state["positions"]) <= 3 and not d.m.unsure()
        for c in d.x.state["positions"]:
            assert d.safe(c), (step, c)
        assert not d.m.get("mismatch")
    a = d.audited()
    assert a["verified"], a["problems"]
    assert a["statistics"]["trades"] > 40
    assert len({(o["coin"], o["cloid"]) for o in d.entries()}) == len(d.entries())
    json.dumps(d.x.state)
