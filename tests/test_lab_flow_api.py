"""The order-flow API against a small synthetic day in a temporary laboratory."""

import numpy as np
import pandas as pd
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from quant_ai.api import flow
from quant_ai.lab.flow import mbo

NS, MINUTE = 10**9, 60 * 10**9


@pytest.fixture
def client(tmp_path, monkeypatch):
    rng = np.random.default_rng(0)
    for k, day in enumerate(("2024-01-02", "2024-01-03")):
        start = pd.Timestamp(f"{day} 09:30", tz="America/New_York").value
        n = 40_000
        ts = start + np.sort(rng.integers(0, 390 * MINUTE, n))
        price = 60_000 + 50 * k + np.cumsum(rng.choice([-1, 0, 1], n))
        t = pd.DataFrame({"ts": ts, "price": price.astype("int32"), "size": rng.geometric(0.4, n).astype("int32"),
                          "side": rng.choice([-1, 1], n).astype("int8")})  # fmt: skip
        last = price[np.searchsorted(ts, start + np.arange(23_400) * NS, side="right").clip(1) - 1]
        depth = np.zeros((23_400, 2, 2, 20), np.int32)
        depth[:, 0, 0], depth[:, 1, 0] = last[:, None] - np.arange(20), last[:, None] + 1 + np.arange(20)
        depth[:, :, 1] = rng.integers(1, 40, (23_400, 2, 20))
        e = pd.DataFrame(
            {
                "bucket": np.arange(400),
                "side": "B",
                "price": 60_000,
                "añadida": 5,
                "retirada": 3,
                "ejecutada": 2,
            }
        )
        report = {"day": day, "tick": 0.25, "volume": int(t["size"].sum()), "symbols": ["X"]}
        mbo.save_day(
            tmp_path,
            f"NQ-{day}",
            {"trades": t, "events": e, "depth": depth, "report": report, "start": start},
        )
    monkeypatch.setattr(flow, "lab_root", lambda: tmp_path)
    for f in (flow._load, flow._day, flow._bars, flow._family, flow._ledger):
        f.cache_clear()
    app = FastAPI()
    app.include_router(flow.router)
    yield TestClient(app)
    for f in (flow._load, flow._day, flow._bars, flow._family, flow._ledger):
        f.cache_clear()


def get(client, path, **q):
    r = client.get(f"/api/lab/flow/{path}", params=q)
    assert r.status_code == 200, r.text
    return r.json()


def test_every_section_answers_with_reconciled_numbers(client):
    o = get(client, "overview")
    assert (
        len(o["days"]) == 2 and len(o["strategies"]) == 10 and o["studies"] == {"largo": None, "corto": None}
    )
    first, second = get(client, "day/NQ-2024-01-02"), get(client, "day/NQ-2024-01-03")
    assert (
        first["previous_value"] is None and second["previous_value"]["val"] < second["previous_value"]["vah"]
    )
    b = second["bars"]
    assert sum(b["volume"]) == second["report"]["volume"] == second["profile"]["total"] and len(
        second["auction"]
    ) == len(b["c"])
    assert b["cvd"][-1] == sum(b["buy"]) - sum(b["sell"])
    f = get(client, "footprint/NQ-2024-01-03", first=10, count=3)
    assert [sum(x["total"]) for x in f["bars"]] == b["volume"][10:13]
    assert len(get(client, "footprint/NQ-2024-01-03", kind="rango", size=40)["bars"]) > 1
    h = get(client, "heatmap/NQ-2024-01-03", start=600, seconds=300)
    assert len(h["quantity"]) == len(h["price"]) and len(h["quantity"][0]) == len(h["second"])
    inside = [t for t in h["trades"]]
    assert sum(t["size"] for t in inside) > 0 and len(h["flow"]["second"]) == 60
    ladder = get(client, "ladder/NQ-2024-01-03", second=900)
    assert len(ladder["rows"]) == 40 and [w["levels"] for w in ladder["windows"]] == [3, 5, 10, 20]
    top = get(client, "level/NQ-2024-01-03", price=ladder["rows"][20]["price"], side="compra")
    assert any(top["quantity"]) and None in top["quantity"]


def test_profile_at_a_moment_does_not_include_later_trades(client):
    b = get(client, "day/NQ-2024-01-03")["bars"]
    p = get(client, "profile/NQ-2024-01-03", second=1_800)
    assert p["total"] == sum(b["volume"][:30]) and p["poc"] == pytest.approx(b["poc"][29], abs=2)


def test_bad_requests_are_refused(client):
    for path, code in (("day/NQ-1999-01-01", 404), ("day/NQ-2024-01-03?kind=x", 422), ("day/NQ-2024-01-03?kind=transacciones&size=99999", 422),
                       ("trades?side=x", 422), ("trades", 404), ("scan?date=2024-01-03", 404), ("heatmap/..%2Fx", 404)):  # fmt: skip
        assert client.get(f"/api/lab/flow/{path}").status_code == code, path
