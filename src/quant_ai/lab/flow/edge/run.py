"""python -m quant_ai.lab.flow.edge.run latency | nq | nq-reserve | qqq | coins. Research only: reads files, sends no orders.

The reserve is a separate step that needs the closed list of the test day and refuses to run twice.
"""

from __future__ import annotations

import argparse
import json
import time
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd

from quant_ai.lab.data import lab_root
from quant_ai.lab.flow.edge import classify, context, execute, features, latency, sources, study
from quant_ai.lab.guard import hourly_pause

DESIGN, TEST, RESERVE = "2024-06-04", "2024-06-05", "2024-06-06"
QQQ_DESIGN = ["2026-11-02", "2026-11-03", "2026-11-04", "2026-11-05", "2026-11-06"]
QQQ_TEST = ["2026-11-09", "2026-11-10", "2026-11-11", "2026-11-12", "2026-11-13"]


def note(text: str):
    while hourly_pause():
        time.sleep(5)
    print(f"{datetime.now():%H:%M:%S} {text}", flush=True)


def results(root: Path) -> Path:
    return root / "edge" / "results"


def read(root: Path, name: str) -> dict:
    return json.loads((results(root) / f"{name}.json").read_text())


def save(root: Path, name: str, data: dict):
    study.write(results(root) / f"{name}.json", data | {"written": datetime.now(UTC).isoformat(timespec="seconds")})


def yesterday(root: Path, day: str) -> tuple[float, float]:
    """High and low, in ticks, of the regular session before `day`."""
    with np.load(root / "datasets" / "NQ-1min" / "sessions.npz") as z:
        k = int(np.searchsorted(z["dates"], np.datetime64(day))) - 1
        n = int(z["close_min"][k])
        return float(z["h"][k, :n].max()), float(z["l"][k, :n].min())


def nq(root: Path, day: str) -> study.Sample:
    return study.Sample.of([sources.nq(root, day)], {f"NQ {day}": yesterday(root, day)})


def labelled(first: dict, reserve: dict | None, days: int, contexts: dict) -> dict:
    """Adds the label and its reason to every signal, and what each version did on the reserve."""
    sims = first["simulations"]
    if reserve:
        done = {tuple(v[k] for k in ("signal", "cut", "hold", "mode")): v["reserve_real"] for v in reserve["simulations"]}
        for v in sims:
            v["reserve_real"] = done.get(tuple(v[k] for k in ("signal", "cut", "hold", "mode")))
    for row in first["signals"]:
        row["contexts_confirmed"] = contexts.get(row["name"], [])
        row["label"], row["why"] = classify.label(row, reserve and reserve["signals"], sims, first["luck"], days)
        row["label_es"] = classify.LABELS[row["label"]]
    return first


def example(root: Path, day: str, first: dict) -> dict:
    """One real round trip of the strongest signal, with the book that was there, and a second count of overlaps."""
    d = sources.nq(root, day)
    v = next(s for s in first["simulations"] if (s["signal"], s["cut"], s["hold"], s["mode"]) == ("desbalance_mejor", 0.99, 10, "taker"))
    t, X, _ = features.compute(d)
    k, side = execute.signals(X[features.NAMES.index("desbalance_mejor")], v["low"], v["high"])
    trades = execute.taker(d, t[k], side, int(first["latency"]["realistic_ms"] * 1e6), 10 * 10**9)
    open_until, overlaps = 0, 0
    for r in trades:
        overlaps += int(r["signal"] < open_until)
        open_until = r["exit"]
    r = trades[len(trades) // 2]
    i, j, clock = d.at(r["entry"]), d.at(r["exit"]), lambda x: str(pd.Timestamp(int(x), tz="America/New_York"))
    long = r["side"] > 0
    return {"signal": "desbalance_mejor", "side": "compra" if long else "venta", "decided": clock(r["signal"]), "entered": clock(r["entry"]), "left": clock(r["exit"]),
            "entry_price": float((d.ask if long else d.bid)[i] * d.tick), "exit_price": float((d.bid if long else d.ask)[j] * d.tick),
            "result_usd": float(execute.net_ticks(trades[len(trades) // 2 : len(trades) // 2 + 1], "NQ")[0] * 5), "trades": len(trades), "overlaps": overlaps}  # fmt: skip


def activity(d: features.Day) -> dict:
    """What happened in the book that day: orders against trades, and how fast the spread closes after it opens."""
    f = {k: int(v[-1] - v[0]) for k, v in d.flows.items()}
    spread = d.ask - d.bid
    wide = np.r_[False, spread > np.median(spread), False]
    a, b = np.flatnonzero(~wide[:-1] & wide[1:]), np.flatnonzero(wide[:-1] & ~wide[1:])
    b = np.minimum(b, len(d.ts) - 1)
    ms = (d.ts[b] - d.ts[a]) / 1e6
    executed = f["fil_b"] + f["fil_a"]
    return {"day": d.name, "states": len(d.ts), "trades": len(d.tts), "contracts": int(d.tsize.sum()), "added": f["add_b"] + f["add_a"], "cancelled": f["can_b"] + f["can_a"],
            "executed": executed, "cancel_per_trade": (f["can_b"] + f["can_a"]) / max(executed, 1), "orders_new": f["n_add"], "orders_cancelled": f["n_can"], "orders_modified": f["n_mod"],
            "cancel_to_order": f["n_can"] / max(f["n_add"], 1), "spread_ticks": float(np.average(spread[:-1], weights=np.diff(d.ts))),
            "spread_recovery_ms": {"p50": float(np.median(ms)), "p95": float(np.quantile(ms, 0.95)), "times": len(ms)}, "halts": len(d.closed)}  # fmt: skip


def by_minute(d: features.Day) -> dict:
    """OFI, net traded contracts and price, one point a minute."""
    t, X, _ = features.compute(d)
    k = np.arange(0, len(t), 600)
    row = lambda n: [round(float(v), 4) for v in X[features.NAMES.index(n)][k]]  # noqa: E731
    return {"day": d.name, "time": [f"{x:%H:%M}" for x in pd.to_datetime(t[k], utc=True).tz_convert("America/New_York")], "ofi": row("ofi_60s"),
            "trades": row("desbalance_operaciones_60s"), "price": [float(v) * d.tick for v in d.mid[d.at(t[k])]]}  # fmt: skip


def finish(root: Path):
    """Joins the test day and the opened reserve, applies the written labels, and keeps one real trade."""
    first, opened = read(root, "nq-test"), read(root, "nq-reserve")
    save(root, "nq", labelled(first, opened, 3, opened["contexts"]) | {"reserve": opened, "days": 3, "example": example(root, TEST, first),
         "activity": [activity(sources.nq(root, day)) for day in (DESIGN, TEST, RESERVE)], "by_minute": by_minute(sources.nq(root, TEST)),
         "context_definitions": context.DEFINITIONS, "missing": context.MISSING})  # fmt: skip


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="quant_ai.lab.flow.edge.run", description=__doc__)
    p.add_argument("step", choices=["latency", "nq", "nq-reserve", "label", "qqq", "coins"])
    p.add_argument("--name", default=None, help="nombre del resultado")
    p.add_argument("--root", type=Path, default=None)
    a = p.parse_args(argv)
    root = lab_root(a.root)
    recordings = sorted((root / "edge" / "raw").glob("*.jsonl.gz"))
    note(f"empieza {a.step}")
    if a.step == "latency":
        net, comp = latency.network(recordings), latency.computing()
        save(root, a.name or "latency", latency.total(net, comp) | {"network": net, "computing": comp, "unmeasured": latency.UNMEASURED, "recordings": [f.name for f in recordings]})
    elif a.step == "nq":
        if (results(root) / "nq-reserve.json").exists():
            raise SystemExit("La reserva ya se abrió: la prueba no se repite.")
        r = study.explore("NQ", "NQ", nq(root, DESIGN), nq(root, TEST), read(root, "latency"), note=note)
        save(root, a.name or "nq-test", r)
    elif a.step == "nq-reserve":
        if (results(root) / "nq-reserve.json").exists():
            raise SystemExit("La reserva ya se abrió una vez.")
        first, design, reserve = read(root, "nq-test"), nq(root, DESIGN), nq(root, RESERVE)
        opened = study.confirm(first, reserve, design)
        note("contextos")
        contexts = study.by_context(first, design, nq(root, TEST), reserve)
        save(root, "nq-reserve", opened | {"contexts": contexts})
        finish(root)
    elif a.step == "label":
        finish(root)
    elif a.step == "qqq":
        folder = root / "edge" / "hft" / "datos" / "qqq"
        day = lambda days: study.Sample.of([sources.qqq(folder, d, part) for d in days for part in ("am", "pm")])  # noqa: E731
        r = study.explore("QQQ", "QQQ", day(QQQ_DESIGN), day(QQQ_TEST), read(root, "latency"), note=note)
        save(root, "qqq", labelled(r, None, 10, {}) | {"days": 10})
    else:
        for coin in ("BTC", "ETH", "SOL"):
            days = sources.coinbase(recordings, coin)
            if sum(d.end - d.start for d in days) < 2400 * 10**9:
                note(f"{coin}: grabación corta")
                continue
            # First half of the recording against the second half. Measurement only: it approves nothing.
            first, second = sources.halves(days)
            r = study.explore(coin, "NQ", study.Sample.of(first), study.Sample.of(second), read(root, "latency"), precision_ms=50, trade=False, note=note)
            save(root, f"coin-{coin}", r)
    note("listo")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
