"""Acceptance criteria and the 0-100 robustness score. The score orders candidates; it never rescues a failure."""

from __future__ import annotations

import numpy as np

WEIGHTS = {"significancia": 20, "walk_forward": 20, "riesgo": 15, "caída": 15, "parámetros": 10, "monte_carlo": 10,
           "regímenes": 5, "costos": 5}  # fmt: skip
HOW = {
    "significancia": "promedio de: 1 - PBO/50%, 1 - p/0.20 y DSR",
    "walk_forward": "mitad pasos con ganancia (40% a 70%) y mitad eficiencia fuera/dentro (0 a 0.7); 0 si el neto es negativo",
    "riesgo": "Sharpe de validación entre 0 y 2",
    "caída": "1 - caída de validación / límite, por la mitad; y 1 - caída p95 de Monte Carlo / (2 × límite)",
    "parámetros": "parte de vecinas con ganancia entre 50% y 100%, por Sharpe mediano relativo (0 a 0.8)",
    "monte_carlo": "1 - probabilidad de pérdida en un año / 50%",
    "regímenes": "parte de regímenes con 20 operaciones o más que ganan, entre 30% y 90%",
    "costos": "Sharpe con costo doble / Sharpe base (0 a 0.8)",
}


def _u(value, low, high):
    if value is None or not np.isfinite(value):
        return None
    return float(np.clip((value - low) / (high - low), 0, 1))


def _mean(*parts):
    return None if any(p is None for p in parts) else float(np.mean(parts))


def score(e: dict) -> dict:
    """`e` holds the evidence. A missing component scores zero and is listed, so gaps can never raise the total."""
    v, w, limit = e.get("validation") or {}, e.get("walk_forward") or {}, e["max_drawdown"]
    base, double = e.get("sharpe_base"), e.get("sharpe_double_cost")
    near = _u(e.get("neighbours_profitable"), 0.5, 1)
    relative = _u(e.get("neighbours_ratio"), 0, 0.8)
    parts = {
        "significancia": _mean(_u(0.5 - e["pbo"], 0, 0.5) if e.get("pbo") is not None else None,
                               _u(0.2 - e["rc_p"], 0, 0.2) if e.get("rc_p") is not None else None, _u(e.get("dsr"), 0, 1)),
        "walk_forward": 0.0 if (w.get("net") or 0) <= 0 and w else
                        _mean(_u(w.get("profitable_steps"), 0.4, 0.7), _u(w.get("efficiency"), 0, 0.7)),
        "riesgo": _u(v.get("sharpe"), 0, 2),
        "caída": _mean(_u(limit - v["max_drawdown"], 0, limit) if v.get("max_drawdown") is not None else None,
                       _u(2 * limit - e["mc_drawdown_p95"], 0, 2 * limit) if e.get("mc_drawdown_p95") is not None else None),
        "parámetros": None if near is None or relative is None else near * relative,
        "monte_carlo": _u(0.5 - e["mc_p_loss"], 0, 0.5) if e.get("mc_p_loss") is not None else None,
        "regímenes": _u(e.get("regimes_working"), 0.3, 0.9),
        "costos": _u(double / base, 0, 0.8) if base and base > 0 and double is not None else (0.0 if base is not None else None),
    }  # fmt: skip
    rows = [{"component": k, "weight": WEIGHTS[k], "value": parts[k], "points": WEIGHTS[k] * (parts[k] or 0), "how": HOW[k],
             "missing": parts[k] is None} for k in WEIGHTS]  # fmt: skip
    return {"total": round(sum(r["points"] for r in rows), 1), "components": rows,
            "missing": [r["component"] for r in rows if r["missing"]],
            "note": "La reserva se informa aparte. Un criterio crítico fallado rechaza aunque el puntaje sea alto."}  # fmt: skip


def check(name, value, rule, passed, critical=True) -> dict:
    known = value is not None and (not isinstance(value, float) or np.isfinite(value))
    return {"name": name, "value": value if known else None, "rule": rule, "passed": bool(passed) if known else None,
            "critical": critical}  # fmt: skip


def verdict(checks: list[dict]) -> tuple[str, list[str]]:
    """Any clear failure rejects. With no failure, something that could not be measured leaves it inconclusive."""
    failed = [c for c in checks if c["critical"] and c["passed"] is False]
    unknown = [c for c in checks if c["critical"] and c["passed"] is None]
    text = lambda c: f"{c['name']}: {_show(c['value'])} (se pedía {c['rule']})"  # noqa: E731
    if failed:
        return "REJECTED", [text(c) for c in failed]
    if unknown:
        return "INCONCLUSIVE", [f"{c['name']}: no se pudo calcular" for c in unknown]
    return "HOLDOUT_PENDING", []


def _show(v):
    return (
        f"{v:,.4g}"
        if isinstance(v, float) and abs(v) < 1000
        else f"{v:,.0f}"
        if isinstance(v, (int, float))
        else str(v)
    )
