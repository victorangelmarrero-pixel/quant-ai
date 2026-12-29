"""What the command line and the dashboard may do: queue, control, export and report. Nothing here can place an order."""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from quant_ai.lab.data import dataset_meta
from quant_ai.lab.presets import check_spec
from quant_ai.lab.store import FINAL, Store, clean

ACTIONS = ("pause", "resume", "cancel", "rerun", "archive")


def queue(root: Path, spec: dict, parent: str | None = None) -> str:
    spec = check_spec(spec)
    return Store(root).create(spec, dataset_meta(root, spec["dataset"])["fingerprint"], parent)


def act(root: Path, eid: str, action: str) -> str:
    store = Store(root)
    row = store.get(eid)
    state = row["run_state"]
    if action == "pause" and state in ("queued", "running", "paused"):
        store.update(eid, control="pause")
    elif action == "resume" and state in ("queued", "running", "paused", "cancelled", "failed"):
        store.update(
            eid, control=None, **({"run_state": "queued"} if state in ("cancelled", "failed") else {})
        )
    elif action == "cancel" and state == "queued":
        store.update(eid, run_state="cancelled", control=None)
    elif action == "cancel" and state in ("running", "paused"):
        store.update(eid, control="cancel")
    elif action == "rerun":
        return store.create(row["spec"], row["fingerprint"], eid)
    elif action == "archive" and row["status"] in FINAL and state == "done":
        store.update(eid, status="ARCHIVED")
        store.event(eid, f"archivado; antes estaba en {row['status']}")
        return eid
    else:
        raise ValueError(f"no se puede hacer {action} con un experimento en estado {state}")
    store.event(
        eid, {"pause": "pausa pedida", "resume": "reanudar pedido", "cancel": "cancelación pedida"}[action]
    )
    return eid


RESULTS = ("búsqueda", "optimizadores", "candidate", "estadística", "walk_forward", "comparación", "informes", "robustez",
           "monte_carlo", "regímenes", "fricciones", "cuentas", "otro_instrumento", "criteria", "score", "reserva")  # fmt: skip


def export(root: Path, eid: str, kind: str, output: Path) -> Path:
    store = Store(root)
    row, folder = store.get(eid), store.folder(eid)
    if kind == "json":
        everything = {"experiment": row, "results": {n: store.load(eid, n) for n in RESULTS}, "events": store.events(eid),
                      "holdout_log": store.holdout_log()}  # fmt: skip
        Path(output).write_text(json.dumps(clean(everything), ensure_ascii=False))
    else:
        frame = pd.read_parquet(folder / "configs.parquet")
        frame.to_csv(output, index=False) if kind == "csv" else frame.to_parquet(output, index=False)
    return Path(output)


def report(root: Path, ids=None) -> str:
    from quant_ai.lab.report import render

    store = Store(root)
    return render(store, [store.get(i) for i in ids] if ids else store.list())
