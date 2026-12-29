"""Bars, footprint and delta from real trades. Integer ticks. Observed values only: nothing is estimated from candles.

A trade whose exchange record has no side counts in total volume and never in buy or sell volume.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

KINDS = {
    "tiempo": "segundos por barra",
    "transacciones": "transacciones por barra",
    "volumen": "contratos por barra",
    "rango": "ticks de rango por barra",
    "reversión": "ticks de regreso desde el extremo que cierran la barra",
}


@dataclass(frozen=True)
class Bars:
    """Completed bars. `end` is when each bar became known; cells of bar i are rows first[i]:first[i+1]."""

    start: np.ndarray
    end: np.ndarray
    o: np.ndarray
    h: np.ndarray
    l: np.ndarray  # noqa: E741
    c: np.ndarray
    volume: np.ndarray
    buy: np.ndarray
    sell: np.ndarray
    trades: np.ndarray
    max_delta: np.ndarray
    min_delta: np.ndarray
    first: np.ndarray
    price: np.ndarray
    cell_buy: np.ndarray
    cell_sell: np.ndarray
    cell_volume: np.ndarray
    tick: float

    def __len__(self):
        return len(self.o)

    @property
    def delta(self):
        return self.buy - self.sell

    def head(self, n: int) -> Bars:
        """What was known after n bars."""
        cells, k = ("price", "cell_buy", "cell_sell", "cell_volume"), self.first[n]
        new = {
            f: getattr(self, f)[:n] for f in self.__dataclass_fields__ if f not in (*cells, "first", "tick")
        }
        return Bars(
            **new, first=self.first[: n + 1], tick=self.tick, **{c: getattr(self, c)[:k] for c in cells}
        )

    def cells(self, i: int, group: int = 1) -> dict[str, np.ndarray]:
        """Footprint of one bar, lowest price first. `group` joins that many ticks per row, on fixed boundaries."""
        s = slice(self.first[i], self.first[i + 1])
        p, inverse = np.unique(self.price[s] // group * group, return_inverse=True)
        add = lambda x: np.bincount(inverse, x[s], len(p)).astype(np.int64)  # noqa: E731
        return {
            "price": p,
            "buy": add(self.cell_buy),
            "sell": add(self.cell_sell),
            "volume": add(self.cell_volume),
        }


def _split(trades, start, kind, size) -> np.ndarray:
    price = trades["price"].to_numpy()
    if kind == "tiempo":
        return ((trades["ts"].to_numpy() - start) // int(size * 1e9)).astype(np.int64)
    if kind == "transacciones":
        return np.arange(len(price)) // int(size)
    if kind == "volumen":
        v = trades["size"].to_numpy()
        return (np.cumsum(v) - v) // int(size)
    if kind not in KINDS:
        raise ValueError(f"tipo de barra desconocido: {kind}")
    out, k, size = np.empty(len(price), np.int64), 0, int(size)
    high = low = None
    up = True  # which extreme came last
    for i, p in enumerate(price.tolist()):
        if high is None:
            high = low = p
        elif kind == "rango":
            if max(high, p) - min(low, p) > size:
                k, high, low = k + 1, p, p
        elif high - low >= size and (p <= high - size if up else p >= low + size):
            k, high, low = k + 1, p, p
        if p > high:
            high, up = p, True
        elif p < low:
            low, up = p, False
        out[i] = k
    return out


def build(
    trades: pd.DataFrame, start: int, kind="tiempo", size=60, tick=0.25, until: int | None = None
) -> Bars:
    """`until` is the time up to which trades were read. The last bar is kept only if it was already complete."""
    if not len(trades):
        raise ValueError("no hay operaciones")
    group = _split(trades, start, kind, size)
    ts, price = trades["ts"].to_numpy(np.int64), trades["price"].to_numpy(np.int64)
    qty, side = trades["size"].to_numpy(np.int64), trades["side"].to_numpy(np.int64)
    a = np.flatnonzero(np.r_[True, group[1:] != group[:-1]])
    b = np.r_[a[1:], len(ts)] - 1
    buy, sell = np.where(side > 0, qty, 0), np.where(side < 0, qty, 0)
    running = np.cumsum(side * qty)
    base = np.r_[0, running[b[:-1]]]
    if kind == "tiempo":
        ends = start + (group[a] + 1) * int(size * 1e9)
        complete = (until or ts[-1]) >= ends[-1]
    else:  # these bars close when the next trade opens another one, except fixed counts that fill exactly
        ends = np.r_[ts[a[1:]], ts[-1]]
        full = {"transacciones": b[-1] - a[-1] + 1, "volumen": qty[a[-1] :].sum()}.get(kind)
        complete = full is not None and full >= size
    n = len(a) if complete else len(a) - 1
    key = np.repeat(np.arange(len(a)), b - a + 1)
    low = price.min()
    code, inverse = np.unique(key * 1_000_000 + price - low, return_inverse=True)
    cell = lambda x: np.bincount(inverse, x, len(code)).astype(np.int64)  # noqa: E731
    first = np.searchsorted(code, np.arange(len(a) + 1) * 1_000_000)
    red = lambda f, x: f.reduceat(x, a)  # noqa: E731
    all_bars = Bars(
        ts[a], ends, price[a], red(np.maximum, price), red(np.minimum, price), price[b], red(np.add, qty), red(np.add, buy),
        red(np.add, sell), b - a + 1, np.maximum(red(np.maximum, running) - base, 0), np.minimum(red(np.minimum, running) - base, 0),
        first, code % 1_000_000 + low, cell(buy), cell(sell), cell(qty), tick,
    )  # fmt: skip
    return all_bars.head(n)


def imbalances(cells: dict, ratio=3.0, min_volume=10, stacked=3, group=1) -> dict:
    """Which side dominated each row.

    Horizontal compares both sides of one price. Diagonal compares buyers at a price with sellers one row below, and
    sellers with buyers one row above, because those are the two sides of the same quote. Against zero volume the ratio
    does not exist: the row counts only when its own volume reaches `min_volume`, and it is labelled.
    """
    p, buy, sell = cells["price"], cells["buy"], cells["sell"]
    below = {int(x): int(v) for x, v in zip(p, sell, strict=True)}
    above = {int(x): int(v) for x, v in zip(p, buy, strict=True)}
    out = {"horizontal": [], "diagonal": [], "stacked": []}

    def judge(kind, side, price, own, other):
        if own >= min_volume and own > other * ratio - 1e-9 and own > other:
            out[kind].append({"price": price, "side": side, "own": own, "other": other,
                              "ratio": own / other if other else None})  # fmt: skip

    for x, b, s in zip(p.tolist(), buy.tolist(), sell.tolist(), strict=True):
        judge("horizontal", "compra", x, b, s)
        judge("horizontal", "venta", x, s, b)
        judge("diagonal", "compra", x, b, below.get(x - group, 0))
        judge("diagonal", "venta", x, s, above.get(x + group, 0))
    for side in ("compra", "venta"):
        at = [d["price"] for d in out["diagonal"] if d["side"] == side]
        run = at[:1]
        for x in [*at[1:], None]:
            if x is not None and x - run[-1] == group:
                run.append(x)
                continue
            if len(run) >= stacked:
                out["stacked"].append({"side": side, "low": run[0], "high": run[-1], "levels": len(run)})
            run = [x]
    return out


def percentile(x, window=60, minimum=20) -> np.ndarray:
    """Share of the previous `window` values that are below today's (ties count half). NaN until `minimum` exist."""
    x = np.asarray(x, float)
    out = np.full(len(x), np.nan)
    for i in range(minimum, len(x)):
        past = x[max(0, i - window) : i]
        out[i] = ((past < x[i]).sum() + 0.5 * (past == x[i]).sum()) / len(past)
    return out


def rolling_sum(x, n):
    total = np.cumsum(np.r_[0, np.asarray(x, float)])
    i = np.arange(1, len(total))
    return total[i] - total[np.maximum(i - n, 0)]


def delta_table(b: Bars, rolling=5, edge=0.25, reset: np.ndarray | None = None) -> pd.DataFrame:
    """Every delta measure per bar. `reset` marks the first bar of each session where CVD restarts."""
    d = b.delta.astype(float)
    cvd = np.cumsum(d)
    if reset is not None:
        starts = np.maximum.accumulate(np.where(reset, np.arange(len(d)), 0))
        cvd = cvd - np.where(starts > 0, cvd[starts - 1], 0)
    known = b.buy + b.sell
    roll = rolling_sum(d, rolling)
    velocity = np.r_[np.nan, np.diff(roll)] if len(d) else roll
    owner = np.repeat(np.arange(len(b)), np.diff(b.first))
    span = np.maximum(b.h - b.l, 1)[owner]
    net, place = b.cell_buy - b.cell_sell, (b.price - b.l[owner]) / span
    at = lambda m: np.bincount(owner[m], net[m], len(b))  # noqa: E731
    with np.errstate(divide="ignore", invalid="ignore"):
        share = np.where(known > 0, d / known, np.nan)
    return pd.DataFrame({
        "delta": d, "cvd": cvd, "delta_pct": share, "rolling": roll, "velocity": velocity,
        "acceleration": np.r_[np.nan, np.diff(velocity)] if len(d) else velocity, "max_delta": b.max_delta,
        "min_delta": b.min_delta, "delta_high": at(place >= 1 - edge), "delta_low": at(place <= edge),
    })  # fmt: skip


def large_trades(
    trades: pd.DataFrame, start: int, share=0.99, window=5_000, minimum=500, join_ms=0
) -> pd.DataFrame:
    """Aggressive executions whose size passes a trailing percentile of earlier ones.

    Fills with the same timestamp and side are one aggressive order; `join_ms` also joins nearby ones. The threshold is
    refreshed every 100 executions and only uses earlier ones. Size says nothing about who traded.
    """
    ts, side = trades["ts"].to_numpy(np.int64), trades["side"].to_numpy(np.int64)
    price, qty = trades["price"].to_numpy(np.int64), trades["size"].to_numpy(np.int64)
    new = np.r_[True, (np.diff(ts) > join_ms * 1_000_000) | (side[1:] != side[:-1])] & True
    a = np.flatnonzero(new)
    b = np.r_[a[1:], len(ts)] - 1
    size = np.add.reduceat(qty, a)
    average = np.add.reduceat(qty * price, a) / size
    limit = np.full(len(a), np.inf)
    for i in range(minimum, len(a), 100):
        limit[i : i + 100] = np.quantile(size[max(0, i - window) : i], share)
    keep = (size > limit) & (side[a] != 0)
    return pd.DataFrame({
        "ts": ts[b], "second": (ts[b] - start) // 10**9, "side": side[a], "size": size, "price": average, "first": price[a],
        "last": price[b], "levels": np.abs(price[b] - price[a]) + 1, "limit": limit,
    })[keep].reset_index(drop=True)  # fmt: skip
