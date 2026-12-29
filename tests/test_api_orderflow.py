"""The order-flow page's API: says so when nothing was measured, and never promotes or invents a value."""

import json

import pytest
from fastapi.testclient import TestClient

from quant_ai.api import orderflow
from quant_ai.api.app import app

client = TestClient(app)


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.setattr(orderflow, "lab_root", lambda: tmp_path)
    (tmp_path / "edge" / "results").mkdir(parents=True)
    return tmp_path / "edge" / "results"


def signal(name, t, ok_label="NEGATIVE AFTER COSTS"):
    h = {"key": "100ms", "enough": True, "t": t, "hit": 0.3, "r2": 0.01}
    return {
        "name": name,
        "available": True,
        "first_pass": True,
        "label": ok_label,
        "best": 0,
        "best_key": "100ms",
        "half_life_ms": 50.0,
        "horizons": [h],
        "explains_r2": 0.1,
        "decay": {"delays": [0, 100], "left": [0.4, 0.2]},
        "decay_end": "1000ms",
    }


def market():
    real = {"trades": 40, "net": -2.0, "net_usd": -10.0, "gross_usd": 2.0, "cost_usd": 12.0}
    sims = [
        {"signal": s, "cut": 0.9, "hold": 10, "mode": "taker", "test_real": real, "test_0": real}
        for s in ("a", "b")
    ]
    return {
        "signals": [signal("a", 5), signal("b", 50), signal("c", 99)],
        "simulations": sims,
        "latency": {"realistic_ms": 50},
        "reserve": {
            "signals": {"a": [{"ok": True}], "b": [{"ok": True}], "c": [{"ok": False}]},
            "simulations": [],
        },
        "context_cuts": {},
    }


def test_nothing_measured_is_said_plainly(folder):
    assert client.get("/api/orderflow/overview").status_code == 409


def test_headline_needs_the_reserve_and_missing_markets_stay_empty(folder):
    (folder / "nq.json").write_text(json.dumps(market()))
    d = client.get("/api/orderflow/overview").json()
    rows = d["nq"]["headline"]
    assert [r["name"] for r in rows] == ["b", "a"]  # strongest first; "c" failed on the reserve
    assert (
        rows[0]["move_usd"] == pytest.approx(2.0)
        and rows[0]["arrive_usd"] == pytest.approx(1.5)
        and rows[0]["cost_usd"] == 12.0
    )
    assert rows[0]["hit"] == 0.7  # a signal that points the other way is right when it is wrong
    assert d["nq"]["versions"] == 2 and d["nq"]["positive_real"] == 0
    assert d["qqq"] is None and d["coins"] == {} and d["latency_final"] is None
