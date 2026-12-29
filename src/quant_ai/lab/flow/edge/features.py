"""Order-flow signals on a fixed decision grid. Every value uses only book states and trades with time <= the decision.

Positive means "should go up". Windows are sums of event contributions, so nothing is smoothed forward and nothing waits.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from quant_ai.lab.flow.edge.tape import FLOWS, L, ofi

WINDOWS = (1, 10, 60)  # seconds
STEP = 100_000_000  # decide every 100 ms
WARM = 300  # seconds skipped after the open: the longest history any signal needs
HISTORY = 300  # seconds of trailing history for typical sizes

# name: (family, data needed, observed or derived, definition with w = window)
WINDOWED = {
    "ofi": ("libro", "mejor oferta", "observado", "suma de e_n en w"),
    "ofi_normalizado": ("libro", "mejor oferta", "observado", "(OFI − mediana) / MAD de los 5 minutos anteriores"),
    "ofi_profundidad": ("libro", "mejor oferta", "observado", "OFI / profundidad media de la mejor oferta en w"),
    "ofi_5_niveles": ("libro", "5 niveles", "observado", "suma de e_n de los 5 niveles / profundidad media por nivel en w"),
    "desbalance_operaciones": ("operaciones", "operaciones", "observado", "(compras − ventas agresivas) / total en w"),
    "aceleracion_ofi": ("libro", "mejor oferta", "observado", "OFI/profundidad en w menos el de la ventana anterior"),
    "persistencia_ofi": ("libro", "mejor oferta", "observado", "promedio del signo del OFI en 5 ventanas seguidas"),
    "divergencia_ofi_precio": ("libro", "mejor oferta", "observado", "OFI en desviaciones menos movimiento en desviaciones"),
    "retiros": ("libro", "cada orden", "derivado", "(retirado en venta − retirado en compra) / total, 5 niveles"),
    "ordenes_nuevas": ("libro", "cada orden", "observado", "(añadido en compra − añadido en venta) / total, 5 niveles"),
    "reposicion": ("libro", "cada orden", "derivado", "(repuesto en compra − repuesto en venta) / ejecutado; repuesto = min(añadido, ejecutado)"),
    "absorcion": ("operaciones", "operaciones", "derivado", "−delta / volumen típico × (1 − movimiento / movimiento típico), mínimo 0"),
    "agotamiento": ("operaciones", "operaciones", "derivado", "−signo del movimiento × caída del volumen entre las dos mitades de w"),
    "precio_reciente": ("precio", "mejor oferta", "observado", "movimiento del precio medio en w (control, no es order flow)"),
}  # fmt: skip
SNAPSHOT = {
    "desbalance_mejor": ("libro", "mejor oferta", "observado", "(compra − venta) / total en la mejor oferta"),
    "desbalance_5": ("libro", "5 niveles", "observado", "(compra − venta) / total en 5 niveles"),
    "microprecio": ("libro", "mejor oferta", "observado", "microprecio − precio medio, en ticks"),
}
NAMES = [f"{k}_{w}s" for k in WINDOWED for w in WINDOWS] + list(SNAPSHOT)


def info(name: str) -> tuple:
    return SNAPSHOT.get(name) or WINDOWED[name.rsplit("_", 1)[0]]


@dataclass
class Day:
    """One continuous stretch of book states and trades. Prices in ticks, times in nanoseconds."""

    name: str
    ts: np.ndarray
    bid: np.ndarray
    ask: np.ndarray
    qb: np.ndarray  # (levels, states)
    qa: np.ndarray
    pb: np.ndarray
    pa: np.ndarray
    flows: dict  # cumulative, empty when the feed has no single orders
    tts: np.ndarray
    tprice: np.ndarray
    tsize: np.ndarray
    tside: np.ndarray
    start: int
    end: int
    tick: float
    closed: tuple = ()  # (from, until): the market was not trading; nothing fills there

    def __post_init__(self):
        self.mid = (self.bid + self.ask) / 2.0
        jump = np.flatnonzero(np.diff(self.mid) != 0) + 1
        self.jump_ts, self.jump_mid = self.ts[jump], self.mid[jump]

    def at(self, t):
        """Index of the last state known at time t."""
        return np.searchsorted(self.ts, t, side="right") - 1

    def tradable(self, t):
        """The same times, moved to the reopening when they fall in a halt."""
        for begin, reopen in self.closed:
            t = np.where((t >= begin) & (t < reopen), reopen, t)
        return t

    def grid(self, step=STEP):
        n = (self.end - self.start) // 10**9 - WARM
        return self.start + WARM * 10**9 + np.arange(n * 10**9 // step, dtype=np.int64) * step


def from_tape(name, states: pd.DataFrame, trades: pd.DataFrame, report: dict) -> Day:
    c = lambda k: np.stack([states[f"{k}{i}"].to_numpy() for i in range(L)])  # noqa: E731
    pb, qb, pa, qa = c("pb"), c("qb"), c("pa"), c("qa")
    flows = {k: states[k].to_numpy(np.int64) for k in FLOWS if k in states}
    ts, good, closed = states["ts"].to_numpy(np.int64), pa[0] > pb[0], ()
    if not good.all():
        # A crossed book means the exchange is not matching (a halt around news). Those states are not prices.
        change = np.diff(np.r_[1, good.astype(int), 1])
        begin, reopen = np.flatnonzero(change < 0), np.flatnonzero(change > 0)
        closed = tuple((int(ts[a]), int(ts[b]) if b < len(ts) else report["end"]) for a, b in zip(begin, reopen, strict=True))
        ts, pb, qb, pa, qa = ts[good], pb[:, good], qb[:, good], pa[:, good], qa[:, good]
        flows = {k: v[good] for k, v in flows.items()}
    return Day(name, ts, pb[0], pa[0], qb, qa, pb, pa, flows, trades["ts"].to_numpy(np.int64),
               trades["price"].to_numpy(), trades["size"].to_numpy(), trades["side"].to_numpy(), report["start"], report["end"], report["tick"], closed)  # fmt: skip


def _ratio(a, b):
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(b > 0, a / np.where(b > 0, b, 1), 0.0)


def _trailing(x, how, step=STEP, seconds=HISTORY):
    """Rolling statistic sampled once per second and lagged one second, so it never sees the current value."""
    each = int(10**9 // step)
    s = pd.Series(x[::each]).rolling(seconds, min_periods=30)
    v = (s.median() if how == "median" else s.std() if how == "std" else s.mean()).shift(1).bfill().to_numpy()
    return np.repeat(v, each)[: len(x)]


def compute(d: Day, step=STEP) -> tuple[np.ndarray, np.ndarray, dict]:
    """(decision times, matrix signals × times as float32, sums needed elsewhere). A signal without its data stays NaN."""
    t = d.grid(step)
    zero = lambda c: np.concatenate([[0], np.cumsum(c, dtype=np.float64)])  # noqa: E731
    e = np.stack([ofi(d.pb[i], d.qb[i], d.pa[i], d.qa[i]) for i in range(L)])
    c1, c5 = zero(e[0]), zero(e.sum(0))
    d1, d5 = zero((d.qb[0] + d.qa[0]) / 2), zero((d.qb.sum(0) + d.qa.sum(0)) / (2 * L))
    del e
    buy, sell = zero(d.tsize * (d.tside > 0)), zero(d.tsize * (d.tside < 0))
    # The grid is extended back so every window is a difference of two lookups.
    look = lambda c, s, x: c[np.searchsorted(s, x, side="right")]  # noqa: E731
    out, deep = {}, bool(d.pb[1:].any())
    now = np.maximum(d.at(t), 0)
    b, a, q, k = d.bid[now], d.ask[now], d.qb[:, now], d.qa[:, now]
    for w in WINDOWS:
        W = w * 10**9
        n = np.maximum(np.searchsorted(d.ts, t, "right") - np.searchsorted(d.ts, t - W, "right"), 1)
        win = lambda c, s, back=0, W=W: look(c, s, t - back * W) - look(c, s, t - (back + 1) * W)  # noqa: E731
        o = win(c1, d.ts)
        depth = np.maximum(win(d1, d.ts) / n, 1e-9)
        n0 = np.maximum(np.searchsorted(d.ts, t - W, "right") - np.searchsorted(d.ts, t - 2 * W, "right"), 1)
        before = win(c1, d.ts, 1) / np.maximum(win(d1, d.ts, 1) / n0, 1e-9)
        move = d.mid[now] - d.mid[np.maximum(d.at(t - W), 0)]
        up, down = win(buy, d.tts), win(sell, d.tts)
        volume = up + down
        med = _trailing(o, "median", step)
        mad = 1.4826 * _trailing(np.abs(o - med), "median", step)
        typical, so = np.maximum(_trailing(move, "std", step), 1e-9), np.maximum(_trailing(o, "std", step), 1e-9)
        out[f"ofi_{w}s"] = o
        out[f"ofi_normalizado_{w}s"] = (o - med) / np.maximum(mad, 1e-9)
        out[f"ofi_profundidad_{w}s"] = o / depth
        if deep:
            out[f"ofi_5_niveles_{w}s"] = win(c5, d.ts) / np.maximum(win(d5, d.ts) / n, 1e-9)
        out[f"desbalance_operaciones_{w}s"] = _ratio(up - down, volume)
        out[f"aceleracion_ofi_{w}s"] = o / depth - before
        out[f"persistencia_ofi_{w}s"] = np.mean([np.sign(win(c1, d.ts, j)) for j in range(5)], 0)
        out[f"divergencia_ofi_precio_{w}s"] = o / so - move / typical
        if d.flows:
            f = {k_: win(np.concatenate([[0], v]).astype(float), d.ts) for k_, v in d.flows.items()}
            out[f"retiros_{w}s"] = _ratio(f["can_a"] - f["can_b"], f["can_a"] + f["can_b"])
            out[f"ordenes_nuevas_{w}s"] = _ratio(f["add_b"] - f["add_a"], f["add_a"] + f["add_b"])
            out[f"reposicion_{w}s"] = _ratio(np.minimum(f["add_b"], f["fil_b"]) - np.minimum(f["add_a"], f["fil_a"]), f["fil_b"] + f["fil_a"])
        out[f"absorcion_{w}s"] = -(up - down) / np.maximum(_trailing(volume, "mean", step), 1e-9) * np.maximum(1 - np.abs(move) / typical, 0)
        total = lambda x: look(buy, d.tts, x) + look(sell, d.tts, x)  # noqa: E731
        half = total(t) - total(t - W // 2)
        out[f"agotamiento_{w}s"] = -np.sign(move) * np.maximum(_ratio(volume - 2 * half, volume), 0)
        out[f"precio_reciente_{w}s"] = move
    out["desbalance_mejor"] = _ratio(q[0] - k[0], q[0] + k[0])
    if deep:
        out["desbalance_5"] = _ratio(q.sum(0) - k.sum(0), q.sum(0) + k.sum(0))
    out["microprecio"] = (a - b) * (_ratio(q[0], q[0] + k[0]) - 0.5)
    X = np.full((len(NAMES), len(t)), np.nan, np.float32)
    for i, name in enumerate(NAMES):
        if name in out:
            X[i] = out[name]
    return t, X, {"buy": buy, "sell": sell, "depth": d1}


class Live:
    """The same best-offer OFI one event at a time. Used to time this computer and to prove the batch version never looks ahead."""

    def __init__(self, seconds=10):
        from collections import deque

        self.w, self.q, self.sum, self.last = seconds * 10**9, deque(), 0, None

    def update(self, ts, b, qb, a, qa) -> float:
        if self.last:
            b0, qb0, a0, qa0 = self.last
            e = (qb if b >= b0 else 0) - (qb0 if b <= b0 else 0) - (qa if a <= a0 else 0) + (qa0 if a >= a0 else 0)
            self.q.append((ts, e))
            self.sum += e
        self.last = (b, qb, a, qa)
        while self.q and self.q[0][0] <= ts - self.w:
            self.sum -= self.q.popleft()[1]
        return self.sum
