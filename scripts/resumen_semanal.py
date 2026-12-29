"""Resumen semanal de los bots en papel, en JSON compacto. Solo lee: no escribe nada ni toca un bot.

Lo que falta o no se puede leer sale como "desconocido", nunca como cero. "Semana" = últimos 7 días, por hora
de cierre de la operación. Lo abierto va aparte: capital anotado - capital inicial - neto cerrado.
Correr con .venv/bin/python scripts/resumen_semanal.py
"""

import json
import re
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PAPER = REPO / "data/paper"
NASDAQ = REPO.parent / "nasdaq-vivo"
NA = "desconocido"
WEEK = timedelta(days=7)
MAX_LAG = timedelta(hours=2, minutes=10)  # los mismos límites que scripts/vigia.py
MAX_HEARTBEAT = timedelta(minutes=15)


def load(path, problems):
    try:
        return json.loads(path.read_bytes())
    except FileNotFoundError:
        problems.append(f"falta {path.name}")
    except (OSError, ValueError):
        problems.append(f"no se pudo leer {path.name}")
    return None


def when(text):
    moment = datetime.fromisoformat(text)
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def short(moment):
    return moment.astimezone(UTC).strftime("%Y-%m-%d %H:%MZ")


def normal(account):
    """La misma forma para los dos formatos de cuenta: (inicial, capital, abiertas, operaciones)."""
    if "closed_trades" in account:  # phase7
        trades = [
            (when(t["opened_at"]), when(t["closed_at"]), t["symbol"], t["gross_pnl_usd"], t["net_pnl_usd"])
            for t in account["closed_trades"]
        ]
        equity = account["equity_history"][-1]["equity"]
    else:  # shadow_log
        trades = [
            (when(t["entry_at"]), when(t["exit_at"]), t["symbol"], t["gross"], t["net"])
            for t in account["trades"]
        ]
        equity = account["summary"]["final_equity"]
    return account["initial_usd"], equity, len(account["positions"]), trades


def overlaps(trades):
    last = {}
    count = 0
    for opened, closed, symbol, *_ in sorted(trades):
        count += symbol in last and opened < last[symbol]
        last[symbol] = max(closed, last.get(symbol, closed))
    return count


def totals(accounts, now):
    rows = [normal(a) for a in accounts]
    trades = [t for row in rows for t in row[3]]
    week = [t for t in trades if t[1] >= now - WEEK]
    net = sum(t[4] for t in trades)
    gross = sum(t[3] for t in trades)
    opened = sum(row[2] for row in rows)
    result = {
        "cerradas": len(trades),
        "bruto": round(gross, 2),
        "costos": round(net - gross, 2),
        "neto": round(net, 2),
        "abiertas": opened,
        "neto_abiertas": round(sum(row[1] - row[0] for row in rows) - net, 2) if opened else None,
        "semana": {"cerradas": len(week), "neto": round(sum(t[4] for t in week), 2)},
    }
    return result, sum(overlaps(row[3]) for row in rows)


def log_problems(folder, now):
    """Avisos y errores de los registros en los últimos 7 días, agrupados."""
    found, last = Counter(), {}
    paths = [*folder.glob("logs/*.log"), *folder.glob("launchd.log")]
    if not paths:
        return ["falta el registro del programa"]
    for path in paths:
        try:
            lines = path.read_text(errors="replace").splitlines()
            changed = datetime.fromtimestamp(path.stat().st_mtime, UTC)
        except OSError:
            found[f"no se pudo leer {path.name}"] += 1
            continue
        for line in lines:
            match = re.match(r"(\d{4}-\d\d-\d\dT\S+) (WARNING|ERROR|CRITICAL) (.*)", line)
            if match and when(match[1]) >= now - WEEK:
                text = re.sub(r" for \d{4}-\S+", "", match[3])[:110]
                found[text] += 1
                last[text] = short(when(match[1]))
            elif not match and re.search(r"Error|Traceback|Exception", line) and changed >= now - WEEK:
                found[f"{path.name}: {line.strip()[:110]}"] += 1  # sin hora propia
    return [
        f"{n}x {text}" + (f" (última {last[text]})" if text in last else "")
        for text, n in found.most_common(5)
    ]


def crypto(folder, name, days, beats, now):
    root, problems = PAPER / folder, []
    schedule, health, state = (
        load(root / f, problems) for f in ("schedule.json", "health.json", "state.json")
    )
    out = {"bot": name, "inicio": NA, "fin": NA, "ultimo_proceso": NA, "ultimo_latido": NA}
    if schedule and "start" in schedule:
        start = when(schedule["start"])
        out |= {"inicio": short(start), "fin": short(start + timedelta(days=days))}
    if health:
        if health.get("status") not in ("healthy", "waiting", "complete"):
            problems.append(
                f"estado: {health.get('status', NA)} {str(health.get('reason', ''))[:100]}".strip()
            )
        if "heartbeat" in health:
            beat = when(health["heartbeat"])
            out["ultimo_latido"] = short(beat)
            if beats and now - beat > MAX_HEARTBEAT and health.get("status") != "complete":
                problems.append("parado: sin latido reciente")
        if health.get("late_hours"):
            problems.append(f"{health['late_hours']} horas procesadas tarde desde el inicio")
    if state and "as_of" in state:
        as_of = when(state["as_of"])
        out["ultimo_proceso"] = short(as_of)
        if now - as_of > MAX_LAG and (health or {}).get("status") != "complete":
            problems.append("atrasado")
    accounts = state.get("portfolios") if state else None
    try:
        out["resultado"] = NA
        if accounts:
            out |= split(folder, accounts, problems, now)
        else:
            problems.append("sin cuentas en state.json")
    except (KeyError, IndexError, TypeError, ValueError) as error:
        problems.append(f"no se pudo calcular el resultado: {type(error).__name__} {error}")
    out["problemas"] = problems + log_problems(root, now)
    return out


def split(folder, accounts, problems, now):
    """Qué cuentas se suman en cada prueba."""
    extra = {}
    if folder == "crypto-trend-week":  # T4 es la prueba; las otras tres son para comparar
        others = [a for a in accounts if a["account_id"] != "T4"]
        accounts = [a for a in accounts if a["account_id"] == "T4"]
        if not accounts:
            raise KeyError("T4")
        extra["comparacion_neto"] = {a["account_id"]: totals([a], now)[0]["neto"] for a in others}
    elif folder.startswith("phase7"):
        extra = {
            "cuentas": len(accounts),
            "cuentas_que_operaron": sum(bool(a["closed_trades"] or a["positions"]) for a in accounts),
        }
        expected = {"phase7-multi": 65, "phase7-1500": 13}[folder]
        if len(accounts) != expected:
            problems.append(f"hay {len(accounts)} cuentas, se esperaban {expected}")
        if folder == "phase7-1500":
            ranked = sorted(
                ((totals([a], now)[0], a["strategy"]) for a in accounts), key=lambda r: r[0]["neto"]
            )
            for key, (row, strategy) in (("mejor", ranked[-1]), ("peor", ranked[0])):
                extra[key] = {"version": strategy, "cerradas": row["cerradas"], "neto": row["neto"]}
            extra["versiones_sin_operar"] = sum(r[0]["cerradas"] == 0 for r in ranked)
    if halted := sum(bool(a.get("halted", a.get("summary", {}).get("halted"))) for a in accounts):
        problems.append(f"{halted} cuentas detenidas por el límite de pérdida")
    result, crossed = totals(accounts, now)
    if crossed:
        problems.append(f"{crossed} operaciones superpuestas en la misma cuenta y moneda")
    return {"resultado": result} | extra


def nasdaq(now):
    problems, data = [], NASDAQ / "datos"
    out = {
        "bot": "Nasdaq zona de ruido",
        "inicio": NA,
        "fin": "sin fecha en sus archivos",
        "ultimo_proceso": NA,
        "resultado": NA,
    }
    switch = load(NASDAQ / "encendido.json", problems)
    started = None
    if switch and "desde" in switch:
        out["inicio"] = switch["desde"]
        started = now.date().isoformat() >= switch["desde"]
    if (data / "DETENIDO.txt").exists():
        try:
            problems.append("DETENIDO: " + (data / "DETENIDO.txt").read_text()[:200].strip())
        except OSError:
            problems.append("DETENIDO (no se pudo leer el motivo)")
    try:  # el programa abre este archivo cada vez que launchd lo llama
        out["ultimo_arranque"] = short(datetime.fromtimestamp((data / "candado").stat().st_mtime, UTC))
    except OSError:
        out["ultimo_arranque"] = NA
    if not (data / "estado.json").exists() and started is False:
        out["resultado"] = "todavía no empieza"
    elif state := load(data / "estado.json", problems):
        try:
            done = state["operaciones"]
            week = [t for t in done if when(t["salida"]) >= now - WEEK]
            out["ultimo_proceso"] = short(when(state["actualizado"]))
            # Llenado real de Paper, con el diferencial. No anota otros costos ni el precio de lo abierto.
            out["resultado"] = {
                "cerradas": len(done),
                "neto": round(sum(t["resultado"] for t in done), 2),
                "abiertas": int(state["posicion"] is not None),
                "neto_abiertas": NA if state["posicion"] else None,
                "semana": {"cerradas": len(week), "neto": round(sum(t["resultado"] for t in week), 2)},
            }
        except (KeyError, TypeError, ValueError) as error:
            problems.append(f"no se pudo leer estado.json: {type(error).__name__} {error}")
    try:
        rows = [
            json.loads(line) for line in (data / "registro.jsonl").read_text().splitlines() if line.strip()
        ]
        usual = ("entrada", "salida")
        odd = Counter(r["que"][:110] for r in rows if when(r["hora"]) >= now - WEEK and r["que"] not in usual)
        problems += [f"{n}x {text}" for text, n in odd.most_common(5)]
    except FileNotFoundError:
        if started:
            problems.append("falta registro.jsonl")
    except (OSError, ValueError, KeyError):
        problems.append("no se pudo leer registro.jsonl")
    try:
        if (NASDAQ / "launchd.log").stat().st_size:
            problems.append(
                "launchd.log tiene texto: "
                + (NASDAQ / "launchd.log").read_text(errors="replace").strip()[-150:]
            )
    except OSError:
        problems.append("falta launchd.log")
    return out | {"problemas": problems}


def main():
    now = datetime.now(UTC)
    bots = [
        crypto("phase7-multi", "Prueba de 28 días", 28, True, now),
        crypto("phase7-1500", "Prueba de $1,500", 28, True, now),
        crypto("crypto-trend-week", "Promedio de 200 días", 180, False, now),
        crypto("crypto-calm-breakout", "Calma y ruptura", 180, False, now),
        nasdaq(now),
    ]
    print(json.dumps({"generado": short(now), "bots": bots}, ensure_ascii=False, separators=(",", ":")))


if __name__ == "__main__":
    main()
