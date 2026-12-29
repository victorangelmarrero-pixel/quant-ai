"""Frictions that depend on the account or the moment, applied trade by trade to a finalist.

The grid already includes commission, spread, base slippage, gaps, ticks and early closes. This adds what the grid
cannot know: size against volume, rejected orders, borrowing, funding and margin. Everything here is an assumption
and is returned next to the unadjusted result.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np


@dataclass(frozen=True)
class Friction:
    participation: float = 0.05  # most of a bar's volume that one order may take
    impact_coefficient: float = 0.5  # square-root impact, in units of the bar's own range
    reject_probability: float = 0.01
    borrow_yearly: float = 0.0  # short selling, on traded value
    funding_daily: float = 0.0  # perpetual futures, on traded value
    margin_rate: float = 0.10  # initial margin as a share of traded value
    maintenance_rate: float = 0.08
    capital: float = 50_000.0
    halted_dates: tuple[str, ...] = ()
    seed: int = 0


def adjust(
    trades: list[dict], f: Friction, *, multiplier=1.0, volume=None, spread_range=None, integer=False
) -> dict:
    """`volume` and `spread_range` are the entry bar's volume and high-low range per trade, when known.

    Without volume, impact and partial fills are not calculated and the result says so.
    """
    rng = np.random.default_rng(f.seed)
    balance, out = f.capital, []
    count = dict.fromkeys(
        ("rechazadas", "detenidas", "parciales", "sin_volumen", "sin_margen", "liquidadas"), 0
    )
    totals = dict.fromkeys(("impacto", "préstamo", "financiamiento"), 0.0)
    for k, t in enumerate(trades):
        reject = (
            rng.random() < f.reject_probability
        )  # drawn for every trade so other settings do not move the dice
        if t["date"] in f.halted_dates:
            count["detenidas"] += 1
            continue
        if reject:
            count["rechazadas"] += 1
            continue
        filled, impact = 1.0, 0.0
        if volume is not None:
            room = f.participation * float(volume[k])
            size = min(t["quantity"], np.floor(room + 1e-9) if integer else room)
            if size <= 0:
                count["sin_volumen"] += 1
                continue
            filled = size / t["quantity"]
            count["parciales"] += filled < 1 - 1e-12
            share = size / max(float(volume[k]), 1e-9)
            impact = 2 * f.impact_coefficient * float(spread_range[k]) * np.sqrt(share) * size * multiplier
        value = t["entry"] * t["quantity"] * filled * multiplier
        if value * f.margin_rate > balance:
            count["sin_margen"] += 1
            continue
        nights = int((np.datetime64(t.get("exit_date", t["date"])) - np.datetime64(t["date"])).astype(int))
        borrow = value * f.borrow_yearly * nights / 365 if t["side"] == "corto" else 0.0
        funding = value * f.funding_daily * nights
        net = t["net"] * filled - impact - borrow - funding
        if balance + net < value * f.maintenance_rate:
            count["liquidadas"] += 1
        balance += net
        totals["impacto"] += impact
        totals["préstamo"] += borrow
        totals["financiamiento"] += funding
        out.append(net)
        if balance <= 0:
            break
    return {"base_net": float(sum(t["net"] for t in trades)), "adjusted_net": float(sum(out)), "trades": len(trades),
            "executed": len(out), "counts": {k: int(v) for k, v in count.items()}, "costs": totals,
            "final_balance": float(balance), "assumptions": asdict(f),
            "volume": "por vela" if volume is not None else "no disponible: impacto y ejecución parcial no calculados"}  # fmt: skip
