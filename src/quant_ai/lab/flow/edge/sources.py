"""Turns each real source into the same `Day`. What a source does not carry stays empty; nothing is filled in."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from quant_ai.lab.flow.edge import tape
from quant_ai.lab.flow.edge.features import Day, L, from_tape

NS = 10**9
ODD = "[ZUT47VWBCNRPHMQ9O56]"  # sale conditions that are not regular prints, the same list as the HFT study


def nq(root: Path, day: str) -> Day:
    return from_tape(f"NQ {day}", *tape.load(root / "edge" / f"NQ-{day}"))


def _levels(*best):
    """Best offer in the first level, the other four empty."""
    out = []
    for x in best:
        full = np.zeros((L, len(x)), np.asarray(x).dtype)
        full[0] = x
        out.append(full)
    return out


def _table(path) -> pd.DataFrame:
    import pyarrow.parquet as pq

    return pq.read_table(path).to_pandas(ignore_metadata=True, integer_object_nulls=True)


def qqq(folder: Path, day: str, part: str) -> Day:
    q, t = _table(folder / f"{day}-{part}-quotes.parquet"), _table(folder / f"{day}-{part}-trades.parquet")
    q = q[(q["bp"] > 0) & (q["ap"] > q["bp"]) & (q["bs"] > 0) & (q["as"] > 0)].sort_values("t", kind="stable")
    t = t[(t["x"] != "D") & ~t["c"].str.contains(ODD, na=False)].sort_values("t", kind="stable")
    ts, bid, ask = q["t"].to_numpy(np.int64), (q["bp"] * 100).round().to_numpy(np.int64), (q["ap"] * 100).round().to_numpy(np.int64)
    begin = pd.Timestamp(f"{day} {'10:30' if part == 'am' else '14:00'}", tz="America/New_York").value
    now = np.searchsorted(ts, t["t"].to_numpy(np.int64), side="left") - 1  # the quote standing before the trade
    price = (t["p"] * 100).to_numpy()
    side = np.where(now < 0, 0, np.where(price >= ask[np.maximum(now, 0)] - 1e-6, 1, np.where(price <= bid[np.maximum(now, 0)] + 1e-6, -1, 0)))
    pb, qb, pa, qa = _levels(bid, q["bs"].to_numpy(np.int64), ask, q["as"].to_numpy(np.int64))
    return Day(f"QQQ {day} {part}", ts, bid, ask, qb, qa, pb, pa, {}, t["t"].to_numpy(np.int64), np.rint(price).astype(np.int64),
               t["s"].to_numpy(np.int64), side.astype(np.int8), begin, begin + 1800 * NS, 0.01)  # fmt: skip


COIN_TICK = {"BTC": 0.01, "ETH": 0.01, "SOL": 0.01}


def coinbase(paths: list[Path], coin: str, *, gap=5.0) -> list[Day]:
    """Coinbase book from a recording, five levels, exchange time. A lost connection ends one stretch and starts another."""
    from quant_ai.lab.flow.edge.collect import replay

    product, tick, days = f"{coin}-USD", COIN_TICK[coin], []
    bid, ask, rows, trades = {}, {}, [], []
    ready = False

    def close():
        nonlocal rows, trades
        if len(rows) > 100:
            x = np.array(rows, float)
            ts = x[:, 0].astype(np.int64)
            begin, end = int(ts[0] // NS + 1) * NS, int(ts[-1] // NS) * NS
            end -= (end - begin) % (300 * NS)
            y = np.array(trades, float).reshape(-1, 4)
            get = lambda k: x[:, 1 + k * L : 1 + (k + 1) * L].T  # noqa: E731
            if end - begin >= 600 * NS:
                pb, qb, pa, qa = (get(k) for k in range(4))
                days.append(Day(f"{coin} {pd.Timestamp(begin):%Y-%m-%d %H:%M} UTC", ts, pb[0], pa[0], qb, qa, pb, pa, {}, y[:, 0].astype(np.int64),
                                y[:, 1], y[:, 2], y[:, 3].astype(np.int8), begin, end, tick))  # fmt: skip
        rows, trades = [], []

    for path in paths:
        ready = False
        for _, venue, m in replay(path):
            if venue != "coinbase":
                continue
            kind = m.get("type")
            if "local" in m:
                close()
                ready = False
            elif m.get("product_id") != product:
                continue
            elif kind == "snapshot":
                bid = {round(float(p) / tick): float(q) for p, q in m["bids"]}
                ask = {round(float(p) / tick): float(q) for p, q in m["asks"]}
                ready = True
            elif kind == "match":
                # `side` is the resting order's: a resting buy was hit by a seller.
                trades.append((pd.Timestamp(m["time"]).value, round(float(m["price"]) / tick), float(m["size"]), -1 if m["side"] == "buy" else 1))
            elif kind == "l2update" and ready:
                touched = False
                for s, p, q in m["changes"]:
                    book, p, q = (bid if s == "buy" else ask), round(float(p) / tick), float(q)
                    if q > 0:
                        book[p] = q
                    else:
                        book.pop(p, None)
                    last = rows[-1] if rows else None
                    touched = touched or last is None or (p >= last[L] if s == "buy" else p <= last[3 * L])
                if touched and len(bid) >= L and len(ask) >= L:
                    b = sorted(bid, reverse=True)[:L] if not rows else _near(bid, rows[-1][L], 1)
                    a = sorted(ask)[:L] if not rows else _near(ask, rows[-1][3 * L], -1)
                    if b[0] < a[0]:
                        rows.append((pd.Timestamp(m["time"]).value, *b, *(bid[k] for k in b), *a, *(ask[k] for k in a)))
        close()
    return days


def _near(book: dict, edge: float, sign: int) -> list:
    """Best five prices, looking first only at those at least as good as the last fifth level."""
    close = [p for p in book if (p - edge) * sign >= -2000]
    return sorted(close if len(close) >= L else book, reverse=sign > 0)[:L]


def split(d: Day) -> tuple[Day, Day]:
    """Two halves on a whole number of five-minute blocks; the second warms up on its own data."""
    from dataclasses import replace

    middle = d.start + (d.end - d.start) // (600 * NS) * 300 * NS
    return tuple(replace(d, name=f"{d.name} ({k})", start=a, end=b) for k, a, b in (("primera mitad", d.start, middle), ("segunda mitad", middle, d.end)))


def halves(days: list[Day]) -> tuple[list[Day], list[Day]]:
    """All stretches of a recording cut once in time, so both sides hold about the same number of five-minute blocks."""
    from dataclasses import replace

    block = 300 * NS
    left = sum((d.end - d.start) // block for d in days) // 2
    first, second = [], []
    for d in sorted(days, key=lambda d: d.start):
        n = (d.end - d.start) // block
        k = min(n, max(left, 0))
        cut = d.start + k * block
        if k:
            first.append(replace(d, name=f"{d.name} (primera mitad)", end=cut))
        if k < n:
            second.append(replace(d, name=f"{d.name} (segunda mitad)", start=cut))
        left -= n
    return first, second
