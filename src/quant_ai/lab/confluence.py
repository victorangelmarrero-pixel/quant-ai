"""Does each extra confirmation improve the plain IFVG rule? One filter at a time, plus a feature ablation.

Registered in docs/ifvg_preregistration.md, amendment 1. Uses only what was known before each entry.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from quant_ai.lab.auction import previous_profile
from quant_ai.lab.flow.profile import migration
from quant_ai.lab.ifvg import OPEN, REFERENCE, SESSION_LEVELS, IfvgFamily

FILTERS = {
    "fuera_de_valor": "la entrada está fuera del área de valor de ayer, del lado que favorece volver",
    "dentro_de_valor": "la entrada está dentro del área de valor de ayer",
    "valor_a_favor": "el valor de ayer se movió a favor frente a la sesión previa",
    "cerca_de_lvn": "hay un nodo de bajo volumen de ayer a 0.1% o menos del gap",
    "spy_a_favor": "SPY cerró ayer a favor de la operación",
    "spy_contra_tlt": "ayer SPY fue a favor y los bonos (TLT) en contra",
    "promedio_200": "el Nasdaq cerró ayer del lado favorable de su promedio de 200 días",
    "barrido_de_sesion": "se barrió un nivel de sesión y no solo de estructura",
}
# name: (group, definition). All values are known at the confirmation minute.
FEATURES = {
    "profundidad": ("barrido", "|mínimo del barrido − nivel| / precio, en puntos básicos"),
    "minutos_fuera": ("barrido", "minutos cuyo cierre quedó más allá del nivel"),
    "minutos_recuperar": ("barrido", "minutos entre el barrido y la primera recuperación del nivel"),
    "minutos_confirmar": ("barrido", "minutos entre el barrido y la inversión del gap"),
    "nivel_de_sesion": ("barrido", "1 si se barrió un nivel de sesión"),
    "ancho_gap": ("gap", "ancho del gap / precio, en puntos básicos"),
    "edad_gap": ("gap", "minutos entre la formación del gap y su inversión"),
    "distancia_mitad": ("gap", "(entrada − mitad del gap) / riesgo"),
    "riesgo": ("gap", "|entrada − stop| / precio, en puntos básicos"),
    "distancia_liquidez": ("gap", "distancia a la liquidez más cercana a favor / riesgo, máximo 10"),
    "distancia_poc": ("perfil", "(entrada − POC de ayer) / ancho del área de valor, a favor es positivo (perfil estimado)"),
    "distancia_val": ("perfil", "(entrada − borde cercano del área de ayer) / ancho del área (perfil estimado)"),
    "asimetria": ("perfil", "asimetría del volumen por precio de ayer (perfil estimado)"),
    "solape": ("perfil", "parte compartida de las áreas de valor de las dos sesiones anteriores (perfil estimado)"),
    "migracion_poc": ("perfil", "movimiento del POC entre las dos sesiones anteriores / ancho del área"),
    "hora": ("contexto", "minutos desde las 09:30"),
    "volumen_relativo": ("contexto", "volumen desde las 09:30 / mediana del mismo tramo en 20 días anteriores"),
    "volatilidad": ("contexto", "mediana del rango diario de 20 días anteriores / precio"),
    "tendencia": ("contexto", "cierre de ayer / promedio de 200 días − 1, a favor es positivo"),
    "spy_ayer": ("entre mercados", "rendimiento de SPY de ayer, a favor es positivo"),
    "tlt_ayer": ("entre mercados", "rendimiento de TLT de ayer, a favor es positivo"),
    "correlacion": ("entre mercados", "correlación de 60 días entre SPY y TLT hasta ayer"),
}  # fmt: skip
NEEDS_TRADES = (
    "desequilibrio compra/venta", "desequilibrio del libro", "delta", "CVD", "divergencia de delta", "aceleración de delta", "absorción",
    "agotamiento", "iniciativa", "persistencia de liquidez", "cancelaciones", "reposición", "operaciones grandes", "posibles atrapados",
)  # fmt: skip


def other_markets(panel_dates, close: dict[str, np.ndarray], dates) -> pd.DataFrame:
    """Values of the last session strictly before each date."""
    f = pd.DataFrame(close, index=pd.DatetimeIndex(panel_dates)).pct_change()
    f["correlacion"] = f["SPY"].rolling(60).corr(f["TLT"])
    at = f.index.searchsorted(pd.DatetimeIndex(dates), side="left") - 1
    out = f.iloc[np.maximum(at, 0)].reset_index(drop=True)
    out[at < 0] = np.nan
    return out


def trades_with_context(f: IfvgFamily, markets: pd.DataFrame | None = None, config=None) -> pd.DataFrame:
    """Every reference trade of the family with its filters and features. Missing inputs stay missing."""
    d, q, sign = f.d, config or REFERENCE, f.sign
    close = pd.Series([d.c[i, f.end(i) - 1] for i in range(len(d))], dtype=float)
    # Prices are not adjusted across contracts, so the average uses returns measured inside each contract.
    same = [i > 0 and d.h[i - 1, OPEN : OPEN + 390].max() == d.prev[i, 2] for i in range(len(d))]
    step = np.where(same, close / close.shift(1), 1.0)
    index = pd.Series(np.cumprod(np.nan_to_num(step, nan=1.0)))
    trend = (index / index.rolling(200).mean() - 1).shift(1)
    spread = pd.Series(d.h[:, OPEN : OPEN + 390].max(1) - d.l[:, OPEN : OPEN + 390].min(1)) / close
    volatility = spread.rolling(20).median().shift(1)
    flow = np.cumsum(d.v[:, OPEN : OPEN + 390], axis=1)
    cache: dict = {}

    def profile(i):
        if i not in cache:
            p = previous_profile(d, i) if i > 0 else None
            cache[i] = p.describe() if p is not None else None
        return cache[i]

    rows = []
    for i, setups in f.found(q):
        for t in f.day_trades(setups, q):
            s, p = t["s"], t["p"]
            entry, price = p["entry"], abs(p["entry"])
            row = {
                "day": i,
                "date": d.dates[i],
                "net": t["net"],
                "gross": t["gross"],
                "r": t["net"] / (t["n"] * p["risk"] * f.inst.tick * f.inst.multiplier),
            }
            row |= {
                "profundidad": 1e4 * (s.level - s.low) / price, "minutos_fuera": s.below, "minutos_recuperar": s.recovered - s.swept,
                "minutos_confirmar": s.t - s.swept, "nivel_de_sesion": float(any(x in SESSION_LEVELS for x in s.levels)),
                "ancho_gap": 1e4 * (s.hi - s.lo) / price, "edad_gap": s.t - s.formed, "distancia_mitad": (entry - (s.hi + s.lo) / 2) / p["risk"],
                "riesgo": 1e4 * p["risk"] / price, "distancia_liquidez": min((s.targets[0][0] - entry) / p["risk"], 10) if s.targets else 10,
                "hora": s.t - OPEN, "volatilidad": volatility[i], "tendencia": sign * trend[i],
            }  # fmt: skip
            past = flow[max(0, i - 20) : i, s.t - OPEN - 1]
            row["volumen_relativo"] = flow[i, s.t - OPEN - 1] / np.median(past) if len(past) >= 10 else np.nan
            a, b = profile(i), profile(i - 1) if i > 1 else None
            row["barrido_de_sesion"] = bool(row["nivel_de_sesion"])
            row["promedio_200"] = None if np.isnan(trend[i]) else bool(sign * trend[i] > 0)
            if a:
                width, at = max(a["vah"] - a["val"], 1), sign * entry
                near = a["val"] if sign > 0 else a["vah"]
                row |= {"distancia_poc": sign * (at - a["poc"]) / width, "distancia_val": sign * (at - near) / width, "asimetria": sign * a["skew"],
                        "fuera_de_valor": bool(sign * (at - near) < 0), "dentro_de_valor": bool(a["val"] <= at <= a["vah"])}  # fmt: skip
                gap = sorted((sign * s.lo, sign * s.hi))
                row["cerca_de_lvn"] = any(
                    x["low"] - 0.001 * price <= gap[1] and x["high"] + 0.001 * price >= gap[0]
                    for x in a["lvn"]
                )
                if b:
                    m = migration(b, a)
                    row |= {"solape": m["overlap"], "migracion_poc": sign * m["poc_move"] / width,
                            "valor_a_favor": m["bias"] == ("alcista" if sign > 0 else "bajista")}  # fmt: skip
            if markets is not None and np.isfinite(markets["SPY"][i]):
                spy, tlt = sign * markets["SPY"][i], sign * markets["TLT"][i]
                row |= {"spy_ayer": spy, "tlt_ayer": tlt, "correlacion": markets["correlacion"][i], "spy_a_favor": bool(spy > 0),
                        "spy_contra_tlt": bool(spy > 0 and tlt < 0)}  # fmt: skip
            rows.append(row)
    out = pd.DataFrame(rows)
    for c in (*FEATURES, *FILTERS):
        if c not in out:
            out[c] = np.nan
    return out


def _sum(x: pd.DataFrame, days: int) -> dict:
    up, down = x["net"].clip(lower=0).sum(), -x["net"].clip(upper=0).sum()
    return {"trades": len(x), "net": float(x["net"].sum()), "per_trade": float(x["net"].mean()) if len(x) else None,
            "per_session": float(x["net"].sum() / days), "win_rate": float((x["net"] > 0).mean()) if len(x) else None,
            "profit_factor": float(up / down) if down > 0 else None, "avg_r": float(x["r"].mean()) if len(x) else None}  # fmt: skip


def filters(
    dev: pd.DataFrame, later: pd.DataFrame, days: tuple[int, int], *, tests=16, draws=20_000, seed=0
) -> list[dict]:
    """Each filter against dropping the same number of trades at random. Unknown filter values are excluded from both."""
    rng, out = np.random.default_rng(seed), []
    for name, meaning in FILTERS.items():
        row = {"filter": name, "meaning": meaning}
        for part, x, n in (("development", dev, days[0]), ("validation", later, days[1])):
            known = x[x[name].notna()]
            keep = known[known[name].astype(bool)]
            wins = known["net"] > 0
            row[part] = {"base": _sum(known, n), "kept": _sum(keep, n), "unknown": int(x[name].isna().sum()),
                         "winners_rejected": float(1 - (keep["net"] > 0).sum() / wins.sum()) if wins.any() else None}  # fmt: skip
            if part == "development" and 0 < len(keep) < len(known):
                net, k = known["net"].to_numpy(), len(keep)
                means = np.array([rng.choice(net, k, replace=False).mean() for _ in range(draws)])
                row["p"] = float((1 + (means >= keep["net"].mean() - 1e-9).sum()) / (1 + draws))
        better = all(
            row[p]["kept"]["trades"] and row[p]["kept"]["per_trade"] > row[p]["base"]["per_trade"]
            for p in ("development", "validation")
        )
        row["adds"] = bool(better and row.get("p", 1) < 0.05 / tests)
        out.append(row)
    return out


def auc(score, y) -> float:
    """Chance that a winner scores above a loser; ties count half."""
    y = np.asarray(y, bool)
    if y.all() or not y.any():
        return float("nan")
    rank = pd.Series(score).rank().to_numpy()
    n = y.sum()
    return float((rank[y].sum() - n * (n + 1) / 2) / (n * (~y).sum()))


def fit(x: np.ndarray, y: np.ndarray, penalty=10.0, steps=30):
    """Ridge logistic regression by Newton's method. Scaling and medians come from the training rows only."""
    middle = np.nanmedian(x, 0)
    middle = np.where(np.isfinite(middle), middle, 0)
    z = np.where(np.isfinite(x), x, middle)
    low, high = np.quantile(z, [0.01, 0.99], axis=0)
    z = np.clip(z, low, high)
    mean, sd = z.mean(0), np.where(z.std(0) > 1e-12, z.std(0), 1)
    a = np.c_[np.ones(len(z)), (z - mean) / sd]
    w, ridge = np.zeros(a.shape[1]), np.diag([1e-9, *[penalty] * x.shape[1]])
    for _ in range(steps):
        p = 1 / (1 + np.exp(-a @ w))
        move = np.linalg.solve(a.T @ (a * (p * (1 - p))[:, None]) + ridge, a.T @ (y - p) - ridge @ w)
        w += move
        if np.abs(move).max() < 1e-8:
            break

    def predict(new):
        v = np.clip(np.where(np.isfinite(new), new, middle), low, high)
        return 1 / (1 + np.exp(-np.c_[np.ones(len(v)), (v - mean) / sd] @ w))

    return predict, w[1:]


def ablation(dev: pd.DataFrame, later: pd.DataFrame, first_years=3) -> dict:
    """Out-of-sample AUC with every group, without each group, and with each group alone."""
    groups = list(dict.fromkeys(g for g, _ in FEATURES.values()))
    year = pd.DatetimeIndex(dev["date"]).year.to_numpy()
    folds = sorted(set(year))[first_years:]
    y, y2 = (dev["net"] > 0).to_numpy(float), (later["net"] > 0).to_numpy(float)

    def run(names):
        x, x2 = dev[names].to_numpy(float), later[names].to_numpy(float)
        ahead = np.full(len(dev), np.nan)
        for k in folds:
            ahead[year == k] = fit(x[year < k], y[year < k])[0](x[year == k])
        used = np.isfinite(ahead)
        predict, w = fit(x, y)
        score = predict(x2)
        best = score >= np.median(predict(x))
        return {"walk_forward_auc": float(np.nanmean([auc(ahead[year == k], y[year == k]) for k in folds])), "validation_auc": auc(score, y2),
                "scored": int(used.sum()), "validation_net_top_half": float(later["net"][best].sum()),
                "validation_net_all": float(later["net"].sum()), "weights": dict(zip(names, w.tolist(), strict=True))}  # fmt: skip

    every = run(list(FEATURES))
    out = {"all": every, "groups": []}
    for g in groups:
        rest = run([n for n, (k, _) in FEATURES.items() if k != g])
        alone = run([n for n, (k, _) in FEATURES.items() if k == g])
        lost = [every[m] - rest[m] for m in ("walk_forward_auc", "validation_auc")]
        out["groups"].append({"group": g, "loss_walk_forward": lost[0], "loss_validation": lost[1], "alone_walk_forward": alone["walk_forward_auc"],
                              "alone_validation": alone["validation_auc"], "adds": bool(min(lost) > 0)})  # fmt: skip
    out["features"] = [
        {"name": n, "group": g, "definition": t, "available": float(dev[n].notna().mean())}
        for n, (g, t) in FEATURES.items()
    ]
    out["unavailable"] = list(NEEDS_TRADES)
    return out
