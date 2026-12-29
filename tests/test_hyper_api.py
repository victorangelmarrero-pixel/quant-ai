import json

import pytest
from fastapi.testclient import TestClient

from quant_ai.api import breakout
from quant_ai.api.app import app
from quant_ai.hyper import paper, study
from quant_ai.hyper.signals import Features
from quant_ai.hyper.synthetic import KINDS, synthetic_panel

LOCAL = {"x-quant-local": "1"}


@pytest.fixture
def web(tmp_path, monkeypatch):
    monkeypatch.setattr(breakout, "PAPER", tmp_path / "paper")
    monkeypatch.setattr(study, "OUT", tmp_path / "results")
    breakout._all_prices.cache_clear()
    f = Features(synthetic_panel(bars=1200))
    monkeypatch.setattr(breakout, "_all_prices", lambda: f)
    monkeypatch.setattr(breakout, "_stored_market", lambda: paper.scanner(f, breakout.Config()))
    started = []
    monkeypatch.setattr(breakout.subprocess, "Popen", lambda *a, **k: started.append(a))
    return TestClient(app), started, tmp_path


@pytest.mark.parametrize("kind", list(KINDS))
def test_invented_prices_repeat_with_the_same_seed_and_reconcile(web, kind):
    ask = {"mode": "inventado", "kind": kind, "seed": 7}
    a, b = (web[0].post("/api/breakout/replay", json=ask, headers=LOCAL).json() for _ in range(2))
    assert a == b and a["verified"] and a["summary"]["trades"] > 0
    assert not (web[2] / "results" / "requested.jsonl").exists()


def test_a_real_replay_is_written_down_and_bad_dates_are_refused(web):
    ask = {"start": "2020-04-01", "end": "2020-07-01", "capital": 500}
    r = web[0].post("/api/breakout/replay", json=ask, headers=LOCAL)
    assert r.status_code == 200 and r.json()["verified"]
    log = (web[2] / "results" / "requested.jsonl").read_text().splitlines()
    assert json.loads(log[0])["capital"] == 500
    for bad in ({"start": "2019-01-01"}, {"start": "2026-12-20"}, {"end": "2027-06-01"}, {"capital": 1}):
        assert web[0].post("/api/breakout/replay", json=ask | bad, headers=LOCAL).status_code == 422
    assert web[0].post("/api/breakout/replay", json=ask).status_code == 403


def test_nothing_starts_while_it_is_turned_off(web, monkeypatch):
    d = web[0].get("/api/breakout/account").json()
    assert not d["started"] and not d["running"] and len(d["market"]["coins"]) == 8 and web[1] == []
    assert web[0].post("/api/breakout/account", json={"action": "pausar"}, headers=LOCAL).status_code == 409
    assert web[0].post("/api/breakout/account", json={"action": "empezar"}, headers=LOCAL).status_code == 409 and web[1] == []
    monkeypatch.setattr(breakout, "START_ALLOWED", True)
    assert web[0].post("/api/breakout/account", json={"action": "empezar"}, headers=LOCAL).status_code == 200
    assert len(web[1]) == 1


def test_pause_and_stop_reach_the_program(web, monkeypatch):
    monkeypatch.setattr(breakout, "START_ALLOWED", True)
    root = web[2] / "paper"
    root.mkdir()
    import fcntl

    with (root / "run.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        assert paper.running(root)
        assert web[0].post("/api/breakout/account", json={"action": "empezar"}, headers=LOCAL).status_code == 409
        for action, state in (("pausar", {"paused": True}), ("seguir", {}), ("detener", {"stop": True})):
            assert web[0].post("/api/breakout/account", json={"action": action}, headers=LOCAL).status_code == 200
            assert paper.control(root) == state
    assert not paper.running(root)


def test_missing_results_say_so(web):
    assert web[0].get("/api/breakout/overview").status_code == 409
    assert web[0].get("/api/breakout/result/otro").status_code == 404
