"""One label per signal, decided by the written order and always with its reason. Nothing is promoted for looking good."""

from __future__ import annotations

LABELS = {
    "VALIDATED EXECUTABLE EDGE": "Ventaja comprobada",
    "PREDICTIVE BUT TOO FAST TO EXECUTE": "Muy rápida para nosotros",
    "EXPLANATORY ONLY": "Solo explica",
    "CONTEXT DEPENDENT": "Depende del momento",
    "INSUFFICIENT DATA": "Faltan datos",
    "STATISTICALLY INSIGNIFICANT": "Sin evidencia",
    "OVERFITTED": "Sobreajustada",
    "DECAYING EDGE": "Se está gastando",
    "NEGATIVE AFTER COSTS": "No cubre los costos",
    "REJECTED": "Rechazada",
}
EXPLAINS = 0.05
DAYS_TO_VALIDATE, DAYS_TO_SEE_DECAY = 60, 30


def label(row: dict, reserve: dict | None, sims: list[dict], luck: dict, days: int, *, trend: dict | None = None) -> tuple[str, str]:
    """(label, reason in plain Spanish). `reserve` maps signal to its results on the reserve; None when the market has no reserve."""
    if not row["available"] or not any(h["enough"] for h in row["horizons"]):
        return "INSUFFICIENT DATA", f"Este mercado no trae el dato que necesita ({row['needs']})."
    confirmed = row["first_pass"] and (reserve is None or any(r["ok"] for r in reserve.get(row["name"], [])))
    explained = row.get("explains_r2")
    if not confirmed:
        if row["first_pass"]:
            return "OVERFITTED", "Predijo el día de prueba y no lo repitió en el día de reserva."
        contexts = [c for c in (row.get("contexts_confirmed") or [])]
        if contexts:
            return "CONTEXT DEPENDENT", f"Solo predice en: {', '.join(contexts)}."
        if explained is not None and explained >= EXPLAINS:
            return "EXPLANATORY ONLY", f"Explica {explained:.0%} del movimiento que ya pasó, pero no anticipa el siguiente."
        early = any(h["enough"] and abs(h["t_design"]) > 4 for h in row["horizons"])
        if early:
            return "OVERFITTED", "Se veía fuerte en los días de diseño y no aguantó los de prueba."
        return "STATISTICALLY INSIGNIFICANT", "No se distingue del azar."
    mine = [s for s in sims if s["signal"] == row["name"]]
    net = lambda s, k: (s.get(k) or {}).get("net") or float("-inf")  # noqa: E731
    now = [s for s in mine if net(s, "test_real") > 0 and s["test_real"]["t"] > 2 and s["test_real"]["cost"] < s["test_real"]["gross"] / 2]
    # Winning on the test day is not enough where a reserve exists: the same version has to win there too.
    held = now if reserve is None else [s for s in now if net(s, "reserve_real") > 0 and s["reserve_real"]["t"] > 2]
    if now and not held:
        return "REJECTED", "Alguna versión ganó el día de prueba, pero no lo repitió en el día de reserva."
    if now:
        if days >= DAYS_TO_VALIDATE and luck["pbo"] < 0.05 and luck["deflated_sharpe"] >= 0.95 and all(net(s, "reserve_real") > 0 for s in now):
            if trend and days >= DAYS_TO_SEE_DECAY and trend.get("falling"):
                return "DECAYING EDGE", "Gana, pero cada vez menos."
            return "VALIDATED EXECUTABLE EDGE", "Gana después de costos con nuestro retraso, y lo repitió."
        return "INSUFFICIENT DATA", f"Ganó en la prueba, pero {days} días no bastan para confiar."
    if any(net(s, "test_0") > 0 and s["test_0"]["t"] > 2 for s in mine if s["mode"] == "taker"):
        return "PREDICTIVE BUT TOO FAST TO EXECUTE", "Ganaría si la orden llegara al instante. Con nuestro retraso ya no."
    return "NEGATIVE AFTER COSTS", "Predice algo, pero ninguna versión ganó con claridad después de costos, ni llegando al instante."


def deteriorating(daily: list[tuple[str, float]], windows=(7, 30, 90)) -> dict:
    """Strength by day against the previous stretch of the same length. A window without twice its days stays unavailable."""
    v = [x for _, x in sorted(daily)]
    out = {"days": len(v), "windows": {}, "falling": False}
    for w in windows:
        if len(v) < 2 * w:
            out["windows"][str(w)] = None
            continue
        now, before = sum(v[-w:]) / w, sum(v[-2 * w : -w]) / w
        spread = (sum((x - before) ** 2 for x in v[-2 * w : -w]) / (w - 1)) ** 0.5 / w**0.5
        falling = abs(now) < abs(before) and abs(now - before) > 2 * spread
        out["windows"][str(w)] = {"now": now, "before": before, "falling": falling}
        out["falling"] |= falling
    return out
