"""What is left after spread, fees and delay. One position at a time, one contract, prices that were really there on arrival."""

from __future__ import annotations

from math import sqrt

import numpy as np

from quant_ai.lab.flow.edge.features import Day
from quant_ai.lab.flow.edge.measure import BLOCK

NS = 10**9
# Round-trip commission in dollars and dollars per tick. Spread and slippage come from the book, not from a guess.
# QQQ is per share: SEC $20.60 per million sold plus TAF $0.000195 a share, near $690.
CONTRACTS = {"NQ": {"fee": 4.50, "tick_value": 5.0}, "MNQ": {"fee": 1.22, "tick_value": 0.5}, "QQQ": {"fee": 0.0144, "tick_value": 0.01}}
TRADE = np.dtype([("signal", "i8"), ("entry", "i8"), ("exit", "i8"), ("side", "i8"), ("buy_sell", "f8"), ("gross", "f8")])


def signals(x: np.ndarray, low: float, high: float):
    """Decision indices and sides. A cut that nothing exceeds gives no trades."""
    side = np.where(x >= high, 1, np.where(x <= low, -1, 0)) if high > low else np.zeros(len(x), int)
    k = np.flatnonzero(side)
    return k, side[k]


def taker(d: Day, t, side, delay: int, hold: int) -> np.ndarray:
    """Buy at the ask and sell at the bid found `delay` ns after the decision; leave `hold` ns later the same way.

    `buy_sell` is the result in ticks before fees. `gross` is the mid-to-mid move, so the difference is the spread paid.
    """
    enter = d.tradable(t + delay)
    leave = d.tradable(enter + hold)
    ok = leave <= d.end
    t, side, enter, leave = t[ok], side[ok], enter[ok], leave[ok]
    if not len(t):
        return np.empty(0, TRADE)
    following = np.searchsorted(t, leave, side="left").tolist()  # first decision taken with the position already closed
    keep, k = [], 0
    while k < len(following):
        keep.append(k)
        k = max(following[k], k + 1)
    t, side, enter, leave = t[keep], side[keep], enter[keep], leave[keep]
    a, b = d.at(enter), d.at(leave)
    out = np.empty(len(t), TRADE)
    out["signal"], out["entry"], out["exit"], out["side"] = t, enter, leave, side
    out["buy_sell"] = np.where(side > 0, d.bid[b] - d.ask[a], d.bid[a] - d.ask[b])
    out["gross"] = side * (d.mid[b] - d.mid[a])
    return out


def maker(d: Day, t, side, delay: int, hold: int, patience=10 * NS) -> tuple[np.ndarray, int]:
    """Join the best price behind everything displayed, leave with a market order `hold` after the fill.

    Filled only when trades at that price exceed the quantity that was ahead, or when a trade or the other side goes through it.
    Cancellations ahead of us are not credited: our true place in the queue is unknown. Returns (trades, orders sent).
    """
    sell_side = {1: d.tside < 0, -1: d.tside > 0}
    tape = {s: (d.tts[m], d.tprice[m], np.cumsum(d.tsize[m])) for s, m in sell_side.items()}
    rows, sent, k, n = [], 0, 0, len(t)
    arrive = d.tradable(t + delay)
    now = d.at(arrive)
    limit = np.where(side > 0, d.bid[now], d.ask[now])
    ahead = np.where(side > 0, d.qb[0][now], d.qa[0][now])
    while k < n:
        begin, s, p = int(arrive[k]), int(side[k]), limit[k]
        stop = begin + patience
        if d.tradable(stop + hold) > d.end:
            break
        sent += 1
        tt, tp, volume = tape[s]
        i, j = np.searchsorted(tt, [begin, stop], side="right")
        fill = None
        if j > i:
            at, price = tt[i:j], tp[i:j]
            through = price < p if s > 0 else price > p
            here = price == p
            size = np.diff(volume[i - 1 : j]) if i else np.diff(volume[:j], prepend=0)
            hit = through | (here & (np.cumsum(np.where(here, size, 0)) > ahead[k]))
            if hit.any():
                fill = int(at[hit.argmax()])
        a, b = np.searchsorted(d.ts, [begin, stop], side="right")
        cross = d.ask[a:b] <= p if s > 0 else d.bid[a:b] >= p
        if cross.any():
            c = int(d.ts[a + cross.argmax()])
            fill = c if fill is None else min(fill, c)
        if fill is None:
            free = stop
        else:
            free = int(d.tradable(fill + hold))
            z, e = d.at(free), d.at(fill)
            got = (d.bid[z] - p) if s > 0 else (p - d.ask[z])
            rows.append((int(t[k]), fill, free, s, got, s * (d.mid[z] - d.mid[e])))
        k = max(int(np.searchsorted(t, free, side="left")), k + 1)
    return np.array(rows, TRADE), sent


def overlapping(trades: np.ndarray) -> int:
    return int((trades["signal"][1:] < trades["exit"][:-1]).sum()) if len(trades) > 1 else 0


def net_ticks(trades: np.ndarray, contract: str) -> np.ndarray:
    c = CONTRACTS[contract]
    return trades["buy_sell"] - c["fee"] / c["tick_value"]


def block_sums(d: Day, when, values, first: int) -> tuple[np.ndarray, np.ndarray]:
    n = int((d.end - first) // (BLOCK * NS))
    k = np.minimum((when - first) // (BLOCK * NS), n - 1).astype(int)
    return np.bincount(k, values, n), np.bincount(k, minlength=n)


def summary(d: Day, trades: np.ndarray, contract: str, first: int) -> dict:
    """Average per trade with its error from five-minute blocks, profit factor and drawdown, in ticks and dollars."""
    if not len(trades):
        return {"trades": 0, "net": None, "gross": None, "t": 0.0}
    net, value = net_ticks(trades, contract), CONTRACTS[contract]["tick_value"]
    s, n = block_sums(d, trades["signal"], net, first)
    mean = net.mean()
    error = sqrt(((s - n * mean) ** 2).sum()) / len(net)
    curve = np.cumsum(net)
    gross = float(trades["gross"].mean())
    cost = gross - mean
    return {"trades": len(net), "net": float(mean), "gross": gross, "cost": float(cost), "t": float(mean / error) if error > 0 else 0.0,
            "win_rate": float((net > 0).mean()), "profit_factor": float(net[net > 0].sum() / max(-net[net < 0].sum(), 1e-9)),
            "drawdown_usd": float((np.maximum(np.maximum.accumulate(curve), 0) - curve).max() * value),
            "net_usd": float(mean * value), "total_usd": float(net.sum() * value), "overlaps": overlapping(trades)}  # fmt: skip


def size_cost(d: Day, t: np.ndarray, quantity: int) -> dict:
    """Extra ticks paid by walking the displayed levels, and how much of the order the five levels could not fill."""
    now, out = d.at(t), []
    for p, q in ((d.pa, d.qa), (d.pb, d.qb)):
        price, size = p[:, now], q[:, now]
        take = np.clip(quantity - (np.cumsum(size, 0) - size), 0, size)
        done = take.sum(0)
        out.append(((np.abs(price - price[0]) * take).sum(0) / np.maximum(done, 1), done / quantity))
    return {"quantity": quantity, "extra_ticks": float(np.mean([a.mean() for a, _ in out])), "filled": float(np.mean([b.mean() for _, b in out]))}
