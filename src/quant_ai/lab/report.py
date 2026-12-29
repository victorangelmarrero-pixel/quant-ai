"""Plain-language report built only from stored results. No number is written by hand."""

from __future__ import annotations

NAMES = {"REJECTED": "Rechazada", "INCONCLUSIVE": "Inconclusa", "PAPER_TRADING_ELIGIBLE": "Apta para dinero ficticio",
         "ARCHIVED": "Archivada", "GENERATED": "Creada"}  # fmt: skip


def money(v) -> str:
    return "sin dato" if v is None else f"-${-v:,.0f}" if v < 0 else f"${v:,.0f}"


def num(v, digits=2) -> str:
    return "sin dato" if v is None else f"{v:,.{digits}f}"


def pct(v, digits=0) -> str:
    return "sin dato" if v is None else f"{100 * v:.{digits}f}%"


def config_text(q: dict) -> str:
    return ", ".join(f"{k} {v}" for k, v in q.items())


def _period(label, m) -> str:
    return (f"| {label} | {m['start']} a {m['end']} | {money(m['net'])} | {num(m['profit_factor'])} | {num(m['sharpe'])} | "
            f"{money(m['max_drawdown'])} | {m['trades']:,} | {pct(m['positive_years'])} | {pct(m['cost_to_gross'])} |")  # fmt: skip


def experiment(store, row) -> str:
    eid, load = row["id"], lambda n: store.load(row["id"], n)
    out = [f"## {row['spec'].get('title') or row['name']}", "", f"`{eid}` · datos {row['dataset']} · {NAMES.get(row['status'], row['status'])}"
           + (f" · robustez {row['score']:.0f} de 100" if row["score"] is not None else ""), ""]  # fmt: skip
    search = load("búsqueda")
    if search is None:
        return "\n".join([*out, "Todavía no tiene resultados.", ""])
    out.append(f"Probó {row['completed']:,} configuraciones válidas de {row['possible']:,} posibles entre {search['start']} y "
               f"{search['end']}. Ganaron {pct(search['profitable'], 1)} después de costos.")  # fmt: skip
    if row["reasons"]:
        out += ["", "**Por qué:**", *[f"- {r}" for r in row["reasons"]]]
    chosen, reports = load("candidate"), load("informes")
    if chosen and reports:
        out += ["", f"**Configuración elegida ({chosen['index']:,}):** {config_text(chosen['config'])}.", "",
                "| Período | Fechas | Neto | Profit factor | Sharpe | Caída máxima | Operaciones | Años positivos | Costo / bruto |",
                "|---|---|---|---|---|---|---|---|---|", _period("Búsqueda", reports["development"]["metrics"]),
                _period("Después, sin tocar", reports["validation"]["metrics"])]  # fmt: skip
        final = load("reserva")
        if final:
            out.append(_period("Reserva", final["report"]["metrics"]))
        if "reference" in reports:
            r = reports["reference"]
            out += [_period("Configuración original, búsqueda", r["development"]["metrics"]),
                    _period("Configuración original, después", r["validation"]["metrics"])]  # fmt: skip
    s, w, c = load("estadística"), load("walk_forward"), load("comparación")
    if s:
        d = s.get("deflated_sharpe")
        out += ["", f"- PBO {pct(s['pbo']['pbo'], 1)} en {s['pbo']['combinations']:,} combinaciones. "
                    f"Reality Check p = {num(s['reality_check']['p_value'], 4)}."
                    + (f" DSR {num(d['dsr'], 4)}." if d else "")]  # fmt: skip
    if w:
        m = w["main"]
        out.append(
            f"- Walk-forward: {money(m['net'])} en {len(m['windows'])} pasos, {pct(m['profitable_steps'])} con ganancia."
        )
    if c:
        out.append(f"- Puesto de la elegida: {c['candidate_rank_before']:,} en la búsqueda y {c['candidate_rank_after']:,} después. "
                   f"De las 100 mejores, {pct(c['top100_profitable_after'])} siguió ganando.")  # fmt: skip
    mc = load("monte_carlo")
    if mc:
        b = mc["scenarios"]["bloques"]
        out.append(f"- Monte Carlo, un año: pérdida en {pct(b['p_loss'])} de los casos y caída mayor al límite en "
                   f"{pct(b['p_drawdown_over_limit'])}.")  # fmt: skip
    a = load("cuentas")
    if a and "candidato" in a:
        mode = next(iter(k for k in a["candidato"] if k not in ("config",)))
        mode = row["spec"]["accounts"].get("mode", mode)
        for name, seg in a["candidato"][mode]["segments"].items():
            out.append(
                f"- Cuentas simuladas ({name}): {seg['passed']} aprobadas, {seg['failed']} falladas, {seg['pending']} pendientes."
            )
    if reports and reports.get("example"):
        t = reports["example"]
        out += ["", f"**Ejemplo real:** {t['date']} {t['side']}, entrada {t['entry_time']} a {t['entry']:,.2f}, salida {t['exit_time']} "
                    f"({t['reason']}) a {t['exit']:,.2f}, neto {money(t['net'])}. Posiciones superpuestas: {reports['overlaps']}."]  # fmt: skip
    return "\n".join([*out, ""])


def render(store, rows) -> str:
    totals = store.totals()
    head = ["# Strategy Lab: informe", "",
            f"{totals['experiments']} experimentos, {totals['unique']:,} configuraciones distintas completadas "
            f"({totals['attempted']:,} intentos contando repeticiones). Solo investigación: ninguna estrategia opera sola.", ""]  # fmt: skip
    log = store.holdout_log()
    tail = ["## Reserva", "", *([f"- {r['at']}: {r['experiment']}, {r['start']} a {r['end']}. Vista antes: {r['seen_before']}" for r in log]
                                or ["No se ha abierto ninguna vez."]), ""]  # fmt: skip
    return "\n".join([*head, *(experiment(store, r) for r in rows), *tail])
