import json

import numpy as np
import pytest
from test_hyper_engine import panel, walk

from quant_ai.hyper.audit import rebuild
from quant_ai.hyper.data import BAR
from quant_ai.hyper.engine import Config, replay
from quant_ai.hyper.paper import Paper, scanner
from quant_ai.hyper.rules import Costs
from quant_ai.hyper.signals import Features
from quant_ai.hyper.stream import Stream

NAMES = ("BTC", "ETH", "SOL", "XRP")


def drive(root, p, cfg, first, last, restart_every=0):
    """Feed the paper account the same candles as the replay, one by one."""
    f = Features(p)
    paper = Paper(root, cfg, costs=Costs(funding=False), max_leverage=dict.fromkeys(NAMES, 10))
    for i in range(first, last - 1):
        now = int(p.time[i + 1]) + 1000
        paper.mark({c: p.open[k, i + 1] for k, c in enumerate(NAMES)}, now)
        paper.on_bar(f, i, now)
        assert paper.on_bar(f, i, now) == []
        for k, c in enumerate(NAMES):
            if c in paper.x.state["positions"]:
                paper.catch_up(c, [(now + 1000, p.open[k, i + 1], p.high[k, i + 1], p.low[k, i + 1], p.close[k, i + 1])])
        paper.mark({c: p.close[k, i + 1] for k, c in enumerate(NAMES)}, int(p.time[i + 1]) + BAR - 1000)
        if restart_every and i % restart_every == 0:
            paper.m.db.close()
            paper = Paper(root, cfg, costs=Costs(funding=False), max_leverage=dict.fromkeys(NAMES, 10))
    return paper


@pytest.mark.parametrize("restart_every", [0, 7])
def test_paper_takes_the_same_trades_as_the_replay(tmp_path, restart_every):
    p = panel(walk(21, 700, 4) * 10, coins=NAMES)
    cfg = Config(btc="none", expansion=0.0)
    r = replay(Features(p), cfg, 400, 700, costs=Costs(funding=False))
    paper = drive(tmp_path, p, cfg, 400, 700, restart_every)
    mine = [(t["coin"], t["side"], t["opened"] // BAR, (t["closed"] or 0) // BAR) for t in rebuild(*paper.m.ledger())]
    theirs = [(t["coin"], t["side"], t["opened"] // BAR, (t["closed"] or 0) // BAR) for t in rebuild(r.fills, r.funding)]
    assert len(theirs) > 15 and mine == theirs
    assert paper.x.equity() == pytest.approx(r.equity[-1], rel=2e-3)  # only the exchange's price rounding differs
    report = paper.report()
    assert report["audit"]["verified"], report["audit"]["problems"]
    json.dumps(report)


def test_rules_of_a_started_account_cannot_change(tmp_path):
    Paper(tmp_path, Config())
    with pytest.raises(ValueError, match="no se cambian"):
        Paper(tmp_path, Config(lookback=30))


def test_a_late_decision_is_skipped(tmp_path):
    p = panel(walk(21, 700, 4) * 10, coins=NAMES)
    f, cfg = Features(p), Config(btc="none", expansion=0.0)
    first = replay(f, cfg, 400, 700).fills[0]["bar"] - 1
    paper = Paper(tmp_path, cfg)
    now = int(p.time[first]) + BAR + 11 * 60_000
    paper.mark({c: p.close[k, first] for k, c in enumerate(NAMES)}, now)
    out = paper.on_bar(f, first, now)
    assert any("tarde" in d["result"] for d in out) and not paper.x.state["orders"]


def test_scanner_is_plain_json():
    p = panel(walk(21, 700, 4), coins=NAMES)
    s = scanner(Features(p), Config())
    assert len(s["coins"]) == 3 and json.dumps(s, allow_nan=False)


def test_stream_ignores_damaged_messages_and_reconnects():
    s = Stream(["ETH"])
    for bad in ("{", "[]", '{"channel":"allMids"}', '{"channel":"allMids","data":{"mids":{"ETH":"-1"}}}', '{"channel":"other"}'):
        s.handle(bad)
    assert not s.prices and s.received == 0
    s.handle('{"channel":"allMids","data":{"mids":{"ETH":"2000.5","SOL":"1"}}}')
    assert s.prices == {"ETH": 2000.5} and s.received > 0
    tries = []

    def broken(*a, **k):
        tries.append(1)
        if len(tries) == 3:
            s.stop.set()
        raise OSError("sin red")

    s.connector, s.stop.wait = broken, lambda t: None
    s.run()
    assert len(tries) == 3 and s.reconnections == 3
    assert np.isfinite(s.received)
