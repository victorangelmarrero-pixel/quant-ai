"""Rebuild the order book from Databento market-by-order files and keep what research needs.

A record is one order event. T is the aggressor's trade and never changes the book; F says which resting order was hit;
the C or M that follows removes that quantity. So a cancel is "pulled" only for the part that was not just filled.
"""

from __future__ import annotations

import json
import re
import struct
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from quant_ai.data.calendar import NY

RECORD = np.dtype([
    ("length", "u1"), ("rtype", "u1"), ("publisher", "<u2"), ("instrument", "<u4"), ("ts", "<u8"), ("order", "<u8"),
    ("price", "<i8"), ("size", "<u4"), ("flags", "u1"), ("channel", "u1"), ("action", "S1"), ("side", "S1"),
    ("received", "<u8"), ("delta", "<i4"), ("sequence", "<u4"),
])  # fmt: skip
UNDEFINED = np.iinfo(np.int64).max
LEVELS, BUCKET, REACH = 20, 5, 40  # depth kept per side, seconds per event bucket, ticks around the price


def read_mbo(path, batch=1_000_000):
    """Yield record arrays from a .dbn or .dbn.zst file. The first item is the list of symbols in the header."""
    import pyarrow as pa

    path = Path(path)
    with pa.input_stream(str(path), compression="zstd" if path.suffix == ".zst" else None) as f:
        head = f.read(8)
        if head[:3] != b"DBN":
            raise ValueError(f"{path.name} no es un archivo DBN")
        meta = f.read(struct.unpack("<I", head[4:])[0])
        yield sorted({m.decode() for m in re.findall(rb"[A-Z]{2,3}[FGHJKMNQUVXZ]\d{1,2}(?=\x00)", meta)})
        left = b""
        while raw := f.read(batch * RECORD.itemsize):
            raw = left + raw
            n = len(raw) // RECORD.itemsize * RECORD.itemsize
            left = raw[n:]
            a = np.frombuffer(raw[:n], RECORD)
            if len(a) and not (np.all(a["rtype"] == 160) and np.all(a["length"] * 4 == RECORD.itemsize)):
                raise ValueError(f"{path.name} tiene registros que no son MBO")
            yield a
        if left:
            raise ValueError(f"{path.name} termina a mitad de un registro")


@dataclass
class Book:
    """Resting orders by id and quantity by price, in integer ticks."""

    orders: dict = field(default_factory=dict)
    bid: dict = field(default_factory=dict)
    ask: dict = field(default_factory=dict)
    hit: dict = field(default_factory=dict)  # quantity just filled per order, waiting for its C or M
    unknown: int = 0

    def side(self, s):
        return self.bid if s == "B" else self.ask

    def _change(self, s, price, by):
        book = self.bid if s == "B" else self.ask
        left = book.get(price, 0) + by
        if left > 0:
            book[price] = left
        else:
            book.pop(price, None)

    def apply(self, action, order, s, price, size):
        """Update the book. Returns a list of (kind, side, price, quantity): añadida, retirada or ejecutada."""
        if action == "A":
            self.orders[order] = (s, price, size)
            self._change(s, price, size)
            return [("añadida", s, price, size)]
        if action == "C":
            old = self.orders.get(order)
            if old is None:
                self.unknown += 1
                return []
            s, price, have = old
            size = min(size, have)
            self._change(s, price, -size)
            if have > size:
                self.orders[order] = (s, price, have - size)
            else:
                del self.orders[order]
            return self._removed(order, s, price, size)
        if action == "M":
            old = self.orders.get(order)
            if old is None:
                self.unknown += 1
                return self.apply("A", order, s, price, size)
            s0, p0, have = old
            self.orders[order] = (s, price, size)
            if p0 == price and s0 == s:
                self._change(s, price, size - have)
                return (
                    [("añadida", s, price, size - have)]
                    if size > have
                    else self._removed(order, s, price, have - size)
                )
            self._change(s0, p0, -have)
            self._change(s, price, size)
            return self._removed(order, s0, p0, have) + [("añadida", s, price, size)]
        if action == "F":
            self.hit[order] = self.hit.get(order, 0) + size
        elif action == "R":
            self.orders.clear()
            self.bid.clear()
            self.ask.clear()
            self.hit.clear()
        return []

    def _removed(self, order, s, price, size):
        done = min(self.hit.pop(order, 0), size)
        out = [("ejecutada", s, price, done)] if done else []
        return out + [("retirada", s, price, size - done)] if size > done else out

    def best(self):
        return (max(self.bid) if self.bid else None), (min(self.ask) if self.ask else None)

    def top(self, n=LEVELS):
        """Nearest prices and quantities on each side, padded with zeros."""
        out = np.zeros((2, 2, n), np.int32)
        for k, (book, backwards) in enumerate(((self.bid, True), (self.ask, False))):
            prices = sorted(book, reverse=backwards)[:n]
            out[k, 0, : len(prices)] = prices
            out[k, 1, : len(prices)] = [book[p] for p in prices]
        return out


def walk_book(asks: list[tuple[float, int]], quantity: int) -> dict:
    """Execute an aggressive order against displayed levels. What the book cannot fill stays unfilled."""
    left, fills, remaining = quantity, [], []
    for price, size in asks:
        take = min(left, size)
        if take:
            fills.append((price, take))
        left -= take
        if size > take:
            remaining.append((price, size - take))
    done = quantity - left
    average = sum(p * q for p, q in fills) / done if done else None
    return {"filled": done, "unfilled": left, "fills": fills, "average": average, "levels": len(fills),
            "slippage": None if average is None else abs(average - asks[0][0]), "remaining": remaining}  # fmt: skip


def process_day(path, day, tick=0.25, *, instrument: int | None = None, progress=None) -> dict:
    """One regular session: trades, one-second depth, and order events per five seconds and price."""
    start = pd.Timestamp(f"{day} 09:30", tz=NY).value
    end = pd.Timestamp(f"{day} 16:00", tz=NY).value
    source = read_mbo(path)
    symbols = next(source)
    unit = int(round(tick * 1e9))
    if instrument is None:  # the contract with the most messages in the file's first hours is the front one
        counts: dict = defaultdict(int)
        probe = read_mbo(path)
        next(probe)
        for a in probe:
            for k, n in zip(*np.unique(a["instrument"], return_counts=True), strict=True):
                counts[int(k)] += int(n)
            if sum(counts.values()) > 4_000_000:
                break
        instrument = max(counts, key=counts.get)
    book, seconds = Book(), int((end - start) // 10**9)
    depth = np.zeros((seconds, 2, 2, LEVELS), np.int32)
    trades, events = [], defaultdict(int)
    nxt, k, mid, checked, matched, seen, crossed = start, 0, None, 0, 0, 0, 0
    last_event = None
    for a in source:
        a = a[
            (a["instrument"] == instrument) & (a["price"] != UNDEFINED)
            | ((a["instrument"] == instrument) & (a["action"] == b"R"))
        ]
        if not len(a):
            continue
        if a["ts"][0] >= end:
            break
        seen += len(a)
        columns = (a["ts"].tolist(), a["order"].tolist(), (a["price"] // unit).tolist(), a["size"].tolist(),
                   a["action"].astype("U1").tolist(), a["side"].astype("U1").tolist())  # fmt: skip
        for ts, order, price, size, action, side in zip(*columns, strict=True):
            if ts >= nxt:
                if ts >= end:
                    break
                state = book.top()
                n = min((ts - start) // 10**9 + 1, seconds)
                depth[k:n] = state
                mid = (state[0, 0, 0] + state[1, 0, 0]) // 2
                crossed += bool(state[0, 0, 0] >= state[1, 0, 0])
                k, nxt = n, start + n * 10**9
            if action == "T":
                if ts >= start:
                    trades.append((ts, price, size, side))
                    if ts != last_event and side != "N" and len(trades) % 20 == 0:
                        bid, ask = book.best()
                        checked += 1
                        matched += price == (bid if side == "A" else ask)
                    last_event = ts
                continue
            for kind, s, p, q in book.apply(action, order, side, price, size):
                if ts >= start and mid is not None and abs(p - mid) <= REACH:
                    events[((ts - start) // (BUCKET * 10**9), s, p, kind)] += q
        else:
            if progress:
                progress(int(a["ts"][-1]))
            continue
        break
    depth[k:] = book.top()  # messages ended early: the last known book stays
    t = pd.DataFrame(trades, columns=["ts", "price", "size", "side"]).astype(
        {"price": "int32", "size": "int32"}
    )
    # CME reports the aggressor: B bought at the ask, A sold at the bid, N has no side and is never guessed.
    t["side"] = t["side"].map({"B": 1, "A": -1, "N": 0}).astype("int8")
    e = pd.DataFrame(
        [(*key, q) for key, q in events.items()], columns=["bucket", "side", "price", "kind", "quantity"]
    )
    e = e.pivot_table(
        index=["bucket", "side", "price"], columns="kind", values="quantity", fill_value=0
    ).reset_index()
    for c in ("añadida", "retirada", "ejecutada"):
        e[c] = e[c].astype("int32") if c in e else 0
    report = {
        "day": str(day), "instrument": int(instrument), "symbols": symbols, "tick": tick, "messages": seen,
        "trades": len(t), "volume": int(t["size"].sum()), "without_side": int(t.loc[t["side"] == 0, "size"].sum()),
        "executed_resting": int(e["ejecutada"].sum()), "best_price_checks": checked, "best_price_matches": int(matched),
        "unknown_orders": book.unknown, "crossed_seconds": crossed, "source": Path(path).name,
    }  # fmt: skip
    return {"trades": t, "depth": depth, "events": e, "report": report, "start": start}


def save_day(root: Path, name: str, got: dict) -> Path:
    folder = root / "flow" / name
    folder.mkdir(parents=True, exist_ok=True)
    got["trades"].to_parquet(folder / "trades.parquet", index=False)
    got["events"].to_parquet(folder / "events.parquet", index=False)
    np.savez_compressed(folder / "depth.npz", depth=got["depth"])
    (folder / "meta.json").write_text(
        json.dumps({**got["report"], "start": got["start"]}, ensure_ascii=False, indent=1)
    )
    return folder


def list_days(root: Path) -> list[dict]:
    return [
        {"name": p.parent.name, **json.loads(p.read_text())}
        for p in sorted((root / "flow").glob("*/meta.json"))
    ]


def load_day(root: Path, name: str) -> dict:
    if not re.fullmatch(r"[A-Za-z0-9-]+", name):
        raise KeyError(name)
    folder = root / "flow" / name
    if not (folder / "meta.json").exists():
        raise KeyError(name)
    with np.load(folder / "depth.npz") as z:
        depth = z["depth"]
    meta = json.loads((folder / "meta.json").read_text())
    return {"trades": pd.read_parquet(folder / "trades.parquet"), "events": pd.read_parquet(folder / "events.parquet"),
            "depth": depth, "report": meta, "start": meta["start"]}  # fmt: skip
