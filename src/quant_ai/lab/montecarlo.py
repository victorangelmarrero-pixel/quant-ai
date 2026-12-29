"""Monte Carlo on one strategy's results: resampling, execution trouble and market shocks.

Every scenario builds (simulations × horizon) daily results in dollars from what the strategy already did, so it
measures how bad the same edge could look, not whether the edge is real. Seeds are fixed.
"""

from __future__ import annotations

import numpy as np

from quant_ai.lab.metrics import YEAR
from quant_ai.lab.optimize import _erf

SCENARIOS = {
    "bloques": "Días en bloques al azar (principal). Conserva rachas cortas",
    "días": "Días al azar con repetición",
    "barajar": "Los mismos días en otro orden, sin repetir",
    "deslizamiento": "Deslizamiento extra al azar por operación, en promedio igual al costo base",
    "comisión": "Costo multiplicado al azar entre 1 y 2 en cada simulación",
    "retrasos": "30% de los días se ejecutan con un minuto o un día de retraso",
    "operaciones perdidas": "10% de las operaciones no se ejecuta",
    "poca liquidez": "En 20% de los días el costo se triplica",
    "volatilidad": "20 días seguidos con resultados al doble",
    "caída repentina": "Una pérdida de 3 veces el peor día histórico, en un día al azar",
    "rachas malas": "Días buenos y malos agrupados (correlación 0.7 en el orden)",
    "choque correlacionado": "Caída repentina, volatilidad y costo triple durante los mismos 20 días",
    "parámetros": "Cada simulación usa una configuración vecina al azar",
}


def _blocks(rng, days, sims, horizon, block):
    fresh = rng.random((sims, horizon)) < 1 / block
    fresh[:, 0] = True
    starts = rng.integers(0, days, (sims, horizon))
    at = np.maximum.accumulate(np.where(fresh, np.arange(horizon), 0), axis=1)
    return (np.take_along_axis(starts, at, 1) + np.arange(horizon) - at) % days


def _persistent(rng, x, sims, horizon, rho=0.7):
    """Same distribution of days, but good and bad days cluster: a Gaussian AR(1) picks the quantile."""
    noise = rng.standard_normal((sims, horizon)).astype(np.float32)
    z = np.empty_like(noise)
    z[:, 0] = noise[:, 0]
    for t in range(1, horizon):
        z[:, t] = rho * z[:, t - 1] + np.sqrt(1 - rho * rho) * noise[:, t]
    # The quantile comes from the normal law, not from ranks inside one simulation: totals must be free to differ.
    level = 0.5 * (1 + _erf(z / np.sqrt(2)))
    return np.argsort(x, kind="stable")[np.minimum((level * len(x)).astype(int), len(x) - 1)]


def draw(name, rng, x, cost, sims, horizon, *, block=10.0, delayed=None, neighbours=None):
    """One scenario as a (sims × horizon) matrix. `x` is daily net and `cost` the cost inside each day."""
    days = len(x)
    if name == "barajar":
        size = min(horizon, days)
        return x[np.argsort(rng.random((sims, days)), axis=1)[:, :size]]
    if name == "días":
        return x[rng.integers(0, days, (sims, horizon))]
    if name == "rachas malas":
        return x[_persistent(rng, x, sims, horizon)]
    at = _blocks(rng, days, sims, horizon, block)
    if name == "parámetros":
        return neighbours[rng.integers(0, len(neighbours), sims)[:, None], at]
    y, c = x[at], cost[at]
    window = np.arange(horizon) - rng.integers(0, max(horizon - 20, 1), sims)[:, None]
    window = (window >= 0) & (window < 20)
    crash = np.arange(horizon) == rng.integers(0, horizon, sims)[:, None]
    if name == "deslizamiento":
        y = y - rng.exponential(1, y.shape) * c
    elif name == "comisión":
        y = y - rng.random((sims, 1)) * c
    elif name == "retrasos":
        y = np.where(rng.random(y.shape) < 0.3, delayed[at], y)
    elif name == "operaciones perdidas":
        y = np.where(rng.random(y.shape) < 0.1, 0, y)
    elif name == "poca liquidez":
        y = y - 2 * c * (rng.random(y.shape) < 0.2)
    elif name == "volatilidad":
        y = np.where(window, 2 * y, y)
    elif name == "caída repentina":
        y = y + crash * 3 * min(x.min(), 0)
    elif name == "choque correlacionado":
        first = window & (np.cumsum(window, 1) == 1)
        y = np.where(window, 2 * y - 2 * c, y) + first * 3 * min(x.min(), 0)
    elif name != "bloques":
        raise ValueError(name)
    return y


def paths_summary(y: np.ndarray, *, capital: float, ruin: float, target: float | None, bands=False) -> dict:
    """`ruin` is the loss from the start or from a peak that ends the account; `target` the profit that is sought."""
    equity = np.cumsum(y, axis=1, dtype=float)
    peak = np.maximum(np.maximum.accumulate(equity, axis=1), 0)
    under = peak - equity
    worst, final = under.max(1), equity[:, -1]
    broke = (equity <= -ruin).any(1)
    drawdown_hit = np.where((under >= ruin).any(1), (under >= ruin).argmax(1), y.shape[1])
    run = streak = longest = water = np.zeros(len(y), int)
    for t in range(y.shape[1]):
        # A day without a trade neither breaks nor extends a losing streak.
        run = np.where(y[:, t] < 0, run + 1, np.where(y[:, t] > 0, 0, run))
        streak = np.maximum(streak, run)
        water = np.where(under[:, t] > 1e-9, water + 1, 0)
        longest = np.maximum(longest, water)
    q05 = float(np.quantile(final, 0.05))
    out = {
        "p_loss": float((final < 0).mean()), "p_ruin": float(broke.mean()),
        "p_drawdown_over_limit": float((worst > ruin).mean()), "expected_drawdown": float(worst.mean()),
        "drawdown_p95": float(np.quantile(worst, 0.95)), "worst_drawdown": float(worst.max()),
        "median": float(np.median(final)), "p05": q05, "p95": float(np.quantile(final, 0.95)),
        "mean": float(final.mean()), "var95": -q05, "es95": -float(final[final <= q05].mean()),
        "longest_losing_streak_p95": float(np.quantile(streak, 0.95)),
        "recovery_days_p50": float(np.median(longest)), "recovery_days_p95": float(np.quantile(longest, 0.95)),
        "capital_needed_p95": float(np.quantile(worst, 0.95)) + 0.0, "return_on_capital_median": float(np.median(final)) / capital,
        "simulations": len(y), "horizon": y.shape[1],
    }  # fmt: skip
    if target:
        reach = np.where((equity >= target).any(1), (equity >= target).argmax(1), y.shape[1])
        out["p_target"] = float(((reach < y.shape[1]) & (reach < drawdown_hit)).mean())
    if bands:
        at = np.unique(np.linspace(0, y.shape[1] - 1, 64).astype(int))
        out["bands"] = {"day": (at + 1).tolist(), **{f"p{p}": np.quantile(equity[:, at], p / 100, axis=0).round(2).tolist()
                        for p in (5, 25, 50, 75, 95)}}  # fmt: skip
        out["paths"] = equity[:: max(len(y) // 40, 1)][:40, at].round(2).tolist()
        counts, edges = np.histogram(final, bins=50)
        out["final_hist"] = {"counts": counts.tolist(), "edges": edges.round(2).tolist()}
        counts, edges = np.histogram(worst, bins=50)
        out["drawdown_hist"] = {"counts": counts.tolist(), "edges": edges.round(2).tolist()}
    return out


def run(net, cost, *, delayed=None, neighbours=None, sims=10_000, horizon=YEAR, block=10.0, seed=0, capital=50_000.0,
        ruin=2_000.0, target=3_000.0) -> dict:  # fmt: skip
    x, c = np.asarray(net, float), np.asarray(cost, float)
    if len(x) < 60 or not np.any(x):
        raise ValueError("Monte Carlo necesita al menos 60 días con alguna operación")
    out = {}
    for k, name in enumerate(SCENARIOS):
        if (name == "retrasos" and delayed is None) or (name == "parámetros" and neighbours is None):
            out[name] = {"note": SCENARIOS[name], "status": "no calculado: falta la serie necesaria"}
            continue
        rng = np.random.default_rng([seed, k])
        y = draw(name, rng, x, c, sims, horizon, block=block, delayed=delayed, neighbours=neighbours)
        out[name] = {"note": SCENARIOS[name], **paths_summary(y, capital=capital, ruin=ruin, target=target,
                                                              bands=name == "bloques")}  # fmt: skip
    return {"scenarios": out, "primary": "bloques", "seed": seed, "block": block, "capital": capital, "ruin": ruin,
            "target": target}  # fmt: skip
