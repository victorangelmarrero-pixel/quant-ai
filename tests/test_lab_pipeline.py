import json
from datetime import datetime

import numpy as np
import pandas as pd
import pytest

from quant_ai.lab import runner, service, vault
from quant_ai.lab.data import save_dataset, synthetic_sessions
from quant_ai.lab.guard import Cancelled, Guard, hourly_pause
from quant_ai.lab.presets import ORB_MNQ_B, ORB_NQ_A, check_spec
from quant_ai.lab.store import Store


@pytest.fixture(scope="module")
def root(tmp_path_factory):
    path = tmp_path_factory.mktemp("lab")
    s = synthetic_sessions(700, seed=4, start="2021-01-04")
    save_dataset(path, "FALSO", s, {}, "inventado", "NQ")
    return path


def spec(**k):
    small = {"name": "PRUEBA", "dataset": "FALSO", "check": None, "optimizers": {"evaluations": 60, "seeds": 2},
             "reality_check": {"replications": 200, "block": 10, "sensitivity": [5]}, "pbo_blocks": 8,
             "monte_carlo": {"sims": 300, "horizon": 60, "block": 5},
             "walk_forward": {"train": 6, "test": 3, "step": 1, "mode": "móvil"}}  # fmt: skip
    return ORB_MNQ_B | small | {"select": {"metric": "sharpe", "min_trades": 50, "max_drawdown": 50_000}} | k


def free(store, eid):
    return Guard(lambda: store.get(eid)["control"], respect_hours=False, every=0, sleep=lambda s: None)


@pytest.fixture(scope="module")
def finished(root):
    eid = service.queue(root, spec())
    store = Store(root)
    runner.run_one(store, eid, free(store, eid))
    return store, eid


def test_noise_is_rejected_and_everything_is_stored(finished):
    store, eid = finished
    row = store.get(eid)
    assert row["status"] == "REJECTED" and row["reasons"] and row["run_state"] == "done"
    assert (row["possible"], row["attempted"], row["completed"]) == (100_000,) * 3
    table = pd.read_parquet(store.folder(eid) / "configs.parquet")
    assert len(table) == 100_000 and table["config"].is_unique and (table["net"] < 0).any()
    for name in service.RESULTS:
        if name not in ("otro_instrumento", "reserva"):
            assert store.load(eid, name) is not None, name
    assert store.load(eid, "estadística")["pbo"]["combinations"] == 70


def test_holdout_stays_closed_and_unlogged(root, finished):
    store, eid = finished
    assert store.holdout_log() == [] and store.load(eid, "reserva") is None
    with pytest.raises(vault.HoldoutLocked):
        vault.holdout(root, store.get(eid)["spec"], store, eid)


def test_development_object_has_no_later_prices(root):
    dev = vault.development(root, spec())
    assert len(dev.dates) == 420 and dev.s.o.base is None and len(dev.s) == 420


def test_validation_needs_a_frozen_candidate(root):
    store = Store(root)
    eid = service.queue(root, spec(name="SIN-CONGELAR"))
    store.update(eid, run_state="cancelled")
    with pytest.raises(vault.HoldoutLocked):
        vault.validation(root, spec(), store, eid)
    vault.freeze(store, eid, {"config": {"a": 1}})
    assert len(vault.validation(root, spec(), store, eid).dates) == 140
    with pytest.raises(vault.HoldoutLocked):
        vault.freeze(store, eid, {"config": {"a": 2}})


def test_holdout_opens_once_and_the_log_cannot_change(root):
    store = Store(root)
    eid = service.queue(root, spec(name="ABRE"))
    store.update(eid, run_state="cancelled")
    vault.freeze(store, eid, {"config": {"a": 1}})
    store.save(eid, "criteria", {"all_passed": True})
    assert len(vault.holdout(root, spec(), store, eid).dates) == 140
    with pytest.raises(vault.HoldoutLocked):
        vault.holdout(root, spec(), store, eid)
    (entry,) = store.holdout_log()
    assert entry["valid"] and entry["experiment"] == eid
    for sql in (
        "DELETE FROM holdout_access",
        "UPDATE holdout_access SET purpose='x'",
        "DELETE FROM experiments",
    ):
        with pytest.raises(Exception, match="no se"), store.db() as db:
            db.execute(sql)


def test_interrupted_run_continues_and_gives_the_same_answer(root, finished):
    store, first = finished
    eid = service.act(root, first, "rerun")
    assert store.get(eid)["parent"] == first and store.get(eid)["version"] == 2

    class Cut(Guard):
        calls = 0

        def tick(self):
            Cut.calls += 1
            if Cut.calls == 9:
                raise Cancelled

    assert runner.run_one(store, eid, Cut(lambda: None, respect_hours=False)) == "cancelled"
    assert (
        store.get(eid)["run_state"] == "cancelled"
        and len(list((store.folder(eid) / "parts").glob("*.npz"))) >= 5
    )
    service.act(root, eid, "resume")
    assert store.get(eid)["run_state"] == "queued"
    runner.run_one(store, eid, free(store, eid))
    assert store.load(eid, "búsqueda")["blocks_reused"] >= 5
    drop = lambda d: json.dumps({k: v for k, v in d.items() if k != "stage_seconds"}, sort_keys=True)  # noqa: E731
    for name in ("candidate", "estadística", "walk_forward", "monte_carlo", "criteria", "score", "cuentas"):
        assert drop(store.load(eid, name)) == drop(store.load(first, name)), name


def test_pause_blocks_until_resumed(root):
    orders, seen = iter(["pause", "pause", None, None]), []
    g = Guard(lambda: next(orders), seen.append, respect_hours=False, every=0, sleep=lambda s: None)
    g._battery = 1e18
    g.tick()
    assert seen == ["pausado por el usuario", None]
    with pytest.raises(Cancelled):
        Guard(lambda: "cancel", respect_hours=False, every=0).tick()


def test_hourly_pause_window():
    at = lambda m: hourly_pause(datetime(2026, 12, 25, 10, m))  # noqa: E731
    assert at(58) and at(0) and at(4) and not at(5) and not at(57)


def test_reproduction_never_approves(root):
    store = Store(root)
    s = spec(name="REPRO", kind="reproducción", optimizers=None, accounts=None,
             split={"development": ["2021-01-01", "2022-03-31"], "comparison": ["2022-04-01", "2023-06-30"]})  # fmt: skip
    eid = service.queue(root, s)
    runner.run_one(store, eid, free(store, eid))
    assert store.get(eid)["status"] in ("REJECTED", "INCONCLUSIVE") and store.load(eid, "reserva") is None


def test_exports_and_report(root, finished, tmp_path):
    store, eid = finished
    assert len(pd.read_csv(service.export(root, eid, "csv", tmp_path / "a.csv"))) == 100_000
    assert len(pd.read_parquet(service.export(root, eid, "parquet", tmp_path / "a.parquet"))) == 100_000
    data = json.loads(service.export(root, eid, "json", tmp_path / "a.json").read_text())
    assert data["results"]["criteria"]["checks"]
    text = service.report(root, [eid])
    assert "Rechazada" in text and "Posiciones superpuestas: 0" in text


def test_specs_are_checked():
    check_spec(ORB_NQ_A)
    for bad in ({"otro": 1}, {"name": "../x"}, {"kind": "real"}, {"select": {"metric": "win_rate"}}):
        with pytest.raises(ValueError):
            check_spec(ORB_NQ_A | bad)


def test_failed_run_is_recorded(root, monkeypatch):
    store = Store(root)
    eid = service.queue(root, spec(name="ROTA"))
    monkeypatch.setattr(runner.Run, "scan", lambda self: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        runner.run_one(store, eid, free(store, eid))
    assert store.get(eid)["run_state"] == "failed" and "ZeroDivisionError" in store.get(eid)["error"]
    assert any(e["level"] == "error" for e in store.events(eid))
    store.update(eid, run_state="cancelled")


def test_memory_stays_bounded(finished):
    store, eid = finished
    assert np.isfinite(store.get(eid)["peak_mb"]) and store.get(eid)["peak_mb"] < 4000


def test_a_planted_edge_reaches_the_holdout_once(tmp_path):
    """Positive control: the same pipeline that rejects noise must let a real, stable effect through."""
    from dataclasses import replace

    s = synthetic_sessions(900, seed=9, start="2020-01-02")
    side = np.random.default_rng(3).choice([-1, 1], len(s))
    push = np.rint(side[:, None] * np.arange(390) * 6.0).astype(
        np.int32
    )  # each day keeps going where it started
    base = s.o[:, :1] - 64_000
    moved = {k: getattr(s, k) - base + push for k in ("o", "h", "l", "c")}
    save_dataset(tmp_path, "EFECTO", replace(s, **moved), {}, "inventado con efecto", "NQ")
    eid = service.queue(tmp_path, spec(name="CONTROL", dataset="EFECTO", optimizers=None, accounts=None,
                                       account={"capital": 50_000, "ruin": 6_000, "target": 3_000}))  # fmt: skip
    store = Store(tmp_path)
    runner.run_one(store, eid, free(store, eid))
    row = store.get(eid)
    assert row["status"] == "PAPER_TRADING_ELIGIBLE", row["reasons"]
    (entry,) = store.holdout_log()
    assert entry["valid"] and store.load(eid, "reserva")["report"]["metrics"]["net"] > 0


def test_research_cycle_respects_its_budget_and_never_repeats(tmp_path, monkeypatch):
    s = synthetic_sessions(700, seed=4, start="2021-01-04")
    save_dataset(tmp_path, "NQ-1min", s, {}, "inventado", "NQ")
    ran = []
    monkeypatch.setattr(runner, "run_queue", lambda root, limit: ran.append(limit))
    first = runner.research_cycle(tmp_path, max_experiments=1)
    second = runner.research_cycle(tmp_path, max_experiments=5)
    assert (
        len(first) == 1 and second and not set(first) & set(second) and len(ran) == len(first) + len(second)
    )
    assert runner.research_cycle(tmp_path, max_experiments=5) == []
    assert all(Store(tmp_path).get(e)["status"] == "GENERATED" for e in first + second)
