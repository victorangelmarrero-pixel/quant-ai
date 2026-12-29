"""Is the chosen configuration on a plateau or on a lonely peak? Costs, delays, neighbours, periods, instruments."""

from __future__ import annotations

import numpy as np

from quant_ai.lab.families import Family
from quant_ai.lab.metrics import summary, table

STEPS = (-0.2, -0.15, -0.1, -0.05, 0.05, 0.1, 0.15, 0.2)
SHORT = ("net", "trades", "sharpe", "profit_factor", "max_drawdown", "expectancy", "cost_to_gross")


def _brief(rows, k=0) -> dict:
    m = rows.metrics()
    return {n: (None if not np.isfinite(m[n][k]) else float(m[n][k])) for n in SHORT}


def neighbourhood(family: Family, i: int, radius: int = 1) -> dict:
    ids = family.neighbours(i, radius)
    if not len(ids):
        return {"count": 0, "status": "sin vecinas"}
    rows = family.rows(ids)
    m, own = rows.metrics(), family.rows([i]).metrics()["sharpe"][0]
    sharpe = np.nan_to_num(m["sharpe"])
    good, middle = float((m["net"] > 0).mean()), float(np.median(sharpe))
    ratio = middle / own if own > 0 else None
    stable = good >= 0.8 and ratio is not None and ratio >= 0.5
    return {
        "count": len(ids), "profitable": good, "median_sharpe": middle, "worst_sharpe": float(sharpe.min()),
        "own_sharpe": float(own), "median_to_own": ratio, "region": "zona estable" if stable else "pico aislado",
        "items": [{"config": int(j), **family.config(j), "sharpe": float(s), "net": float(n)}
                  for j, s, n in zip(ids, sharpe, m["net"], strict=True)],
    }  # fmt: skip


def perturbations(family: Family, i: int) -> list[dict]:
    """Each numeric parameter moved by ±5 to ±20%, off the grid. Whole-number parameters are rounded."""
    base, out = family.config(i), []
    for name, value in base.items():
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value == 0:
            continue
        for step in STEPS:
            new = value * (1 + step)
            new = max(int(round(new)), 1) if isinstance(value, int) else round(new, 6)
            if new != value:
                out.append((name, step, {**base, name: new}))
    if "exit_time" in base:
        from quant_ai.lab.orb import _clock, exit_minute

        for minutes in (-30, -15, -5, 5, 15, 30):
            moved = exit_minute(base["exit_time"]) + minutes
            if base["range_min"] < moved <= 390:
                out.append(("exit_time", minutes, {**base, "exit_time": _clock(moved)}))
    if not out:
        return []
    rows = family.custom([q for *_, q in out])
    return [
        {"parameter": n, "change": s, "value": q[n], **_brief(rows, k)} for k, (n, s, q) in enumerate(out)
    ]


def stress(family: Family, i: int) -> list[dict]:
    cases = [("Base", {}), ("Costo ×1.5", {"costs": 1.5}), ("Costo ×2", {"costs": 2}), ("Costo ×3", {"costs": 3}),
             ("Sin costo", {"costs": 0}), ("Retraso de 1 vela", {"delay": 1}), ("Retraso de 2 velas", {"delay": 2}),
             ("Retraso de 5 velas", {"delay": 5}), ("Orden dudoso a favor", {"optimistic": True})]  # fmt: skip
    return [{"case": name, **_brief(family.variant(**how).rows([i]))} for name, how in cases]


def without_winners(booked, dates) -> list[dict]:
    b = np.asarray(booked, float)
    order = np.argsort(-b, kind="stable")
    out = []
    for n in (1, 3, 5, 10, 20):
        x = b.copy()
        x[order[:n]] = np.minimum(x[order[:n]], 0)
        m = table(x)
        out.append({"removed": n, "net": float(x.sum()), "sharpe": float(np.nan_to_num(m["sharpe"][0]))})
    return out


def periods(net, dates) -> dict:
    """Every calendar year, and the result of starting on the first day of each year."""
    x, y = np.asarray(net, float), np.asarray(dates, "datetime64[Y]")
    years, starts = [], []
    for k in np.unique(y):
        for store, keep in ((years, y == k), (starts, y >= k)):
            m = table(x[keep])
            store.append(
                {"year": str(k), "net": float(x[keep].sum()), "sharpe": float(np.nan_to_num(m["sharpe"][0]))}
            )
    return {"years": years, "starts": starts}


def study(family: Family, i: int, others: dict[str, Family] | None = None) -> dict:
    rows = family.rows([i])
    booked = rows.net[0] if rows.booked is None else rows.booked[0]
    out = {
        "neighbours": neighbourhood(family, i), "neighbours_wide": neighbourhood(family, i, 2),
        "perturbations": perturbations(family, i), "stress": stress(family, i),
        "without_winners": without_winners(booked, family.dates), "periods": periods(rows.net[0], family.dates),
        "instruments": [],
    }  # fmt: skip
    moved = [p for p in out["perturbations"] if p["net"] is not None]
    out["perturbed_profitable"] = float(np.mean([p["net"] > 0 for p in moved])) if moved else None
    for name, other in (others or {}).items():
        out["instruments"].append({"instrument": name, **_brief(other.rows([i]))})
    if not others and "family" in family.config(i) and "/" not in family.config(i)["symbol"]:
        from quant_ai.lab.daily import SYMBOLS

        q = family.config(i)
        rows = family.custom([{**q, "symbol": s} for s in SYMBOLS])
        out["instruments"] = [{"instrument": s, **_brief(rows, k)} for k, s in enumerate(SYMBOLS)]
    return out


def equity(family: Family, i: int) -> dict:
    """What the comparison charts need for one strategy."""
    rows = family.rows([i])
    x = rows.net[0].astype(float)
    curve = np.cumsum(x)
    peak = np.maximum(np.maximum.accumulate(curve), 0)
    n = 126
    roll = np.full(len(x), np.nan)
    if len(x) > n:
        c1, c2 = np.cumsum(np.r_[0, x]), np.cumsum(np.r_[0, x * x])
        mean = (c1[n:] - c1[:-n]) / n
        sd = np.sqrt(np.maximum((c2[n:] - c2[:-n]) / n - mean**2, 1e-12))
        roll[n - 1 :] = np.where(sd > 1e-5, mean / sd * np.sqrt(252), np.nan)
    booked = x if rows.booked is None else rows.booked[0]
    trades = booked[rows.entered[0] > 0]  # `entered` can be a count of trades that day
    counts, edges = np.histogram(trades, bins=40) if len(trades) else (np.zeros(1), np.zeros(2))
    return {
        "dates": [str(d) for d in family.dates], "equity": curve.round(2).tolist(),
        "drawdown": (curve - peak).round(2).tolist(),
        "rolling_sharpe": [None if not np.isfinite(v) else round(float(v), 3) for v in roll],
        "trade_hist": {"counts": counts.tolist(), "edges": edges.round(2).tolist()},
        "exposure": float((rows.entered[0] > 0).mean()),
        "metrics": summary(rows.net[0], rows.entered[0], rows.cost[0], rows.ambiguous[0], dates=family.dates,
                           booked=None if rows.booked is None else rows.booked[0]),
    }  # fmt: skip
