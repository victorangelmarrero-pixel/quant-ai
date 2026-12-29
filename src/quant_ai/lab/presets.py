"""Preregistered experiments (docs/strategy_lab_preregistration.md, with amendment 1). Specs are plain JSON."""

from __future__ import annotations

from quant_ai.lab.specs import INSTRUMENTS, Costs

MNQ_ITEMISED = (
    INSTRUMENTS["MNQ"].with_costs(Costs(commission=1.24, spread_ticks=1, slippage_ticks=2)).to_dict()
)
SEEN = "sí: 2016 a nov 2026 ya se usó en estudios anteriores del Nasdaq-100"
CRITERIA = {
    "pbo": 0.05, "reality_check_p": 0.05, "dsr": 0.95, "profit_factor": 1.10, "gross_to_cost": 2.0,
    "neighbours_profitable": 0.8, "neighbours_ratio": 0.5, "mc_drawdown_probability": 0.10, "positive_years": 0.6,
}  # fmt: skip
BASE = {
    "seed": 20261225, "walk_forward": {"train": 12, "test": 3, "step": 1, "mode": "móvil"},
    "reality_check": {"replications": 10_000, "block": 10, "sensitivity": [5, 20]}, "pbo_blocks": 16,
    "monte_carlo": {"sims": 10_000, "horizon": 252, "block": 10}, "criteria": CRITERIA, "prior_trials": 50,
    "optimizers": None, "accounts": None, "check": None, "holdout_seen": SEEN,
}  # fmt: skip
ORB_NQ_A = BASE | {
    "name": "ORB-NQ-A", "kind": "reproducción", "dataset": "NQ-1min", "instrument": INSTRUMENTS["NQ"].to_dict(),
    "title": "Reproducción histórica del ORB en NQ (2023-2024 contra 2025-2026)",
    "split": {"development": ["2023-01-01", "2024-12-31"], "comparison": ["2025-01-01", "2026-11-27"]},
    "select": {"metric": "net", "min_trades": 0, "max_drawdown": None}, "min_validation_trades": 0,
    "account": {"capital": 50_000, "ruin": 2_000, "target": 3_000},
}  # fmt: skip
ORB_MNQ_B = BASE | {
    "name": "ORB-MNQ-B", "kind": "investigación", "dataset": "NQ-1min", "instrument": MNQ_ITEMISED,
    "title": "Investigación nueva del ORB: precios de NQ con tamaño de 1 MNQ",
    "split": {"fractions": [0.6, 0.2, 0.2]},
    "select": {"metric": "sharpe", "min_trades": 100, "max_drawdown": 2_000}, "min_validation_trades": 50,
    "account": {"capital": 50_000, "ruin": 2_000, "target": 3_000},
    "optimizers": {"evaluations": 1_000, "seeds": 20},
    "accounts": {"mode": "sigue al cierre"},
    "check": {"dataset": "QQQ-1min", "instrument": INSTRUMENTS["QQQ"].to_dict()},
}  # fmt: skip
FAMILIAS_C = BASE | {
    "name": "FAMILIAS-C", "kind": "investigación", "dataset": "ETF-1d", "instrument": None,
    "title": "Nueve familias en velas diarias de QQQ, SPY, IWM, GLD y TLT",
    "split": {"fractions": [0.6, 0.2, 0.2]},
    "select": {"metric": "sharpe", "min_trades": 30, "max_drawdown": 750}, "min_validation_trades": 10,
    "account": {"capital": 1_500, "ruin": 750, "target": 300},
}  # fmt: skip
# docs/ifvg_preregistration.md. Each direction also counts the other one's 2,700 configurations as earlier trials.
IFVG = {
    side: BASE | {
        "name": f"IFVG-{side.upper()}", "kind": "investigación", "dataset": "NQ-24h", "instrument": MNQ_ITEMISED, "side": side,
        "title": f"Barrido de liquidez + IFVG en NQ, {side}s, riesgo de $200 al día en MNQ",
        "split": {"fractions": [0.6, 0.2, 0.2]}, "prior_trials": 2_750,
        "select": {"metric": "sharpe", "min_trades": 100, "max_drawdown": 2_000}, "min_validation_trades": 50,
        "account": {"capital": 50_000, "ruin": 2_000, "target": 3_000},
    } for side in ("largo", "corto")
}  # fmt: skip
# Amendment 1 of the same document: strategy F with a profile estimated from candles.
SUBASTA = {
    side: IFVG[side] | {
        "name": f"SUBASTA-{side.upper()}", "family": "subasta", "prior_trials": 5_642,
        "title": f"Subasta fallida en el área de valor de ayer, {side}s en MNQ (perfil estimado con velas)",
    } for side in ("largo", "corto")
}  # fmt: skip
PRESETS = {s["name"]: s for s in (ORB_NQ_A, ORB_MNQ_B, FAMILIAS_C, *IFVG.values(), *SUBASTA.values())}


def check_spec(spec: dict) -> dict:
    """Fill the defaults and refuse anything the runner could misread."""
    unknown = set(spec) - set(BASE) - set(ORB_NQ_A) - {"only", "side", "family"}
    if unknown:
        raise ValueError(f"campos desconocidos: {sorted(unknown)}")
    s = (
        BASE
        | {"account": ORB_NQ_A["account"], "min_validation_trades": 0, "title": spec.get("name", "")}
        | spec
    )
    missing = {"name", "kind", "dataset", "split", "select"} - set(s)
    if missing:
        raise ValueError(f"faltan campos: {sorted(missing)}")
    if not str(s["name"]).replace("-", "").replace("_", "").isalnum() or len(s["name"]) > 40:
        raise ValueError("el nombre solo puede tener letras, números y guiones")
    if s["kind"] not in ("investigación", "reproducción"):
        raise ValueError("el tipo debe ser investigación o reproducción")
    if (s["kind"] == "reproducción") != ("comparison" in s["split"]):
        raise ValueError("una reproducción compara dos períodos fijos; una investigación usa tres partes")
    from quant_ai.lab.metrics import MAXIMISE

    if s["select"].get("metric") not in {"net", "sharpe"} & set(MAXIMISE):
        raise ValueError("la elección usa net o sharpe")
    if (
        not 100 <= s["reality_check"]["replications"] <= 20_000
        or not 100 <= s["monte_carlo"]["sims"] <= 20_000
    ):
        raise ValueError("réplicas y simulaciones deben estar entre 100 y 20,000")
    if s["criteria"].keys() != CRITERIA.keys():
        raise ValueError("los criterios deben ser los diez del sistema")
    return s
