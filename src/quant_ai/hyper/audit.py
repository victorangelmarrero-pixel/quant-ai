"""Independent accounting. It reads raw fills and funding flows only, and imports nothing from the engine.

Labels such as "won" stored by anybody else are ignored. Prices in the fills already contain slippage, so it is
reported but never subtracted twice.
"""

from __future__ import annotations

import math
from collections import defaultdict

TOLERANCE = 1e-6  # dollars per dollar of initial capital
FLAT = 1e-9
EVEN = 0.005  # a net result under half a cent is breakeven


def rebuild(fills: list[dict], funding: list[dict], *, multiplier: float = 1.0) -> list[dict]:
    """One row per trade: average prices, gross, fees, funding and net, from the executions."""
    groups, flows = defaultdict(list), defaultdict(float)
    for x in fills:
        groups[x["trade"]].append(x)
    for x in funding:
        flows[x["trade"]] += x["amount"]
    unknown = set(flows) - set(groups)
    if unknown:
        raise ValueError(f"funding sin operación: {sorted(unknown)[:3]}")
    out = []
    for name, rows in groups.items():
        rows = sorted(rows, key=lambda x: (x["time"], not x["opening"]))
        side = rows[0]["way"]
        inside = [x for x in rows if x["way"] == side]
        outside = [x for x in rows if x["way"] == -side]
        bought, sold = sum(x["quantity"] for x in inside), sum(x["quantity"] for x in outside)
        size = 0.0
        for x in rows:
            size += x["quantity"] if x["way"] == side else -x["quantity"]
            if size < -FLAT * max(bought, 1):
                raise ValueError(f"{name}: se cerró más de lo abierto")
        entry = sum(x["quantity"] * x["price"] for x in inside) / bought
        leave = sum(x["quantity"] * x["price"] for x in outside) / sold if sold else None
        gross = (leave - entry) * side * sold * multiplier if sold else 0.0
        fees = sum(x["fee"] for x in rows)
        open_quantity = bought - sold if bought - sold > FLAT * bought else 0.0
        out.append({
            "trade": name, "coin": rows[0]["coin"], "side": side, "opened": rows[0]["time"],
            "closed": None if open_quantity else rows[-1]["time"], "quantity": bought, "open_quantity": open_quantity,
            "entry": entry, "exit": leave, "gross": gross, "fees": fees, "funding": flows.get(name, 0.0),
            "slippage": sum(x.get("slip_cost", 0.0) for x in rows), "net": gross - fees + flows.get(name, 0.0),
            "exit_kind": rows[-1].get("kind") if not open_quantity else "abierta", "fills": len(rows),
        })  # fmt: skip
    return sorted(out, key=lambda t: (t["opened"], t["trade"]))


def statistics(trades: list[dict]) -> dict:
    done = [t for t in trades if not t["open_quantity"]]
    net = [t["net"] for t in done]
    wins, losses = [x for x in net if x > EVEN], [x for x in net if x < -EVEN]
    up, down = math.fsum(wins), -math.fsum(losses)
    ideal = math.fsum(t["gross"] + t["slippage"] for t in done)
    spent = math.fsum(t["fees"] + t["slippage"] for t in done)
    return {
        "trades": len(done), "wins": len(wins), "losses": len(losses), "breakeven": len(net) - len(wins) - len(losses),
        "win_rate": len(wins) / len(done) if done else None, "gross_profit": up, "gross_loss": down,
        "net": math.fsum(net), "fees": math.fsum(t["fees"] for t in done), "slippage": math.fsum(t["slippage"] for t in done),
        "funding": math.fsum(t["funding"] for t in done), "profit_factor": up / down if down else None,
        "average_win": up / len(wins) if wins else None, "average_loss": down / len(losses) if losses else None,
        "expectancy": math.fsum(net) / len(done) if done else None, "before_costs": ideal,
        "cost_to_gross": spent / ideal if ideal > 0 else None,
    }  # fmt: skip


def overlaps(trades: list[dict], most: int) -> list[str]:
    """Two positions in one coin at once, or more positions than allowed."""
    problems, events = [], []
    by_coin = defaultdict(list)
    for t in trades:
        by_coin[t["coin"]].append(t)
        events += [(t["opened"], 1), (t["closed"] or math.inf, -1)]
    for coin, rows in by_coin.items():
        for a, b in zip(rows, rows[1:], strict=False):
            if (a["closed"] or math.inf) > b["opened"]:
                problems.append(f"{coin}: {a['trade']} y {b['trade']} se superponen")
    count = 0
    for _, step in sorted(events):  # a close and an open at the same time free the place first
        count += step
        if count > most:
            problems.append(f"más de {most} posiciones a la vez")
            break
    return problems


def audit(*, capital: float, fills: list[dict], funding: list[dict], marks: dict[str, float], final_equity: float,
          positions: list[dict] | None = None, reported: dict | None = None, external=0.0, max_positions=3) -> dict:  # fmt: skip
    """Reconcile: capital + realised + unrealised + external flows = final equity. Every mismatch is listed."""
    problems = []
    seen = set()
    for x in fills:
        if not (x["quantity"] > 0 and x["price"] > 0 and math.isfinite(x["price"] * x["quantity"]) and math.isfinite(x["fee"])):
            problems.append(f"ejecución inválida en {x['trade']}")
        if (key := x.get("id")) is not None:
            if key in seen:
                problems.append(f"ejecución repetida: {key}")
            seen.add(key)
    trades = rebuild(fills, funding)
    stats = statistics(trades)
    # Realised is every dollar already booked: closed parts, all fees and all funding, open trades included.
    realised = math.fsum(t["net"] for t in trades)
    unrealised = 0.0
    for t in trades:
        if t["open_quantity"]:
            if t["coin"] not in marks:
                problems.append(f"falta el precio de cierre de {t['coin']}")
                continue
            unrealised += (marks[t["coin"]] - t["entry"]) * t["side"] * t["open_quantity"]
    rebuilt = capital + realised + unrealised + external
    if abs(rebuilt - final_equity) > TOLERANCE * capital:
        problems.append(f"el capital final no cuadra: reconstruido {rebuilt:.4f}, reportado {final_equity:.4f}")
    if positions is not None:
        mine = {t["trade"]: t["open_quantity"] for t in trades if t["open_quantity"]}
        theirs = {q["trade"]: q["quantity"] for q in positions}
        if set(mine) != set(theirs) or any(abs(mine[k] - theirs[k]) > FLAT * max(mine[k], 1) for k in mine):
            problems.append("las posiciones abiertas no coinciden con las ejecuciones")
    for k, v in (reported or {}).items():
        if stats.get(k) is None or abs(stats[k] - v) > 1e-6 * max(abs(v), 1):
            problems.append(f"{k}: reportado {v}, reconstruido {stats.get(k)}")
    problems += overlaps(trades, max_positions)
    return {"verified": not problems, "problems": problems, "trades": trades, "statistics": stats, "realised": realised,
            "unrealised": unrealised, "rebuilt_equity": rebuilt, "final_equity": final_equity,
            "difference": rebuilt - final_equity}  # fmt: skip
