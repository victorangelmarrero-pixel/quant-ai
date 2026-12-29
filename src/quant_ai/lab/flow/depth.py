"""Displayed liquidity: imbalance, easiest path, and what resting quantity did when price came near.

Depth comes from the exchange's order messages, sampled once per second. Displayed quantity can be cancelled, so it is a
feature to test, not a forecast. Nothing here infers intent, manipulation or who placed an order.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from quant_ai.lab.flow.bars import percentile

WINDOWS = (3, 5, 10, 20)
BEHAVIOUR = {
    "persistente": "siguió visible sin que el precio llegara", "retirada": "se quitó antes de ejecutarse",
    "reubicada (candidata)": "se quitó y apareció una cantidad parecida cerca", "en capas": "varias cantidades grandes en precios vecinos",
    "absorbente": "se ejecutó al menos lo mostrado y el precio no pasó", "reposición": "volvió a llenarse después de ejecutarse",
    "consumida": "se ejecutó casi toda y el precio pasó", "ruptura": "el precio pasó dejando parte retirada",
}  # fmt: skip


def imbalance(depth: np.ndarray, levels=5) -> np.ndarray:
    """(bid - ask) / (bid + ask) over the nearest levels. NaN when either side has fewer levels than asked."""
    q = depth[:, :, 1, :levels].astype(float)
    total, complete = q.sum(2), (q > 0).all(2).all(1)
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(complete, (total[:, 0] - total[:, 1]) / total.sum(1), np.nan)


def path(depth: np.ndarray, levels=10, window=300, balanced=0.15) -> pd.DataFrame:
    """Resistance on each side and the easier direction. Vacuum and barrier use trailing percentiles."""
    p, q = depth[:, :, 0].astype(float), depth[:, :, 1].astype(float)
    x = imbalance(depth, levels)
    bid, ask = q[:, 0, :levels].sum(1), q[:, 1, :levels].sum(1)
    top = q[:, :, :levels].max(2) / np.maximum(q[:, :, :levels].mean(2), 1e-9)
    label = np.full(len(x), "incompleto", object)
    label[np.abs(x) <= balanced] = "equilibrado"
    label[x > balanced] = "más fácil hacia arriba"
    label[x < -balanced] = "más fácil hacia abajo"
    out = pd.DataFrame({
        "bid": p[:, 0, 0], "ask": p[:, 1, 0], "spread": p[:, 1, 0] - p[:, 0, 0], "bid_depth": bid, "ask_depth": ask,
        "imbalance": x, "bid_concentration": top[:, 0], "ask_concentration": top[:, 1], "path": label,
    })  # fmt: skip
    each = slice(None, None, 5)  # five-second samples keep the percentile cheap
    for side, v in (("bid", bid), ("ask", ask)):
        rank = np.repeat(percentile(v[each], window // 5, 12), 5)[: len(v)]
        out[f"{side}_zone"] = np.select(
            [rank <= 0.05, rank >= 0.95, rank <= 0.25], ["vacío", "barrera", "delgada"], "normal"
        )
    return out


def cost_to_move(state: np.ndarray, ticks: int) -> dict:
    """Contracts displayed between the best price and `ticks` beyond it, or None if the stored book ends before."""
    out = {}
    for k, name in ((0, "abajo"), (1, "arriba")):
        p, q = state[k]
        far = np.abs(p[q > 0] - p[0])
        out[name] = int(q[q > 0][far < ticks].sum()) if len(far) and far.max() >= ticks - 1 else None
    return out


def _displayed(depth, side, price, seconds) -> np.ndarray:
    rows = depth[seconds, side]
    return np.where(rows[:, 0] == price, rows[:, 1], 0).sum(1)


def behaviour(
    depth: np.ndarray, events: pd.DataFrame, *, bucket=5, big=0.97, near=2, patience=300, until=None
) -> pd.DataFrame:
    """Follow unusually large displayed quantities until price reaches them, they leave, or `patience` seconds pass.

    A level is large against the previous five minutes of all displayed levels. It is classified only when its story ends,
    and `known` is that second.
    """
    until = len(depth) if until is None else min(until, len(depth))
    q = depth[:, :, 1].reshape(len(depth), -1)
    minute = [np.quantile(q[k : k + 60][q[k : k + 60] > 0], big) if (q[k : k + 60] > 0).any() else np.inf
              for k in range(0, len(q), 60)]  # fmt: skip
    ev = events.assign(side=events["side"].map({"B": 0, "A": 1}))
    story = {k: g for k, g in ev.groupby(["side", "price"], sort=False)}
    out, busy = [], {}
    for start in range(300, until - bucket, bucket):
        m = start // 60
        limit = max(np.median(minute[m - 5 : m]), 5)
        for side in (0, 1):
            price, size = depth[start, side]
            large = [(int(p), int(s)) for p, s in zip(price[near:], size[near:], strict=True) if s > limit]
            for p, s in large:
                if busy.get((side, p), -1) >= start:
                    continue
                stop = min(start + patience, until)
                best = depth[start:stop, side, 0, 0]
                other = depth[start:stop, 1 - side, 0, 0]
                beyond = (best < p) | (other <= p) if side == 0 else (best > p) | (other >= p)
                seen = _displayed(depth, side, p, slice(start, stop))
                far = np.abs(depth[start:stop, side, 0, -1] - best) < np.abs(
                    best - p
                )  # outside the stored levels
                gone = (seen < 0.3 * s) & ~far
                end = int(np.argmax(beyond | gone)) if (beyond | gone).any() else len(best) - 1
                closed = bool((beyond | gone).any())
                if not closed and stop == until and start + patience > until:
                    continue  # the story had not ended yet
                last = start + end
                busy[(side, p)] = last
                g = story.get((side, p))
                sums = {"añadida": 0, "retirada": 0, "ejecutada": 0}
                if g is not None:
                    w = g[(g["bucket"] > start // bucket) & (g["bucket"] <= last // bucket)]
                    sums = {k: int(w[k].sum()) for k in sums}
                contact = np.abs(best[: end + 1] - p).min() <= 1
                passed, executed = bool(beyond[end]), sums["ejecutada"]
                neighbours = sum(abs(x - p) <= 4 for x, _ in large) >= 3
                if passed:
                    kind = "consumida" if executed >= 0.7 * s else "ruptura"
                elif contact and executed >= s:
                    kind = "reposición" if sums["añadida"] >= 0.5 * executed else "absorbente"
                elif closed:
                    kind = "retirada"
                    again = depth[min(last + 3, until - 1), side]
                    was = {int(a): int(b) for a, b in zip(*depth[start, side], strict=True)}
                    if any(
                        0 < abs(int(a) - p) <= 8 and b >= 0.8 * s and was.get(int(a), 0) < 0.5 * s
                        for a, b in zip(*again, strict=True)
                    ):
                        kind, last = "reubicada (candidata)", min(last + 3, until - 1)
                else:
                    kind = "en capas" if neighbours else "persistente"
                later = depth[min(last + 60, len(depth) - 1), :, 0, 0].mean() - depth[last, :, 0, 0].mean()
                out.append({"known": last, "since": start, "side": "bid" if side == 0 else "ask", "price": p, "size": s, "kind": kind,
                            "layered": neighbours, "distance": int(abs(best[0] - p)), "seconds": last - start, "contact": bool(contact),
                            "added": sums["añadida"], "removed": sums["retirada"], "executed": executed,
                            "executed_ratio": executed / s, "removed_ratio": sums["retirada"] / s,
                            "move_after_60s": float(later) if last + 60 < len(depth) else None})  # fmt: skip
    cols = ["known", "since", "side", "price", "size", "kind"]
    return (
        pd.DataFrame(out).sort_values(["known", "side", "price"]).reset_index(drop=True)
        if out
        else pd.DataFrame(columns=cols)
    )


def reconcile(trades: pd.DataFrame, events: pd.DataFrame, reach_note=True) -> dict:
    """Executed resting quantity against traded quantity. Implied and off-window prints explain a small gap."""
    traded, filled = int(trades["size"].sum()), int(events["ejecutada"].sum())
    return {"traded": traded, "filled_resting": filled, "ratio": filled / traded if traded else None}
