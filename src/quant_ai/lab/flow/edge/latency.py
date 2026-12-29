"""How late this computer is. Everything comes from public messages; what needs a real order stays unavailable."""

from __future__ import annotations

import json
import time
from pathlib import Path

import numpy as np
import pandas as pd

from quant_ai.lab.flow.edge.collect import replay
from quant_ai.lab.flow.edge.features import NAMES, Live

UNMEASURED = {
    "acuse del broker": "solo se conoce mandando órdenes; aquí cuenta como cero",
    "llenado": "solo se conoce mandando órdenes; aquí cuenta como cero",
    "revisión de riesgo del broker": "no la publican; aquí cuenta como cero",
}


def spread(ms) -> dict:
    x = np.asarray(ms, float)
    return {"n": len(x), "p5": float(np.quantile(x, 0.05)), "p50": float(np.median(x)), "p95": float(np.quantile(x, 0.95)), "p99": float(np.quantile(x, 0.99))}


def _iso(s: str) -> float:
    return pd.Timestamp(s).value / 1e6


def network(paths: list[Path]) -> dict:
    """Arrival delay per venue corrected by our clock error against a public time server, and round trips on a warm connection.

    Without a time-server reading the arrival delay is not reported: a wrong clock would look like a fast or slow feed.
    """
    late, trips, own = {"coinbase libro": [], "coinbase operaciones": [], "binance.us operaciones": []}, {}, []
    for path in paths:
        for at, venue, m in replay(path):
            ms = at / 1e6
            if venue == "reloj":
                if m.get("venue") == "ntp":
                    own.append((m["offset"] * 1e3, m["error"] * 1e3))
                elif m.get("ok"):
                    trips.setdefault(m["venue"], []).append(m["trip"] * 1e3)
            elif venue == "coinbase" and m.get("type") in ("l2update", "match"):
                late["coinbase libro" if m["type"] == "l2update" else "coinbase operaciones"].append(ms - _iso(m["time"]))
            elif venue == "binance.us" and m.get("stream", "").endswith("@trade"):
                late["binance.us operaciones"].append(ms - m["data"]["E"])
    offset, error = (float(np.median([o for o, _ in own])), float(np.median([e for _, e in own]))) if own else (None, None)
    return {"arrival_ms": {k: spread(np.array(v) + offset) for k, v in late.items() if v and own},
            "round_trip_ms": {k: spread(v) for k, v in trips.items()}, "clock_offset_ms": offset, "clock_error_ms": error}  # fmt: skip


def computing(messages=20_000) -> dict:
    """Time to read a message, update the OFI, score 45 signals with a linear model and decide."""
    raw = json.dumps({"type": "l2update", "product_id": "BTC-USD", "changes": [["buy", "49852.51", "0.10"]], "time": "2026-12-25T23:34:47.623103Z"})
    live, w, x = Live(), np.random.default_rng(0).normal(size=len(NAMES)), np.zeros(len(NAMES))
    clock, out = time.perf_counter_ns, {"leer": [], "señal": [], "modelo": [], "decidir": []}
    for i in range(messages):
        a = clock()
        m = json.loads(raw)
        price, size = float(m["changes"][0][1]), float(m["changes"][0][2])
        b = clock()
        x[0] = live.update(i * 1_000_000, price - i % 3, size + i % 7, price + 1 + i % 2, size)
        c = clock()
        score = float(w @ x)
        e = clock()
        _ = 1 if score > 1 else -1 if score < -1 else 0
        f = clock()
        for k, v in zip(out, (b - a, c - b, e - c, f - e), strict=True):
            out[k].append(v / 1e6)
    total = np.sum([out[k] for k in out], 0)
    return {k: spread(v) for k, v in out.items()} | {"total": spread(total)}


def total(net: dict, comp: dict, feed="coinbase operaciones", venue="coinbase") -> dict:
    """Realistic = arrival + computing + half a round trip, all at their median. Pessimistic = all at their 95th percentile."""
    parts = lambda q: (net["arrival_ms"][feed][q], comp["total"][q], net["round_trip_ms"][venue][q] / 2)  # noqa: E731
    return {"realistic_ms": float(sum(parts("p50"))), "pessimistic_ms": float(sum(parts("p95"))),
            "parts": {q: dict(zip(("llegada", "cálculo", "salida"), map(float, parts(q)), strict=True)) for q in ("p50", "p95")}}  # fmt: skip
