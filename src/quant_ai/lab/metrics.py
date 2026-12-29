"""Performance metrics on daily net dollars, for one strategy or a whole matrix. Formulas are in FORMULAS."""

from __future__ import annotations

import numpy as np

YEAR = 252
FORMULAS = {
    "net": "suma del resultado diario después de costos",
    "sharpe": "media diaria / desviación diaria × √252, con ceros en los días sin operación",
    "sortino": "media diaria / √(media de min(resultado, 0)²) × √252",
    "max_drawdown": "mayor caída de la suma acumulada desde su máximo anterior, empezando en cero",
    "calmar": "resultado anual promedio / caída máxima",
    "recovery": "resultado neto / caída máxima",
    "profit_factor": "ganancias / pérdidas, sobre días con operación",
    "expectancy": "resultado neto / número de operaciones",
    "t_stat": "media diaria / (desviación diaria / √días)",
    "expected_shortfall": "promedio del 5% de los días con operación más malos",
    "top5_share": "parte de la suma de ganancias que viene de los 5 mejores días",
    "positive_months": "parte de los meses con resultado mayor que cero",
    "cost_to_gross": "costo promedio / ganancia bruta promedio por operación (más de 0.5 es frágil)",
}


def _safe(a, b):
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(np.abs(b) > 1e-12, a / b, np.nan)


def table(net, entered=None, cost=None, ambiguous=None, *, dates=None, booked=None) -> dict[str, np.ndarray]:
    """Metrics for a matrix (strategies × days). Undefined values are NaN, never zero.

    `net` marks open positions every day. `booked` holds each closed trade's net on its exit day and drives the
    per-trade columns; it defaults to `net`, which is the same thing when nothing is held overnight.
    `entered` is a flag or a count of trades per day. Wins and losses are days with trades, so two trades on one day
    are one result for `win_rate`, `avg_win`, `avg_loss` and `profit_factor`.
    """
    x = np.atleast_2d(np.asarray(net, float))
    n, days = x.shape
    traded = np.atleast_2d(entered) if entered is not None else x != 0
    total, mean = x.sum(1), x.mean(1)
    std = x.std(1, ddof=1) if days > 1 else np.full(n, np.nan)
    std = np.where(std > 1e-12, std, np.nan)
    curve = np.cumsum(x, axis=1)
    peak = np.maximum(np.maximum.accumulate(curve, axis=1), 0)
    drawdown = (peak - curve).max(1)
    b = x if booked is None else np.atleast_2d(np.asarray(booked, float))
    up, down = np.where(b > 0, b, 0), np.where(b < 0, -b, 0)
    below = np.where(x < 0, x, 0)
    trades, wins = traded.sum(1), (up > 0).sum(1)
    active = (traded > 0).sum(1)
    losses = active - wins
    out = {
        "net": total,
        "trades": trades,
        "sharpe": mean / std * np.sqrt(YEAR),
        "sortino": _safe(mean, np.sqrt((below**2).mean(1))) * np.sqrt(YEAR),
        "max_drawdown": drawdown,
        "calmar": _safe(mean * YEAR, drawdown),
        "recovery": _safe(total, drawdown),
        "profit_factor": _safe(up.sum(1), down.sum(1)),
        "expectancy": _safe(b.sum(1), trades),
        "win_rate": _safe(wins, active),
        "avg_win": _safe(up.sum(1), wins),
        "avg_loss": _safe(down.sum(1), losses),
        "worst_day": x.min(1),
        "t_stat": mean / std * np.sqrt(days),
        "top5_share": _safe(np.sort(up, axis=1)[:, -5:].sum(1), up.sum(1)),
    }
    if cost is not None:
        c = np.atleast_2d(cost).sum(1, dtype=float)
        out["costs"] = c
        gross = b.sum(1) + c
        out["gross"] = gross
        out["cost_to_gross"] = np.where(gross > 0, _safe(c, gross), np.nan)
    if ambiguous is not None:
        out["ambiguous"] = np.atleast_2d(ambiguous).sum(1)
    if dates is not None:
        years = np.asarray(dates, "datetime64[Y]")
        marks = np.unique(years)
        out["positive_years"] = np.mean([x[:, years == y].sum(1) > 0 for y in marks], axis=0)
        out["years"] = np.full(n, len(marks))
    return out


def summary(net, entered=None, cost=None, ambiguous=None, *, dates, booked=None) -> dict:
    """Full report for one strategy, JSON-ready."""
    x = np.asarray(net, float)
    out = {k: _json(v[0]) for k, v in table(x, entered, cost, ambiguous, dates=dates, booked=booked).items()}
    b = x if booked is None else np.asarray(booked, float)
    active = np.sort(b[np.asarray(entered, bool)] if entered is not None else b[b != 0])
    out["expected_shortfall"] = (
        _json(active[: max(1, int(np.ceil(len(active) * 0.05)))].mean()) if len(active) else None
    )
    months = np.asarray(dates, "datetime64[M]")
    monthly = {str(m): round(float(x[months == m].sum()), 2) for m in np.unique(months)}
    out["monthly"] = monthly
    out["positive_months"] = float(np.mean([v > 0 for v in monthly.values()])) if monthly else None
    years = np.asarray(dates, "datetime64[Y]")
    out["yearly"] = {str(y): round(float(x[years == y].sum()), 2) for y in np.unique(years)}
    out["days"], out["start"], out["end"] = len(x), str(dates[0]), str(dates[-1])
    out["longest_losing_streak"] = longest_streak(b[b != 0] < 0)
    return out


def longest_streak(mask) -> int:
    best = run = 0
    for m in mask:
        run = run + 1 if m else 0
        best = max(best, run)
    return best


def _json(v):
    v = v.item() if hasattr(v, "item") else v
    if isinstance(v, float):
        return round(v, 6) if np.isfinite(v) else None
    return v


# ---------------------------------------------------------------- fitness
MAXIMISE = ("net", "sharpe", "sortino", "calmar", "profit_factor", "expectancy", "recovery", "t_stat",
            "positive_years")  # fmt: skip
DEFAULT_WEIGHTS = {"sharpe": 0.35, "net": 0.2, "positive_years": 0.2, "recovery": 0.15, "profit_factor": 0.1}


def percentile_rank(values) -> np.ndarray:
    """0 is the worst and 1 the best of this same population. NaN is the worst. Ties share their average rank."""
    v = np.where(np.isfinite(values), values, -np.inf)
    order = np.sort(v)
    lo, hi = np.searchsorted(order, v, "left"), np.searchsorted(order, v, "right")
    return ((lo + hi - 1) / 2) / max(len(v) - 1, 1)


def fitness(m: dict[str, np.ndarray], limits: dict, *, metric: str = "sharpe", weights: dict | None = None):
    """Score and eligibility. `metric` is one column, or "compuesta" for fixed absolute-scale weights.

    Compuesta = Σ weight × clip(value / full_marks, 0, 1). The absolute scale lets an optimiser score candidates one
    at a time without changing earlier scores. Penalties multiply: concentration (share of profit from the 5 best
    days above 50%) and cost (cost above half of the gross).
    """
    ok = (m["trades"] >= limits.get("min_trades", 0)) & (
        m["max_drawdown"] <= limits.get("max_drawdown", np.inf)
    )
    if metric != "compuesta":
        score = np.asarray(m[metric], float)
        score = -score if metric == "max_drawdown" else score
    else:
        full = {"sharpe": 2.0, "sortino": 3.0, "calmar": 2.0, "profit_factor": 1.5, "recovery": 5.0, "t_stat": 4.0,
                "positive_years": 1.0, "net": limits.get("net_full_marks", 1500.0), "expectancy": 5.0}  # fmt: skip
        weights = weights or DEFAULT_WEIGHTS
        score = np.zeros(len(m["net"]))
        for name, weight in weights.items():
            value = m[name] - 1 if name == "profit_factor" else m[name]
            top = full[name] - 1 if name == "profit_factor" else full[name]
            score += weight * np.clip(np.nan_to_num(value / top), 0, 1)
        score *= np.where(np.nan_to_num(m["top5_share"], nan=1.0) > 0.5, 0.5, 1)
        if "cost_to_gross" in m:
            score *= np.where(np.nan_to_num(m["cost_to_gross"], nan=1.0) > 0.5, 0.5, 1)
    return np.where(ok & np.isfinite(score), score, -np.inf), ok


def pareto_front(objectives: np.ndarray) -> np.ndarray:
    """Indices of the non-dominated rows (every column maximised). Sorting first keeps it fast on large sets."""
    f = np.where(np.isfinite(objectives), objectives, -np.inf)
    order = np.lexsort(tuple(-f[:, k] for k in range(f.shape[1] - 1, -1, -1)))
    front = np.empty((0, f.shape[1]))
    keep = []
    for i in order:
        if len(front) and ((front >= f[i]).all(1) & (front > f[i]).any(1)).any():
            continue
        keep.append(i)
        front = np.vstack([front, f[i]])
    return np.array(sorted(keep), int)
