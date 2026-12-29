"""Chronological splits, walk-forward and purged cross-validation from month-level sums.

Month sums let every window re-run the whole search for 100,000 configurations without simulating again.
"""

from __future__ import annotations

import numpy as np

FIELDS = ("total", "square", "trades", "peak", "trough", "drop")


def boundaries(n: int, fractions=(0.6, 0.2, 0.2)) -> tuple[int, int]:
    if len(fractions) != 3 or min(fractions) <= 0 or abs(sum(fractions) - 1) > 1e-9:
        raise ValueError("las tres partes deben ser positivas y sumar 1")
    a, b = int(round(n * fractions[0])), int(round(n * (fractions[0] + fractions[1])))
    if a < 60 or b - a < 20 or n - b < 20:
        raise ValueError("muy pocas sesiones para dividir")
    return a, b


class Months:
    """Per configuration and calendar month: sum, sum of squares, trades and the pieces of a drawdown."""

    def __init__(self, dates):
        months = np.asarray(dates, "datetime64[M]")
        self.names, self.first = np.unique(months, return_index=True)
        self.edges = np.r_[self.first, len(months)]
        self.days = np.diff(self.edges)
        self.parts: dict[str, list] = {k: [] for k in FIELDS}

    def reduce(self, net, entered) -> dict[str, np.ndarray]:
        x = np.asarray(net, np.float64)
        out = {k: np.empty((len(x), len(self.days)), np.float32) for k in FIELDS}
        for m, (a, b) in enumerate(zip(self.edges, self.edges[1:], strict=False)):
            y = x[:, a:b]
            curve = np.cumsum(y, 1)
            top = np.maximum(np.maximum.accumulate(curve, 1), 0)
            out["total"][:, m], out["square"][:, m] = curve[:, -1], (y * y).sum(1)
            out["trades"][:, m] = np.asarray(entered)[:, a:b].sum(1)
            out["peak"][:, m], out["trough"][:, m] = top[:, -1], np.minimum(curve.min(1), 0)
            out["drop"][:, m] = (top - curve).max(1)
        return out

    def add(self, part: dict):
        for k in FIELDS:
            self.parts[k].append(part[k])

    def close(self) -> Months:
        self.data = {k: np.concatenate(v) for k, v in self.parts.items()}
        self.parts = {k: [] for k in FIELDS}
        return self

    def window(self, months) -> dict[str, np.ndarray]:
        """Net, daily Sharpe (yearly scale), trades and max drawdown over the listed months, in time order."""
        d, months = self.data, np.asarray(months, int)
        days = self.days[months].sum()
        total, square = d["total"][:, months].sum(1, dtype=float), d["square"][:, months].sum(1, dtype=float)
        var = (square - total * total / days) / max(days - 1, 1)
        good = var > 1e-9
        sharpe = np.zeros_like(total)
        sharpe[good] = total[good] / days / np.sqrt(var[good]) * np.sqrt(252)
        level, top, drop = np.zeros_like(total), np.zeros_like(total), np.zeros_like(total)
        for m in months:
            drop = np.maximum(drop, np.maximum(d["drop"][:, m], top - (level + d["trough"][:, m])))
            top = np.maximum(top, level + d["peak"][:, m])
            level = level + d["total"][:, m]
        return {"net": total, "sharpe": sharpe, "trades": d["trades"][:, months].sum(1), "max_drawdown": drop}


def choose(m: dict, metric: str, min_trades: float, max_drawdown: float) -> int | None:
    """Best configuration under the limits, ties to the lowest number. None when nobody qualifies: stay in cash."""
    ok = (m["trades"] >= min_trades) & (m["max_drawdown"] <= max_drawdown)
    if not ok.any():
        return None
    return int(np.where(ok, m[metric], -np.inf).argmax())


def walk_forward(m: Months, *, train=12, test=3, step=1, mode="móvil", metric="sharpe", min_trades=100,
                 max_drawdown=np.inf) -> dict:  # fmt: skip
    """Choose on the training months, then hold the choice for the next months.

    Each window reports its whole test, but only its first `step` months enter the joined out-of-sample result, so no
    day counts twice. `min_trades` is for the full history and is scaled to the training length.
    """
    if mode not in ("móvil", "creciente") or min(train, test, step) < 1 or test < step:
        raise ValueError("ventanas inválidas")
    n = len(m.days)
    windows, joined = [], []
    for start in range(train, n - step + 1, step):
        past = np.arange(start - train if mode == "móvil" else 0, start)
        ahead, own = np.arange(start, min(start + test, n)), np.arange(start, start + step)
        inside = m.window(past)
        i = choose(inside, metric, min_trades * len(past) / n, max_drawdown)
        row = {"train": [str(m.names[past[0]]), str(m.names[past[-1]])], "test": [str(m.names[ahead[0]]), str(m.names[ahead[-1]])],
               "config": i}  # fmt: skip
        if i is None:
            row |= {
                "in_sharpe": None,
                "out_sharpe": 0.0,
                "out_net": 0.0,
                "step_net": 0.0,
                "trades": 0,
                "rank": None,
            }
        else:
            out = m.window(ahead)
            ranks = out[metric]
            row |= {"in_sharpe": float(inside["sharpe"][i]), "out_sharpe": float(out["sharpe"][i]),
                    "out_net": float(out["net"][i]), "trades": int(m.data["trades"][i, own].sum()),
                    "step_net": float(m.data["total"][i, own].sum(dtype=float)),
                    "rank": float(((ranks < ranks[i]).mean() + (ranks <= ranks[i]).mean()) / 2)}  # fmt: skip
        windows.append(row)
        joined.append((i, own))
    if not windows:
        raise ValueError("no hay suficientes meses para una ventana")
    net = np.array([w["step_net"] for w in windows])
    curve = np.cumsum(net)
    inside = np.array([w["in_sharpe"] for w in windows if w["config"] is not None])
    outside = np.array([w["out_sharpe"] for w in windows if w["config"] is not None])
    used = [w["config"] for w in windows if w["config"] is not None]
    return {
        "mode": mode, "train_months": train, "test_months": test, "step_months": step, "windows": windows,
        "net": float(net.sum()), "equity": curve.round(2).tolist(), "profitable_steps": float((net > 0).mean()),
        "monthly_drawdown": float((np.maximum(np.maximum.accumulate(curve), 0) - curve).max()),
        "trades": int(sum(w["trades"] for w in windows)),
        "mean_in_sharpe": float(inside.mean()) if len(inside) else None,
        "mean_out_sharpe": float(outside.mean()) if len(outside) else None,
        "efficiency": float(outside.mean() / inside.mean()) if len(inside) and inside.mean() > 0 else None,
        "distinct_configs": len(set(used)),
        "changes": int(sum(a != b for a, b in zip(used, used[1:], strict=False))),
        "picks": [[i, [int(k) for k in own]] for i, own in joined],
    }  # fmt: skip


def purged_cv(m: Months, *, folds=6, embargo=1, metric="sharpe", min_trades=100, max_drawdown=np.inf) -> dict:
    """Each block of months is tested with a choice made on the others, minus `embargo` months on both sides.

    The whole months removed around the test (purge and embargo) are longer than any position in the lab.
    """
    n, out = len(m.days), []
    for block in np.array_split(np.arange(n), folds):
        train = np.array([k for k in range(n) if k < block[0] - embargo or k > block[-1] + embargo])
        inside = m.window(train)
        i = choose(inside, metric, min_trades * len(train) / n, max_drawdown)
        result = m.window(block)
        out.append({"test": [str(m.names[block[0]]), str(m.names[block[-1]])], "config": i,
                    "train_sharpe": None if i is None else float(inside["sharpe"][i]),
                    "test_sharpe": 0.0 if i is None else float(result["sharpe"][i]),
                    "test_net": 0.0 if i is None else float(result["net"][i])})  # fmt: skip
    return {"folds": out, "embargo_months": embargo, "net": float(sum(f["test_net"] for f in out)),
            "profitable_folds": float(np.mean([f["test_net"] > 0 for f in out]))}  # fmt: skip
