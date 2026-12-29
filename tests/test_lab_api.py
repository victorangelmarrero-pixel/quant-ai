import json
from io import BytesIO

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from test_lab_pipeline import free, spec

from quant_ai.api import lab
from quant_ai.api.app import app
from quant_ai.lab import runner, service
from quant_ai.lab.data import save_dataset, synthetic_sessions
from quant_ai.lab.store import Store

LOCAL = {"x-quant-local": "1"}


@pytest.fixture(scope="module")
def ready(tmp_path_factory):
    root = tmp_path_factory.mktemp("api")
    save_dataset(root, "FALSO", synthetic_sessions(700, seed=4, start="2021-01-04"), {}, "inventado", "NQ")
    eid = service.queue(root, spec(optimizers=None))
    store = Store(root)
    runner.run_one(store, eid, free(store, eid))
    return root, eid


@pytest.fixture
def client(ready, monkeypatch):
    monkeypatch.setattr(lab, "lab_root", lambda: ready[0])
    monkeypatch.setattr(runner, "start", lambda root: True)
    return TestClient(app)


def test_overview_and_results(client, ready):
    d = client.get("/api/lab/overview").json()
    assert (
        d["experiments"][0]["id"] == ready[1]
        and d["spaces"]["ORB"]["possible"] == 100_000
        and not d["running"]
    )
    base = f"/api/lab/experiments/{ready[1]}"
    assert "criteria" in client.get(base).json()["results"]
    assert client.get(f"{base}/result/criteria").json()["checks"]
    assert client.get(f"{base}/result/secreto").status_code == 404
    assert client.get("/api/lab/experiments/nada").status_code == 404


def test_surface_cells_match_the_table(client, ready):
    base = f"/api/lab/experiments/{ready[1]}"
    how = {
        "x": "stop_mult",
        "y": "target_mult",
        "metric": "net",
        "filters": json.dumps({"direction": "largo"}),
    }
    d = client.get(f"{base}/surface", params=how).json()
    assert len(d["x"]) == 10 and len(d["y"]) == 20 and d["count"] == 20_000
    t = pd.read_parquet(Store(ready[0]).folder(ready[1]) / "configs.parquet")
    row = t[t["config"] == d["config"][3][4]].iloc[0]
    assert (row["stop_mult"], row["target_mult"], row["direction"]) == (d["x"][4], d["y"][3], "largo")
    assert row["net"] == pytest.approx(d["z"][3][4])
    assert client.get(f"{base}/surface", params=how | {"metric": "direction"}).status_code == 422


def test_one_configuration_matches_its_stored_metrics(client, ready):
    base = f"/api/lab/experiments/{ready[1]}"
    top = client.get(f"{base}/configs", params={"limit": 3, "min_trades": 50}).json()["rows"][0]
    d = client.get(f"{base}/config/{int(top['config'])}").json()
    dev = d["periods"]["development"]
    assert dev["metrics"]["net"] == pytest.approx(top["net"], abs=0.1)
    assert (
        sum(t["net"] for t in dev["trades"]) == pytest.approx(top["net"], abs=0.5)
        and "holdout" not in d["periods"]
    )


def test_writes_need_the_local_header_and_valid_input(client, ready):
    assert client.post("/api/lab/queue", json={"preset": "ORB-NQ-A"}).status_code == 403
    assert (
        client.post("/api/lab/queue", json={"preset": "ORB-NQ-A"}, headers=LOCAL).status_code == 422
    )  # no data here
    assert client.post("/api/lab/queue", json={"spec": {"name": "../x"}}, headers=LOCAL).status_code == 422
    new = client.post(f"/api/lab/experiments/{ready[1]}/rerun", headers=LOCAL).json()["id"]
    assert client.post(f"/api/lab/experiments/{new}/pause", headers=LOCAL).status_code == 200
    assert client.get(f"/api/lab/experiments/{new}").json()["control"] == "pause"
    assert client.post(f"/api/lab/experiments/{new}/cancel", headers=LOCAL).status_code == 200
    assert client.post(f"/api/lab/experiments/{new}/archive", headers=LOCAL).status_code == 409


def test_account_rules_can_be_tried(client, ready):
    url = f"/api/lab/experiments/{ready[1]}/accounts/simulate"
    d = client.post(url, json={"config": 100, "rules": {"mode": "fija", "target": 500}}, headers=LOCAL).json()
    assert d["segments"]["no visto"]["total"] >= 6
    assert client.post(url, json={"config": 100, "rules": {"mode": "x"}}, headers=LOCAL).status_code == 422


def test_exports(client, ready):
    base = f"/api/lab/experiments/{ready[1]}/export"
    assert len(pd.read_parquet(BytesIO(client.get(f"{base}/parquet").content))) == 100_000
    assert client.get(f"{base}/json").json()["results"]["score"]
    assert client.get(f"{base}/exe").status_code == 422
