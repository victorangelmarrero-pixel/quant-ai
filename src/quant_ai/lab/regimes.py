"""Causal market regimes. A day's label uses only earlier closes, and every threshold or model is fitted on training days."""

from __future__ import annotations

import numpy as np
import pandas as pd

from quant_ai import indicators as ind
from quant_ai.lab.metrics import table


def features(f: pd.DataFrame) -> pd.DataFrame:
    """Known before the day starts: everything is shifted one day."""
    c, r = f["close"].astype(float), np.log(f["close"].astype(float)).diff()
    average = c.rolling(50, min_periods=50).mean()
    out = pd.DataFrame({
        "retorno": r,
        "volatilidad": r.rolling(20, min_periods=20).std() * np.sqrt(252),
        "atr": ind.atr(f["high"], f["low"], c, 14) / c,
        "adx": ind.adx(f["high"], f["low"], c, 14)["adx"],
        "pendiente": average.pct_change(20, fill_method=None),
        "momentum": c.pct_change(60, fill_method=None),
        "autocorrelación": r.rolling(60, min_periods=60).corr(r.shift(1)),
        "liquidez": f["volume"] / f["volume"].rolling(60, min_periods=60).mean(),
        "caída": c / c.rolling(252, min_periods=60).max() - 1,
    })  # fmt: skip
    return out.shift(1)


class Hmm:
    """Two-state Gaussian hidden Markov model of daily returns. Labels come from the forward filter only."""

    def fit(self, x, iterations=60):
        x = np.asarray(x, float)
        order = np.abs(x) > np.quantile(np.abs(x), 0.7)
        self.mean = np.array([x[~order].mean(), x[order].mean()])
        self.var = np.array([x[~order].var(), x[order].var()]) + 1e-12
        self.move = np.array([[0.97, 0.03], [0.06, 0.94]])
        self.first = np.array([0.7, 0.3])
        for _ in range(iterations):
            like = self._like(x)
            n = len(x)
            a, scale, b = np.empty((n, 2)), np.empty(n), np.ones((n, 2))
            a[0] = self.first * like[0]
            scale[0] = a[0].sum()
            a[0] /= scale[0]
            for t in range(1, n):
                a[t] = (a[t - 1] @ self.move) * like[t]
                scale[t] = a[t].sum()
                a[t] /= scale[t]
            for t in range(n - 2, -1, -1):
                b[t] = self.move @ (like[t + 1] * b[t + 1]) / scale[t + 1]
            g = a * b
            pair = (
                a[:-1, :, None] * self.move[None] * (like[1:] * b[1:])[:, None] / scale[1:, None, None]
            ).sum(0)
            self.move = pair / pair.sum(1, keepdims=True)
            self.first = g[0] / g[0].sum()
            weight = g.sum(0)
            self.mean = (g * x[:, None]).sum(0) / weight
            self.var = np.maximum((g * (x[:, None] - self.mean) ** 2).sum(0) / weight, 1e-12)
        return self

    def _like(self, x):
        d = (x[:, None] - self.mean) ** 2 / self.var
        return np.maximum(np.exp(-d / 2) / np.sqrt(2 * np.pi * self.var), 1e-300)

    def filter(self, x):
        """P(turbulent state | returns so far)."""
        like, p, out = self._like(np.asarray(x, float)), self.first, []
        for k in like:
            p = p * k / (p * k).sum()
            out.append(p)
            p = p @ self.move
        return np.array(out)[:, int(np.argmax(self.var))]


def kmeans(x, k=3, seed=0, rounds=50):
    rng = np.random.default_rng(seed)
    centers = [x[rng.integers(len(x))]]
    for _ in range(k - 1):
        d = np.min([((x - c) ** 2).sum(1) for c in centers], axis=0)
        centers.append(x[rng.choice(len(x), p=d / d.sum())])
    centers = np.array(centers)
    for _ in range(rounds):
        label = ((x[:, None] - centers) ** 2).sum(-1).argmin(1)
        new = np.array([x[label == j].mean(0) if (label == j).any() else centers[j] for j in range(k)])
        if np.allclose(new, centers):
            break
        centers = new
    return centers


def change_points(x, mean, sd, *, slack=0.5, limit=8.0):
    """Two-sided CUSUM of the scaled squared returns. Returns days since the last alarm and the alarm days."""
    up = down = 0.0
    since, last, alarms = [], 0, []
    level = mean
    for t, v in enumerate(x):
        z = (v - level) / sd if np.isfinite(v) else 0.0
        up, down = max(0.0, up + z - slack), max(0.0, down - z - slack)
        if up > limit or down > limit:
            alarms.append(t)
            recent = x[max(t - 20, 0) : t + 1]
            up, down, last, level = 0.0, 0.0, t, float(np.nanmean(recent))
        since.append(t - last)
    return np.array(since), alarms


class Regimes:
    """Fit on training days, then label any later day with frozen thresholds."""

    def fit(self, f: pd.DataFrame, end: int) -> Regimes:
        x = features(f).iloc[:end]
        q = lambda name, p: float(x[name].quantile(p))  # noqa: E731
        self.limits = {
            "volatilidad_alta": q("volatilidad", 2 / 3), "volatilidad_baja": q("volatilidad", 1 / 3),
            "atr_alto": q("atr", 0.5), "crisis_vol": q("volatilidad", 0.95),
            "momentum_fuerte": float(x["momentum"].abs().median()), "liquidez": q("liquidez", 0.5),
            "pendiente": float(x["pendiente"].abs().quantile(1 / 3)),
        }  # fmt: skip
        r = x["retorno"].dropna().to_numpy()
        if len(r) < 250:
            raise ValueError("hacen falta 250 días de entrenamiento para los regímenes")
        self.hmm = Hmm().fit(r)
        cols = ["volatilidad", "pendiente", "momentum", "adx"]
        train = x[cols].dropna()
        self.cols, self.mu, self.sd = cols, train.mean().to_numpy(), train.std().to_numpy()
        self.centers = kmeans((train.to_numpy() - self.mu) / self.sd)
        self.centers = self.centers[np.argsort(self.centers[:, 0])]
        self.shift = float(np.mean(r**2)), float(np.std(r**2))
        return self

    def label(self, f: pd.DataFrame) -> pd.DataFrame:
        x, m = features(f), self.limits
        known = lambda col: x[col].notna().to_numpy()  # noqa: E731

        def pick(col, *rules, other):
            out = np.full(len(x), other, object)
            for mask, name in reversed(rules):
                out[np.asarray(mask)] = name
            out[~known(col)] = "sin historia"
            return out

        out = pd.DataFrame(index=x.index)
        s = x["pendiente"]
        out["tendencia"] = pick(
            "pendiente", (s > m["pendiente"], "alcista"), (s < -m["pendiente"], "bajista"), other="lateral"
        )
        v = x["volatilidad"]
        out["volatilidad"] = pick(
            "volatilidad",
            (v > m["volatilidad_alta"], "alta"),
            (v < m["volatilidad_baja"], "baja"),
            other="media",
        )
        out["rango (ATR)"] = pick("atr", (x["atr"] > m["atr_alto"], "amplio"), other="estrecho")
        out["fuerza (ADX)"] = pick("adx", (x["adx"] >= 25, "con tendencia"), other="sin tendencia")
        out["momentum"] = pick(
            "momentum", (x["momentum"].abs() > m["momentum_fuerte"], "fuerte"), other="débil"
        )
        out["liquidez"] = pick("liquidez", (x["liquidez"] > m["liquidez"], "alta"), other="baja")
        out["autocorrelación"] = pick(
            "autocorrelación", (x["autocorrelación"] > 0, "continúa"), other="se revierte"
        )
        crisis = (x["caída"] < -0.15) | (v > m["crisis_vol"])
        out["crisis"] = pick("volatilidad", (crisis, "crisis"), other="normal")
        r = x["retorno"].fillna(0).to_numpy()
        out["HMM"] = np.where(self.hmm.filter(r) > 0.5, "turbulento", "tranquilo")
        z = (x[self.cols].to_numpy() - self.mu) / self.sd
        near = ((np.nan_to_num(z)[:, None] - self.centers) ** 2).sum(-1).argmin(1)
        names = np.array(["grupo 1 (menos volátil)", "grupo 2", "grupo 3 (más volátil)"], object)
        out["grupos"] = np.where(np.isfinite(z).all(1), names[near], "sin historia")
        since, self.alarms = change_points(r**2, *self.shift)
        out["cambio reciente"] = np.where(since < 20, "sí", "no")
        return out


def report(labels: pd.DataFrame, net, entered) -> list[dict]:
    """Result of one strategy inside each regime. Fewer than 20 trades says so instead of drawing a conclusion."""
    x, e, out = np.asarray(net, float), np.asarray(entered), []
    for method in labels:
        for name in sorted(set(labels[method])):
            at = (labels[method] == name).to_numpy()
            m = table(x[at], e[at])
            trades = int(m["trades"][0])
            value = lambda k, m=m: None if not np.isfinite(m[k][0]) else float(m[k][0])  # noqa: E731
            verdict = "pocos datos" if trades < 20 else "falla" if m["net"][0] <= 0 else "funciona"
            out.append({"method": method, "regime": name, "days": int(at.sum()), "trades": trades, "net": value("net"),
                        "sharpe": value("sharpe"), "profit_factor": value("profit_factor"),
                        "win_rate": value("win_rate"), "verdict": verdict})  # fmt: skip
    return out
