"""Order-flow edge results: what predicts, for how long, and whether there is time. Reads stored files only; nothing here can send an order."""

from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException

from quant_ai.lab.data import lab_root

router = APIRouter(prefix="/api/orderflow")
COINS = ("BTC", "ETH", "SOL")


def _read(name: str) -> dict | None:
    try:
        return json.loads((lab_root() / "edge" / "results" / f"{name}.json").read_text())
    except FileNotFoundError:
        return None


def _plain(sims: list[dict], name: str) -> dict | None:
    """The same version for every signal (strongest tenth, market order, ten seconds), so nobody picks the prettiest one afterwards."""
    v = next((s for s in sims if (s["signal"], s["cut"], s["hold"], s["mode"]) == (name, 0.9, 10, "taker")), None)
    return v and {k: v["test_real"].get(k) for k in ("trades", "net_usd", "gross_usd", "cost_usd", "profit_factor", "win_rate", "drawdown_usd")}


def _market(d: dict) -> dict:
    sims = d["simulations"]
    rows = [s | {"plain": _plain(sims, s["name"])} for s in d["signals"]]
    return {k: v for k, v in d.items() if k not in ("simulations", "context_cuts")} | {
        "signals": rows, "versions": len(sims),
        "positive_real": sum((s["test_real"]["net"] or -1) > 0 for s in sims), "positive_zero": sum((s["test_0"]["net"] or -1) > 0 for s in sims),
    }  # fmt: skip


def _left(row: dict, delay: float) -> float:
    """Move still ahead when an order arrives after `delay` ms, on a straight line between the measured delays."""
    x, y = row["decay"]["delays"], row["decay"]["left"]
    k = next((i for i, v in enumerate(x) if v >= delay), None)
    if k is None:
        return y[-1]
    return y[k] if k == 0 else y[k - 1] + (y[k] - y[k - 1]) * (delay - x[k - 1]) / (x[k] - x[k - 1])


def _headline(d: dict, tick_usd: float, n=4) -> list[dict]:
    """The strongest signals that predict and repeated on the reserve, in dollars per contract."""
    delay, out = d["latency"]["realistic_ms"], []
    held = lambda s: s["first_pass"] and any(r["ok"] for r in d["reserve"]["signals"].get(s["name"], []))  # noqa: E731
    cost = [s["test_real"]["cost_usd"] for s in d["simulations"] if s["mode"] == "taker" and (s["test_real"]["trades"] or 0) >= 30]
    for s in sorted((s for s in d["signals"] if s["available"] and held(s)), key=lambda s: -abs(s["horizons"][s["best"]]["t"]))[:n]:
        h = s["horizons"][s["best"]]
        out.append({"name": s["name"], "label": s["label"], "hit": max(h["hit"], 1 - h["hit"]), "best_key": s["best_key"], "half_life_ms": s["half_life_ms"], "decay": s["decay"], "decay_end": s["decay_end"],
                    "move_usd": s["decay"]["left"][0] * tick_usd, "arrive_usd": _left(s, delay) * tick_usd, "cost_usd": sorted(cost)[len(cost) // 2]})  # fmt: skip
    return out


def _coin(d: dict) -> dict:
    """Prediction only, a few numbers per signal: these recordings cannot approve anything."""
    rows = [{"name": s["name"], "explains_r2": s["explains_r2"], "first_pass": s["first_pass"], "half_life_ms": s["half_life_ms"], **s["horizons"][s["best"]]} for s in d["signals"] if s["available"]]
    return {"signals": rows, "minutes": d["blocks"] * 5, "test": d["test"], "written": d["written"]}


@router.get("/overview")
def overview():
    """Everything the page needs. A market that has not been measured is null, never filled in."""
    nq = _read("nq")
    if nq is None:
        raise HTTPException(409, "el estudio todavía no terminó")
    qqq = _read("qqq")
    coins = {c: _coin(d) for c in COINS if (d := _read(f"coin-{c}"))}
    return {"nq": _market(nq) | {"headline": _headline(nq, 5.0)}, "qqq": qqq and _market(qqq), "coins": coins, "latency": _read("latency"), "latency_final": _read("latency-final")}
