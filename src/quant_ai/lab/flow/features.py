"""Order-flow features per bar with a written definition and an availability flag. All look backwards only."""

from __future__ import annotations

import numpy as np
import pandas as pd

from quant_ai.lab.flow import detect, profile
from quant_ai.lab.flow.bars import Bars, delta_table, imbalances, percentile, rolling_sum
from quant_ai.lab.flow.depth import imbalance

# name: (data tier, definition). `t` is the bar that just closed.
DEFINITIONS = {
    "desequilibrio_agresor": (2, "(compras − ventas) / (compras + ventas) de la barra t"),
    "volumen_relativo": (2, "percentil del volumen de t entre las 60 barras anteriores"),
    "delta": (2, "compras agresivas − ventas agresivas de t"),
    "cvd": (2, "suma del delta desde la apertura hasta t"),
    "aceleracion_delta": (2, "segunda diferencia de la suma del delta de 5 barras"),
    "divergencia_delta": (2, "+1 si hubo divergencia alcista en las últimas 10 barras, −1 bajista, 0 ninguna"),
    "absorcion": (2, "suma de lado × fuerza de las absorciones de las últimas 10 barras"),
    "agotamiento": (2, "suma de lados de los agotamientos de las últimas 10 barras"),
    "iniciativa": (2, "suma de lado × esfuerzo de las iniciativas de las últimas 10 barras"),
    "atrapados": (2, "suma de lados de los posibles atrapados de las últimas 10 barras"),
    "ticks_por_contrato": (2, "movimiento a favor del delta / |delta| de t"),
    "congestion": (2, "volumen de 6 barras / rango de esas 6 barras en ticks"),
    "imbalances_apilados": (2, "pilas compradoras − vendedoras de t (diagonal, 300%, mínimo 10 contratos, filas de 1 punto)"),
    "distancia_poc": (2, "(cierre − POC en desarrollo) / ancho del área de valor"),
    "distancia_vah": (2, "(cierre − VAH en desarrollo) / ancho del área de valor"),
    "distancia_val": (2, "(cierre − VAL en desarrollo) / ancho del área de valor"),
    "distancia_vwap": (2, "(cierre − VWAP) / ancho del área de valor"),
    "migracion_poc": (2, "cambio del POC en desarrollo en 30 barras / ancho del área de valor"),
    "aceptacion": (2, "barras seguidas cerrando fuera del área en desarrollo de la barra anterior, con signo"),
    "grandes": (2, "(compras − ventas grandes) / volumen, últimas 10 barras; grande = percentil 99 de lo anterior"),
    "desequilibrio_libro": (3, "(compra − venta mostrada) / total, 5 niveles, al cerrar t"),
    "desequilibrio_libro_20": (3, "igual con 20 niveles"),
    "persistencia": (3, "correlación de la cantidad mostrada por nivel entre el inicio y el final de t"),
    "cancelacion": (3, "cantidad retirada / (retirada + ejecutada) cerca del precio durante t"),
    "reposicion": (3, "cantidad añadida / (retirada + ejecutada) cerca del precio durante t"),
}  # fmt: skip


def compute(b: Bars, *, large: pd.DataFrame | None = None, depth: np.ndarray | None = None, events: pd.DataFrame | None = None,
            start: int | None = None, bucket=5) -> pd.DataFrame:  # fmt: skip
    """One row per bar. A feature whose data is missing stays NaN and its flag `tiene_<name>` is False."""
    n, d = len(b), delta_table(b)
    x = pd.DataFrame(np.nan, index=range(n), columns=list(DEFINITIONS))
    x["desequilibrio_agresor"], x["delta"], x["cvd"] = d["delta_pct"], d["delta"], d["cvd"]
    x["volumen_relativo"], x["aceleracion_delta"] = percentile(b.volume), d["acceleration"]
    x["ticks_por_contrato"] = detect.effort_result(b)["ticks_per_contract"]

    def recent(found, value):
        v = np.zeros(n)
        for e in found:
            v[e.known] += value(e)
        return rolling_sum(v, 10)

    x["divergencia_delta"] = np.sign(recent(detect.divergence(b), lambda e: e.side))
    x["absorcion"] = recent(detect.absorption(b), lambda e: e.side * e.measures["force"])
    x["agotamiento"] = recent(detect.exhaustion(b), lambda e: e.side)
    x["iniciativa"] = recent(detect.initiative(b), lambda e: e.side * e.measures["effort"])
    x["atrapados"] = recent(detect.trapped(b), lambda e: e.side)
    high, low = pd.Series(b.h).rolling(6).max(), pd.Series(b.l).rolling(6).min()
    x["congestion"] = pd.Series(b.volume).rolling(6).sum() / (high - low).clip(lower=1)
    stacks = []
    for i in range(n):
        s = imbalances(b.cells(i, 4), 3.0, 10, 3, 4)["stacked"]
        stacks.append(sum(1 if k["side"] == "compra" else -1 for k in s))
    x["imbalances_apilados"] = stacks
    v = profile.developing(b)
    width = np.maximum(v["vah"] - v["val"], 1)
    for k in ("poc", "vah", "val", "vwap"):
        x[f"distancia_{k}"] = (b.c - v[k]) / width
    x["migracion_poc"] = (pd.Series(v["poc"]) - pd.Series(v["poc"]).shift(30)) / width
    run, streak = 0, np.full(n, np.nan)
    for i in range(1, n):
        now = 1 if b.c[i] > v["vah"][i - 1] else -1 if b.c[i] < v["val"][i - 1] else 0
        run = run + now if now and np.sign(run) in (0, now) else now
        streak[i] = run
    x["aceptacion"] = streak
    if large is not None:
        at = np.searchsorted(b.end, large["ts"].to_numpy(), side="right")
        ok = at < n
        net = np.bincount(at[ok], (large["side"] * large["size"]).to_numpy(float)[ok], n)
        x["grandes"] = rolling_sum(net, 10) / np.maximum(rolling_sum(b.volume, 10), 1)
    if depth is not None:
        s = np.clip((b.end - start) // 10**9 - 1, 0, len(depth) - 1).astype(int)
        s0 = np.clip((b.start - start) // 10**9, 0, len(depth) - 1).astype(int)
        x["desequilibrio_libro"], x["desequilibrio_libro_20"] = (
            imbalance(depth, 5)[s],
            imbalance(depth, 20)[s],
        )
        keep = []
        for a, z in zip(s0, s, strict=True):
            old = {(k, int(p)): int(q) for k in (0, 1) for p, q in zip(*depth[a, k], strict=True) if q}
            new = {(k, int(p)): int(q) for k in (0, 1) for p, q in zip(*depth[z, k], strict=True) if q}
            both = [(old[k], new[k]) for k in old.keys() & new.keys()]
            u = np.array(both, float)
            keep.append(np.corrcoef(u.T)[0, 1] if len(both) >= 8 and u.std(0).min() > 0 else np.nan)
        x["persistencia"] = keep
    if events is not None:
        g = events.groupby("bucket")[["añadida", "retirada", "ejecutada"]].sum()
        ends = start + (g.index.to_numpy(np.int64) + 1) * bucket * 10**9
        at = np.searchsorted(b.end, ends, side="left")
        ok = at < n
        add, gone, done = (
            np.bincount(at[ok], g[c].to_numpy(float)[ok], n) for c in ("añadida", "retirada", "ejecutada")
        )
        out = gone + done
        x["cancelacion"] = np.where(out > 0, gone / np.maximum(out, 1), np.nan)
        x["reposicion"] = np.where(out > 0, add / np.maximum(out, 1), np.nan)
    flags = x.notna().rename(columns=lambda c: f"tiene_{c}")
    return pd.concat([x, flags], axis=1)
