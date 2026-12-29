"""Event-by-event tape of the best five levels, with the Order Flow Imbalance contribution of every book change.

One row per exchange packet that touched the best five levels. Observed: prices, quantities, trades with the aggressor's side,
orders added, removed and modified. Derived: a removal counts as cancelled only for the part that was not just filled.
Nothing hidden (icebergs, intentions, orders outside the file) is estimated.
"""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd

from quant_ai.data.calendar import NY
from quant_ai.lab.flow.mbo import UNDEFINED, Book, read_mbo

L = 5
FLOWS = ("add_b", "add_a", "can_b", "can_a", "fil_b", "fil_a", "n_add", "n_can", "n_mod")  # inside the best five levels
LAST = 128  # flag: last message of the packet


def ofi(p_b, q_b, p_a, q_a):
    """e_n of Cont, Kukanov and Stoikov for consecutive states. Level by level when the inputs have a second axis.

    e = 1(b>=b')·q_b - 1(b<=b')·q_b' - 1(a<=a')·q_a + 1(a>=a')·q_a'. The first row has no previous state and is zero.
    """
    p_b, q_b, p_a, q_a = (np.asarray(x) for x in (p_b, q_b, p_a, q_a))
    out = np.zeros(q_b.shape, np.result_type(q_b.dtype, np.int64) if q_b.dtype.kind in "iu" else float)
    out[1:] = (
        (p_b[1:] >= p_b[:-1]) * q_b[1:] - (p_b[1:] <= p_b[:-1]) * q_b[:-1]
        - (p_a[1:] <= p_a[:-1]) * q_a[1:] + (p_a[1:] >= p_a[:-1]) * q_a[:-1]
    )  # fmt: skip
    return out


class Touch:
    """Follows the best five levels of a Book without sorting it: only the side that changed is walked again."""

    def __init__(self, book: Book):
        self.book = book
        self.best = [None, None]
        self.levels = [([0] * L, [0] * L), ([0] * L, [0] * L)]
        self.edge = [None, None]  # fifth price; None while the side has fewer than five levels
        self.dirty = [False, False]

    def saw(self, side, price) -> bool:
        """Tell it a price changed. True when it belongs to the best five levels."""
        edge = self.edge[side]
        inside = edge is None or (price >= edge if side == 0 else price <= edge)
        if inside:
            self.dirty[side] = True
            best = self.best[side]
            if best is None or (price > best if side == 0 else price < best):
                self.best[side] = price
        return inside

    def refresh(self):
        for side in (0, 1):
            if not self.dirty[side]:
                continue
            self.dirty[side] = False
            d = self.book.bid if side == 0 else self.book.ask
            step, p, prices, sizes = (-1 if side == 0 else 1), self.best[side], [], []
            if len(d) >= L:
                for _ in range(200):
                    q = d.get(p)
                    if q:
                        prices.append(p)
                        sizes.append(q)
                        if len(prices) == L:
                            break
                    p += step
            if len(prices) < L:  # thin or gapped side
                prices = sorted(d, reverse=side == 0)[:L]
                sizes = [d[k] for k in prices]
            self.edge[side] = prices[-1] if len(prices) == L else None
            self.best[side] = prices[0] if prices else None
            pad = L - len(prices)
            self.levels[side] = (prices + [0] * pad, sizes + [0] * pad)


COLUMNS = ["ts", *[f"{k}{i}" for k in ("pb", "qb", "pa", "qa") for i in range(L)], *FLOWS]


def build(path, day, tick=0.25, *, instrument: int, progress=None) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    """Regular session (9:30 to 16:00 New York) as (states, trades, report). Flows are cumulative from the open."""
    start, end = (pd.Timestamp(f"{day} {h}", tz=NY).value for h in ("09:30", "16:00"))
    unit, source = int(round(tick * 1e9)), read_mbo(path)
    next(source)
    book, flow = Book(), dict.fromkeys(FLOWS, 0)
    touch, rows, blocks, trades = Touch(book), [], [], []
    names = {("añadida", 0): "add_b", ("añadida", 1): "add_a", ("retirada", 0): "can_b", ("retirada", 1): "can_a",
             ("ejecutada", 0): "fil_b", ("ejecutada", 1): "fil_a"}  # fmt: skip
    changed, crossed, done = False, 0, False
    for a in source:
        a = a[(a["instrument"] == instrument) & ((a["price"] != UNDEFINED) | (a["action"] == b"R"))]
        if not len(a):
            continue
        cols = (a["ts"].tolist(), a["order"].tolist(), (a["price"] // unit).tolist(), a["size"].tolist(), a["flags"].tolist(),
                a["action"].astype("U1").tolist(), a["side"].astype("U1").tolist())  # fmt: skip
        for ts, order, price, size, flags, action, side in zip(*cols, strict=True):
            if ts >= end:
                done = True
                break
            live = ts >= start
            if action == "T":
                if live:
                    trades.append((ts, price, size, 1 if side == "B" else -1 if side == "A" else 0))
            elif action == "R":
                book.apply(action, order, side, price, size)
                touch.__init__(book)
            else:
                for kind, s, p, q in book.apply(action, order, side, price, size):
                    k = 0 if s == "B" else 1
                    if touch.saw(k, p):
                        changed = True
                        if live:
                            flow[names[kind, k]] += q
                if changed and live:
                    if action == "A":
                        flow["n_add"] += 1
                    elif action == "C":
                        flow["n_can"] += 1
                    elif action == "M":
                        flow["n_mod"] += 1
            if changed and flags & LAST:
                touch.refresh()
                changed = False
                if live:
                    (pb, qb), (pa, qa) = touch.levels
                    crossed += pb[0] >= pa[0]
                    rows.append((ts, *pb, *qb, *pa, *qa, *flow.values()))
                    if len(rows) >= 250_000:
                        blocks.append(np.array(rows, np.int64))
                        rows.clear()
                        if progress:
                            progress(ts)
        if done:
            break
    if rows:
        blocks.append(np.array(rows, np.int64))
    x = np.concatenate(blocks)
    states = pd.DataFrame({c: x[:, i] if c == "ts" else x[:, i].astype(np.int32) for i, c in enumerate(COLUMNS)})
    t = pd.DataFrame(trades, columns=["ts", "price", "size", "side"]).astype({"price": "int32", "size": "int32", "side": "int8"})
    report = {"day": str(day), "tick": tick, "start": start, "end": end, "states": len(states), "trades": len(t),
              "volume": int(t["size"].sum()), "crossed_states": int(crossed), "unknown_orders": book.unknown,
              "median_gap_us": float(np.median(np.diff(x[:, 0])) / 1e3), "source": Path(path).name}  # fmt: skip
    return states, t, report


def save(folder: Path, states, trades, report):
    folder.mkdir(parents=True, exist_ok=True)
    states.to_parquet(folder / "states.parquet", index=False, compression="zstd")
    trades.to_parquet(folder / "tape.parquet", index=False, compression="zstd")
    (folder / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1))


def load(folder: Path):
    return (pd.read_parquet(folder / "states.parquet"), pd.read_parquet(folder / "tape.parquet"),
            json.loads((folder / "report.json").read_text()))  # fmt: skip


def check_against_depth(states: pd.DataFrame, depth: np.ndarray, start: int) -> dict:
    """The two independent rebuilds must agree. `depth` holds the book as it stood at each whole second."""
    seconds = np.arange(1, len(depth))
    k = np.searchsorted(states["ts"].to_numpy(), start + seconds * 10**9, side="left") - 1
    ok = k >= 0
    out = defaultdict(float)
    for side, p, q in ((0, "pb", "qb"), (1, "pa", "qa")):
        for i in range(L):
            out[f"{p}{i}"] = float((states[f"{p}{i}"].to_numpy()[k[ok]] == depth[seconds[ok], side, 0, i]).mean())
            out[f"{q}{i}"] = float((states[f"{q}{i}"].to_numpy()[k[ok]] == depth[seconds[ok], side, 1, i]).mean())
    return dict(out) | {"seconds": int(ok.sum()), "worst": min(out.values())}
