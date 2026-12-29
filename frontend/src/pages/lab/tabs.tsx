/* eslint-disable @typescript-eslint/no-explicit-any */
import { useState } from "react";
import { post } from "../../api";
import { ConfigDetail, Landscape, PERIOD, Picker, TopConfigs } from "./Landscape";
import { BLUE, Bars, Card, Chart, Curves, DIVERGING, Facts, GRAY, GREEN, NAMES, Need, ORANGE, RUN, STATUS, Table, int, label, money, num, pct, show, text, tone, useResult } from "./parts";

export type Ctx = { o: any; id: string | null; exp: any; params: Record<string, any[]>; setId: (id: string) => void; reload: () => void; config: number | null; setConfig: (i: number | null) => void };
const Pass = ({ ok }: { ok: boolean }) => <span className={ok ? "gain" : "loss"}>{ok ? "✓ pasa" : "✕ no pasa"}</span>;
const when = (t: string) => (t ? new Date(t).toLocaleString("es", { dateStyle: "medium", timeStyle: "short" }) : "");
const NoExp = () => <section className="card"><p className="empty">Todavía no hay experimentos. Ponlo en marcha desde Optimizador.</p></section>;

export function Data({ o }: Ctx) {
  return <>{o.datasets.map((d: any) => (
    <Card key={d.name} title={d.name} note={d.source} right={<span className="tag">{d.synthetic ? "Inventado para pruebas" : "Precios reales"}</span>}>
      <Facts items={[["Instrumento", d.symbol], ["Desde", d.start], ["Hasta", d.end], ["Días válidos", int(d.sessions)], ["Días excluidos", int(d.report?.sesiones_excluidas?.length ?? 0)], ["Velas dañadas", int(d.report?.velas_invalidas ?? 0)], ["Velas repetidas", int(d.report?.velas_duplicadas ?? 0)], ["Huella", <span style={{ fontSize: 14 }}>{d.fingerprint}</span>]]} />
      {!!d.report?.sesiones_excluidas?.length && <details><summary>Ver los días excluidos y por qué</summary><Table head={["Fecha", "Motivo"]} rows={d.report.sesiones_excluidas.map((x: any) => ({ key: x.fecha, cells: [x.fecha, x.motivo] }))} /></details>}
    </Card>))}
    <Card title="Acceso al período reservado" note="El último tramo de precios se abre una sola vez y solo si una estrategia pasa todo lo anterior. Cada intento queda anotado y no se puede borrar.">
      {o.holdout_log.length ? <Table head={["Cuándo", "Experimento", "Acción"]} rows={o.holdout_log.map((h: any, i: number) => ({ key: i, cells: [h.at ?? h.created, h.experiment ?? h.experiment_id, h.action ?? h.event] }))} /> : <p className="empty">Nadie lo ha abierto.</p>}
    </Card></>;
}

const EXPLAIN: Record<string, string> = {
  "momentum": "Compra lo que viene subiendo.", "reversión": "Compra caídas exageradas esperando que regresen.",
  "medias": "Sigue el cruce de dos promedios.", "ruptura": "Entra cuando el precio supera su máximo reciente.", "contracción": "Espera poca volatilidad y entra al romper.", "régimen": "Cambia según el tipo de mercado.",
  "existentes": "Reglas que Quant AI ya tenía.", "ridge": "Modelo lineal reentrenado solo con el pasado.", "pares": "Compra uno y vende otro cuando se separan.",
};
export function Strategies({ o }: Ctx) {
  return <Card title="Familias de estrategias" note="Todas usan el mismo simulador, los mismos costos y las mismas pruebas.">
    <Table head={["Familia", "Qué hace", "Parámetros", "Posibles", "Válidas"]} rows={Object.entries<any>(o.spaces).map(([k, s]) => ({ key: k, cells: [<b>{NAMES[k]?.[0] ?? label(k)}</b>, NAMES[k]?.[1] ?? EXPLAIN[k] ?? "", Object.keys(s.parameters).map(label).join(", "), int(s.possible), int(s.valid)] }))} />
  </Card>;
}

export function Parameters({ o, exp }: Ctx) {
  const [f, setF] = useState("ORB");
  return <>
    <Card title="Valores que se prueban" right={<Picker name="Familia" value={f} options={Object.keys(o.spaces).map((k) => [k, NAMES[k]?.[0] ?? label(k)])} onChange={setF} />} note={`${int(o.spaces[f].possible)} combinaciones posibles, ${int(o.spaces[f].valid)} válidas.`}>
      <Table head={["Parámetro", "Cuántos", "Valores"]} rows={Object.entries<any>(o.spaces[f].parameters).map(([k, v]) => ({ key: k, cells: [label(k), v.length, v.map(text).join(", ")] }))} />
    </Card>
    {exp && <Card title="Reglas de este experimento" note="Quedaron fijas antes de ver resultados."><details><summary>Ver la ficha completa</summary><pre style={{ overflow: "auto", fontSize: 13 }}>{JSON.stringify(exp.spec, null, 2).replace(/ del video/g, "")}</pre></details></Card>}
  </>;
}

export function Optimizer(c: Ctx) {
  const { o, id, exp, reload, setId } = c;
  const [msg, setMsg] = useState("");
  const [preset, setPreset] = useState(Object.keys(o.presets)[0]);
  const opt = useResult(id, "optimizadores");
  const send = async (path: string, body: any = {}) => {
    const r = await post<any>(path, body);
    setMsg(r.ok ? "" : String(r.data?.detail ?? "No se pudo hacer"));
    if (r.ok && r.data?.id) setId(r.data.id);
    reload();
  };
  const act = (a: string) => send(`/api/lab/experiments/${id}/${a}`);
  const st = exp?.run_state;
  return <>
    <Card title="Correr un experimento" right={<span className="tag">{o.running ? "El motor está trabajando" : "El motor está libre"}</span>} note="Usa poca prioridad y descansa entre el minuto 58 y el 5 de cada hora para no estorbar a los bots.">
      <div className="row"><Picker name="Experimento" value={preset} options={Object.entries<string>(o.presets)} onChange={setPreset} /><button className="btn2 main" onClick={() => send("/api/lab/queue", { preset })}>Poner en marcha</button></div>
      {exp && <><div className="row"><h3>{exp.title}</h3><span className="tag">{RUN[st] ?? st}</span></div>
        <div className="bar" role="progressbar" aria-valuenow={Math.round((exp.progress ?? 0) * 100)}><i style={{ width: `${(exp.progress ?? 0) * 100}%` }} /></div>
        <Facts items={[["Posibles", int(exp.possible)], ["Intentadas", int(exp.attempted)], ["Únicas completas", int(exp.completed)], ["Cobertura", pct(exp.completed / exp.possible, 1)], ["Tiempo", `${num(exp.seconds, 1)} s`], ["Memoria máxima", `${int(exp.peak_mb)} MB`], ["Semilla", String(exp.seed)], ["Etapa", exp.stage ?? "sin dato"]]} />
        <div className="row">
          <button className="btn2" disabled={!["running", "queued"].includes(st)} onClick={() => act("pause")}>Pausar</button>
          <button className="btn2" disabled={!["paused", "failed"].includes(st)} onClick={() => act("resume")}>Seguir</button>
          <button className="btn2" disabled={!["running", "queued", "paused"].includes(st)} onClick={() => confirm("¿Cancelar este experimento? Lo ya calculado se conserva.") && act("cancel")}>Cancelar</button>
          <button className="btn2" disabled={["running", "queued"].includes(st)} onClick={() => act("rerun")}>Repetir como nuevo</button>
        </div></>}
      {msg && <p className="attention" role="alert">{msg}</p>}
    </Card>
    {id && exp?.completed > 0 && <Landscape key={id} id={id} parameters={c.params} onPick={c.setConfig} />}
    {id && c.config != null && <ConfigDetail id={id} index={c.config} onClose={() => c.setConfig(null)} />}
    {id && <Need of={opt} what="comparación de buscadores">{(d) => <Genetic d={d} onPick={c.setConfig} />}</Need>}
  </>;
}

function Genetic({ d, onPick }: { d: any; onPick: (i: number) => void }) {
  const h = d.genetic.history;
  const [g, setG] = useState(h.length - 1);
  const gen = h[Math.min(g, h.length - 1)];
  const line = (k: string, name: string, color: string) => ({ type: "scatter", mode: "lines", name, x: h.map((x: any) => x.generation), y: h.map((x: any) => x[k]), line: { color, width: 2 }, hovertemplate: "%{y:.3f}" });
  return <>
    <Card title="Algoritmo genético, generación por generación" note={`Paró por: ${d.genetic.stopped}. ${int(d.genetic.unique)} configuraciones distintas en ${int(d.genetic.generations)} generaciones. Quedó por encima del ${pct(d.genetic.percentile, 2)} de todas.`}>
      <Chart data={[line("best", "Mejor", BLUE), line("mean", "Promedio", ORANGE), line("diversity", "Diversidad", GREEN)]} layout={{ hovermode: "x unified", xaxis: { title: { text: "Generación" } }, yaxis: { title: { text: "Aptitud (Sharpe) y diversidad (0 a 1)" } } }} />
      <label>Generación {gen.generation}<input type="range" style={{ width: 320, padding: 0 }} min={0} max={h.length - 1} value={Math.min(g, h.length - 1)} onChange={(e) => setG(+e.target.value)} /></label>
      <Facts items={[["Mejor", num(gen.best)], ["Mejora", pct((gen.improvement_pct ?? 0) / 100, 1)], ["Mutación", pct(gen.mutation_rate)], ["Generaciones sin mejorar", int(gen.stale)], ["Probadas hasta aquí", int(gen.unique)]]} />
      <Table head={["Configuración", "Padres", "Qué mutó", "Aptitud"]} onPick={onPick} rows={gen.family.map((f: any, i: number) => ({ key: f.config ?? i, cells: [int(f.config), f.parents ? f.parents.map(int).join(" y ") : "ninguno", (f.mutated ?? []).map(label).join(", ") || "nada", num(f.fitness, 3)] }))} />
    </Card>
    <div className="two">
      <Card title="Buscadores con el mismo presupuesto" note={`${int(d.evaluations)} pruebas cada uno, repetido con ${d.seeds} semillas. La búsqueda completa ya encontró la mejor real.`}>
        <Table head={["Método", "Parte del óptimo", "Percentil", "Halló la mejor", "Segundos"]} rows={d.methods.map((m: any) => ({ key: m.method, cells: [m.method, pct(m.median_share_of_best), pct(m.median_percentile, 2), `${m.found_best} de ${d.seeds}`, num(m.median_seconds, 3)] }))} />
      </Card>
      <Card title="Frente de Pareto" note={`${d.pareto.size} configuraciones que nadie supera en todo a la vez. NSGA-II halló ${d.pareto.found_by_nsga2}.`}>
        <Chart height={260} onClick={(p) => onPick(p.customdata)} data={[{ type: "scatter", mode: "markers", name: "Pareto", x: d.pareto.front.map((p: any) => -p.values[1]), y: d.pareto.front.map((p: any) => p.values[0]), customdata: d.pareto.front.map((p: any) => p.config), marker: { size: 10, color: BLUE, line: { color: "#1c1c1f", width: 2 } }, hovertemplate: "Caída: $%{x:,.0f}<br>Sharpe: %{y:.2f}<extra></extra>" }]} layout={{ xaxis: { title: { text: "Caída máxima ($)" } }, yaxis: { title: { text: "Sharpe" } } }} />
      </Card>
    </div>
  </>;
}

const PAIRS: string[] = ["net", "profit_factor", "sharpe", "sortino", "calmar", "max_drawdown", "trades", "win_rate", "expectancy", "positive_years", "cost_to_gross", "worst_day", "top5_share", "ambiguous"];
export function Backtest(c: Ctx) {
  const r = useResult(c.id, "informes");
  const [field, setField] = useState("equity");
  if (!c.id) return <NoExp />;
  return <><Need of={r} what="informe de la estrategia elegida">{(d) => {
    const ref = d.reference, cols: [string, any][] = [["Elegida, búsqueda", d.development], ["Elegida, después", d.validation]];
    if (ref) cols.push(["Referencia, búsqueda", ref.development], ["Referencia, después", ref.validation]);
    const curves = cols.map(([n, v], i) => ({ name: n, dates: v.dates, y: v[field], color: i % 2 ? ORANGE : BLUE, dash: i > 1 ? "dot" : undefined }));
    return <>
      <Card title="La estrategia elegida contra la referencia" full right={<Picker name="Ver" value={field} options={[["equity", "ganancia acumulada"], ["drawdown", "caída"], ["rolling_sharpe", "Sharpe móvil"]]} onChange={setField} />} note="La línea azul es donde se buscó. La naranja vino después y no influyó en la elección. Cada tramo empieza en cero.">
        <Curves periods={curves} field={field} height={380} />
        <Table head={["Medida", ...cols.map((x) => x[0])]} rows={[...PAIRS.map((k) => ({ key: k, cells: [label(k), ...cols.map(([, v]) => <span className={k === "net" ? tone(v.metrics[k]) : ""}>{show(k, v.metrics[k])}</span>)] })), { key: "exp", cells: ["Días con operación", ...cols.map(([, v]) => pct(v.exposure))] }]} />
      </Card>
      <div className="two">{(["development", "validation"] as const).map((k) => <Monthly key={k} title={`Meses: ${PERIOD[k].toLowerCase()}`} monthly={d[k].metrics.monthly} />)}</div>
      <div className="two">{(["development", "validation"] as const).map((k) => <Card key={k} title={`Resultado por operación: ${PERIOD[k].toLowerCase()}`}><Bars hist={d[k].trade_hist} name="Operaciones" x="Dólares" color={k === "development" ? BLUE : ORANGE} /></Card>)}</div>
      {d.example && <Card title="Un ejemplo real" note={`Posiciones superpuestas en ${int(d.trades)} operaciones: ${d.overlaps}.`}><p className="soft">{d.example.date}, {d.example.side}. Entró a {num(d.example.entry)} ({d.example.entry_time}) y salió a {num(d.example.exit)} ({d.example.exit_time}) por {d.example.reason}. Bruto {money(d.example.gross, 2)}, costo {money(d.example.cost, 2)}, <b className={tone(d.example.net)}>neto {money(d.example.net, 2)}</b>.</p></Card>}
    </>;
  }}</Need>
    {c.exp?.completed > 0 && <TopConfigs id={c.id} parameters={Object.keys(c.params)} onPick={c.setConfig} selected={c.config} />}
    {c.config != null && <ConfigDetail id={c.id} index={c.config} onClose={() => c.setConfig(null)} />}
  </>;
}

function Monthly({ title, monthly }: { title: string; monthly: Record<string, number> }) {
  const years = [...new Set(Object.keys(monthly).map((m) => m.slice(0, 4)))].sort();
  const z = years.map((y) => Array.from({ length: 12 }, (_, i) => monthly[`${y}-${String(i + 1).padStart(2, "0")}`] ?? null));
  const top = Math.max(...z.flat().map((v) => Math.abs(v ?? 0)), 1);
  return <Card title={title}><Chart height={Math.max(180, years.length * 34 + 70)} data={[{ type: "heatmap", x: ["Ene", "Feb", "Mar", "Abr", "May", "Jun", "Jul", "Ago", "Sep", "Oct", "Nov", "Dic"], y: years, z, colorscale: DIVERGING, zmin: -top, zmax: top, xgap: 2, ygap: 2, hovertemplate: "%{x} %{y}: $%{z:,.0f}<extra></extra>", colorbar: { thickness: 10, outlinewidth: 0 } }]} layout={{ yaxis: { type: "category", autorange: "reversed" }, margin: { l: 48, r: 8, t: 8, b: 30 } }} /></Card>;
}

export function Stats({ id }: Ctx) {
  const s = useResult(id, "estadística"), k = useResult(id, "criteria"), cmp = useResult(id, "comparación");
  if (!id) return <NoExp />;
  return <>
    <Need of={k} what="veredicto">{(d) => <Card title="Lo que se pidió y lo que salió" right={<span className="tag">{STATUS[d.status] ?? d.status}</span>}><Table head={["Prueba", "Resultado", "Se pedía", "Veredicto"]} rows={d.checks.map((x: any) => ({ key: x.name, cells: [x.name, x.value == null ? "sin dato" : Math.abs(x.value) < 0.001 && x.value !== 0 ? "menos de 0.001" : num(x.value, Math.abs(x.value) >= 100 ? 0 : 3), x.rule, <Pass ok={x.passed} />] }))} /></Card>}</Need>
    <Need of={s} what="pruebas estadísticas">{(d) => { const p = d.pbo, r = d.reality_check, q = d.deflated_sharpe; return <>
      <div className="two">
        <Card title={`Sobreajuste (PBO): ${pct(p.pbo, 1)}`} note={`En ${int(p.combinations)} repartos de los datos, qué tan seguido la ganadora de una mitad quedó por debajo de la mediana en la otra. Se pide menos de 5%.`}>
          <Bars hist={p.logit_hist} name="Repartos" x="Posición en la otra mitad (menos de 0 = sobreajuste)" marks={[{ x: 0, text: "mediana" }]} />
          <Chart height={280} data={[{ type: "scatter", mode: "markers", name: "Repartos", x: p.scatter.in, y: p.scatter.out, marker: { size: 5, color: ORANGE, opacity: 0.45 }, hovertemplate: "Dentro: %{x:.2f}<br>Fuera: %{y:.2f}<extra></extra>" }]} layout={{ xaxis: { title: { text: "Sharpe donde se eligió" } }, yaxis: { title: { text: "Sharpe en la otra mitad" } } }} />
        </Card>
        <Card title={`¿Suerte por probar tantas? p = ${num(r.p_value, 3)}`} note={`Prueba de White con ${int(r.replications)} mundos sin ventaja. Las barras muestran lo que ganaría la mejor por pura suerte. Se pide p menor de 0.05.`}>
          <Bars hist={r.null_hist} name="Mundos sin ventaja" x="Ganancia de la mejor ($)" marks={[{ x: r.observed_total, text: "la real" }]} />
          <Facts items={[["Bloques de 5 días", num(d.reality_check_5?.p_value, 3)], ["Bloques de 10", num(r.p_value, 3)], ["Bloques de 20", num(d.reality_check_20?.p_value, 3)], ["Configuraciones", int(r.strategies)]]} />
        </Card>
      </div>
      <Card title="Sharpe corregido por intentos (DSR)" note={`Se cuentan también ${int(q.prior_trials)} ideas anteriores del proyecto. Se pide 95% o más.`}>
        <Facts items={[["Sharpe medido", num(q.sharpe)], ["Prob. de ser mayor que cero", pct(q.psr_zero, 1)], ["Asimetría", num(q.skew)], ["Colas", num(q.kurtosis)], ["Días", int(q.days)], ["Días mínimos necesarios", q.min_track_record_days == null ? "no alcanza con ninguno" : int(q.min_track_record_days)]]} />
        <Table head={["Cómo se cuentan los intentos", "Intentos", "Sharpe que da la suerte", "Probabilidad de ventaja real"]} rows={Object.entries<any>(q.sensitivity).map(([n, v]) => ({ key: n, cells: [label(n) + (n === q.primary ? " (la que decide)" : ""), int(v.trials), num(v.threshold), pct(v.dsr, 1)] }))} />
      </Card></>; }}</Need>
    <Need of={cmp} what="comparación entre tramos">{(d) => <Degradation d={d} />}</Need>
  </>;
}

function Degradation({ d }: { d: any }) {
  return <Card title="¿Las mejores siguieron siendo las mejores?" full note={`La elegida pasó del puesto ${int(d.candidate_rank_before)} al ${int(d.candidate_rank_after)}. Ganaban ${pct(d.profitable_before)} de todas antes y ${pct(d.profitable_after)} después.`}>
    <div className="two">
      <Chart data={[{ type: "scatter", mode: "markers", name: "Configuraciones", x: d.scatter.before, y: d.scatter.after, marker: { size: 5, color: BLUE, opacity: 0.45 }, hovertemplate: "Antes: %{x:.2f}<br>Después: %{y:.2f}<extra></extra>" }]} layout={{ xaxis: { title: { text: "Sharpe en la búsqueda" } }, yaxis: { title: { text: "Sharpe después" } } }} />
      <Chart data={[{ type: "scatter", mode: "lines+markers", name: "En la búsqueda", x: d.deciles.map((x: any) => x.group), y: d.deciles.map((x: any) => x.before), line: { color: BLUE, width: 2 }, marker: { size: 8 }, hovertemplate: "%{y:.2f}" }, { type: "scatter", mode: "lines+markers", name: "Después", x: d.deciles.map((x: any) => x.group), y: d.deciles.map((x: any) => x.after), line: { color: ORANGE, width: 2 }, marker: { size: 8 }, hovertemplate: "%{y:.2f}" }]} layout={{ hovermode: "x unified", xaxis: { title: { text: "Grupo (1 = las mejores en la búsqueda)" }, dtick: 1 }, yaxis: { title: { text: "Sharpe promedio" } } }} />
    </div>
    <Facts items={[["Relación entre puestos", num(d.rank_correlation)], ["De las 100 mejores, ganaron después", pct(d.top100_profitable_after)], ["Mediana después", money(d.median_net_after), tone(d.median_net_after)], ["La mejor después", money(d.best_net_after)]]} />
  </Card>;
}

export function WalkForward({ id }: Ctx) {
  const w = useResult(id, "walk_forward");
  if (!id) return <NoExp />;
  return <Need of={w} what="walk-forward">{(d) => <>
    <Card title="Elegir con el pasado y operar el futuro, paso a paso" note={`Elige con ${d.main.train_months} meses, prueba los ${d.main.test_months} siguientes y avanza ${d.main.step_months}. La línea suma solo meses que la elección no vio.`}>
      <Chart data={[d.main, d.other].map((m: any, i) => ({ type: "scatter", mode: "lines", name: m.mode === "móvil" ? "Ventana móvil" : m.mode === "creciente" ? "Ventana creciente" : m.mode, x: m.windows.map((x: any) => x.test[0]), y: m.equity, line: { color: i ? ORANGE : BLUE, width: 2 }, hovertemplate: "$%{y:,.0f}" }))} layout={{ hovermode: "x unified", yaxis: { title: { text: "Ganancia acumulada ($)" } } }} />
      <Table head={["Modo", "Neto", "Pasos con ganancia", "Sharpe al elegir", "Sharpe al operar", "Eficiencia", "Cambios"]} rows={[d.main, d.other].map((m: any) => ({ key: m.mode, cells: [m.mode, <span className={tone(m.net)}>{money(m.net)}</span>, pct(m.profitable_steps), num(m.mean_in_sharpe), num(m.mean_out_sharpe), pct(m.efficiency), int(m.changes)] }))} />
    </Card>
    <Card title="Sharpe al elegir y al operar"><Chart data={[["in_sharpe", "Al elegir", BLUE], ["out_sharpe", "Al operar", ORANGE]].map(([k, n, color]) => ({ type: "scatter", mode: "lines", name: n, x: d.main.windows.map((x: any) => x.test[0]), y: d.main.windows.map((x: any) => x[k]), line: { color, width: 2 }, hovertemplate: "%{y:.2f}" }))} layout={{ hovermode: "x unified" }} /></Card>
    <Card title="Validación cruzada con separación" note={`Se deja ${d.purged_cv.embargo_months} mes de separación. Neto fuera: ${money(d.purged_cv.net)}; ${pct(d.purged_cv.profitable_folds)} de las partes ganaron.`}>
      <Table head={["Parte probada", "Configuración", "Sharpe al elegir", "Sharpe fuera", "Neto"]} rows={d.purged_cv.folds.map((f: any, i: number) => ({ key: i, cells: [f.test.join(" a "), int(f.config), num(f.train_sharpe), num(f.test_sharpe), <span className={tone(f.test_net)}>{money(f.test_net)}</span>] }))} />
    </Card></>}</Need>;
}

export function MonteCarlo({ id }: Ctx) {
  const m = useResult(id, "monte_carlo");
  if (!id) return <NoExp />;
  return <Need of={m} what="Monte Carlo">{(d) => { const b = d.scenarios.bloques, x = b.bands.day; const edge = (k: string, extra = {}) => ({ type: "scatter", mode: "lines", x, y: b.bands[k], line: { width: 0, color: BLUE }, hoverinfo: "skip", showlegend: false, ...extra }); return <>
    <Card title={`${int(b.simulations)} años posibles`} full note="Mezcla bloques de días reales de la búsqueda. La franja oscura contiene la mitad de los casos y la clara, el 90%.">
      <Chart height={380} data={[...b.paths.map((p: number[]) => ({ type: "scatter", mode: "lines", x, y: p, line: { width: 1, color: "rgba(255,255,255,0.13)" }, hoverinfo: "skip", showlegend: false })), edge("p5"), edge("p95", { fill: "tonexty", fillcolor: "rgba(57,135,229,0.16)" }), edge("p25"), edge("p75", { fill: "tonexty", fillcolor: "rgba(57,135,229,0.3)" }), { type: "scatter", mode: "lines", name: "Mediana", x, y: b.bands.p50, line: { color: "#fff", width: 2 }, hovertemplate: "Día %{x}: $%{y:,.0f}<extra></extra>" }]} layout={{ xaxis: { title: { text: "Días de operación" } }, yaxis: { title: { text: "Ganancia ($)" } } }} />
      <Facts items={[["Probabilidad de perder", pct(b.p_loss, 1)], ["De quebrar", pct(b.p_ruin, 1)], ["De pasar el límite de caída", pct(b.p_drawdown_over_limit, 1)], ["De llegar a la meta", pct(b.p_target, 1)], ["Peor 5% del año", money(b.p05), tone(b.p05)], ["Mediana", money(b.median), tone(b.median)], ["Mejor 5%", money(b.p95), tone(b.p95)], ["Capital para caída del 95%", money(b.capital_needed_p95)]]} />
    </Card>
    <div className="two"><Card title="Cómo termina el año"><Bars hist={b.final_hist} name="Años" x="Ganancia ($)" marks={[{ x: 0, text: "cero" }]} /></Card><Card title="La peor caída del año"><Bars hist={b.drawdown_hist} name="Años" x="Caída ($)" color={ORANGE} /></Card></div>
    <Card title="Qué pasa si algo sale peor"><Table head={["Escenario", "Qué cambia", "Perder", "Quebrar", "Caída 95%", "Mediana"]} rows={Object.entries<any>(d.scenarios).map(([k, v]) => ({ key: k, cells: [k, v.note, pct(v.p_loss, 1), pct(v.p_ruin, 1), money(v.drawdown_p95), <span className={tone(v.median)}>{money(v.median)}</span>] }))} /></Card></>; }}</Need>;
}

export function Robustness({ id, setConfig }: Ctx) {
  const r = useResult(id, "robustez"), f = useResult(id, "fricciones"), q = useResult(id, "otro_instrumento");
  if (!id) return <NoExp />;
  return <><Need of={r} what="pruebas de robustez">{(d) => <>
    <Card title={`Configuraciones vecinas: ${d.neighbours.region ?? "sin dato"}`} note={`${pct(d.neighbours.profitable)} de las ${d.neighbours.count} vecinas inmediatas ganan. Su Sharpe mediano es ${pct(d.neighbours.median_to_own)} del de la elegida.`}>
      <Table onPick={setConfig} head={["N.º", ...Object.keys(d.neighbours.items[0] ?? {}).filter((k) => k !== "config").map(label)]} rows={d.neighbours_wide.items.map((x: any) => ({ key: x.config, cells: [int(x.config), ...Object.entries(x).filter(([k]) => k !== "config").map(([k, v]) => show(k, v))] }))} />
    </Card>
    <div className="two">
      <Card title="Costos y retrasos"><Table head={["Caso", "Neto", "Sharpe", "Profit factor"]} rows={d.stress.map((x: any) => ({ key: x.case, cells: [x.case, <span className={tone(x.net)}>{money(x.net)}</span>, num(x.sharpe), num(x.profit_factor)] }))} /></Card>
      <Card title="Sin sus mejores operaciones"><Table head={["Se quitan", "Neto", "Sharpe"]} rows={d.without_winners.map((x: any) => ({ key: x.removed, cells: [x.removed, <span className={tone(x.net)}>{money(x.net)}</span>, num(x.sharpe)] }))} /></Card>
      <Card title="Año por año"><Chart height={260} data={[{ type: "bar", name: "Neto", x: d.periods.years.map((y: any) => y.year), y: d.periods.years.map((y: any) => y.net), marker: { color: d.periods.years.map((y: any) => (y.net < 0 ? "#6b5be0" : "#e8871e")) }, hovertemplate: "%{x}: $%{y:,.0f}<extra></extra>" }]} layout={{ xaxis: { type: "category" }, bargap: 0.35 }} /></Card>
      <Card title="Moviendo un parámetro"><Table head={["Parámetro", "Cambio", "Valor", "Neto", "Sharpe"]} rows={d.perturbations.map((x: any, i: number) => ({ key: i, cells: [label(x.parameter), typeof x.change === "number" ? pct(x.change) : String(x.change ?? ""), String(x.value), <span className={tone(x.net)}>{money(x.net)}</span>, num(x.sharpe)] }))} /></Card>
    </div>
    {!!d.instruments.length && <Card title="La misma regla en otros instrumentos"><Table head={["Instrumento", "Neto", "Sharpe", "Profit factor", "Operaciones"]} rows={d.instruments.map((x: any) => ({ key: x.instrument, cells: [x.instrument, <span className={tone(x.net)}>{money(x.net)}</span>, num(x.sharpe), num(x.profit_factor), int(x.trades)] }))} /></Card>}</>}</Need>
    {f.data && <Card title="Con fricciones del mercado" note="Añade rechazos, llenados parciales e impacto. Son supuestos, no datos de tu cuenta."><Table head={["Tramo", "Neto normal", "Neto con fricciones", "Ejecutadas"]} rows={(["development", "validation"] as const).map((k) => ({ key: k, cells: [PERIOD[k], money(f.data[k].base_net), money(f.data[k].adjusted_net), `${int(f.data[k].executed)} de ${int(f.data[k].trades)}`] }))} /></Card>}
    {q.data && <Card title={`Comprobación en ${q.data.dataset}`} note="Es otro instrumento. Sirve para comparar y no decide."><Table head={["Tramo", "Neto", "Sharpe", "Profit factor", "Operaciones"]} rows={(["development", "validation"] as const).map((k) => ({ key: k, cells: [PERIOD[k], money(q.data[k].net), num(q.data[k].sharpe), num(q.data[k].profit_factor), int(q.data[k].trades)] }))} /></Card>}
  </>;
}

export function Regimes({ id }: Ctx) {
  const r = useResult(id, "regímenes");
  const [when, setWhen] = useState<"development" | "validation">("development");
  if (!id) return <NoExp />;
  return <Need of={r} what="análisis por tipo de mercado">{(d) => <>
    <Card title="Dónde funciona y dónde no" right={<Picker name="Tramo" value={when} options={[["development", PERIOD.development], ["validation", PERIOD.validation]]} onChange={(v) => setWhen(v as any)} />} note={`Los límites se fijaron con el tramo de búsqueda. Funciona en ${pct(d.working_share)} de los tipos con 20 operaciones o más.`}>
      <Table head={["Forma de clasificar", "Mercado", "Días", "Operaciones", "Neto", "Sharpe", "Aciertos", "Veredicto"]} rows={d[when].map((x: any, i: number) => ({ key: i, cells: [label(x.method), label(String(x.regime)), int(x.days), int(x.trades), <span className={tone(x.net)}>{money(x.net)}</span>, num(x.sharpe), pct(x.win_rate), x.verdict] }))} />
    </Card>
    <Card title="Cambios de comportamiento detectados" note="Fechas en las que cambió la volatilidad del mercado."><p className="soft">{d.change_points.join(" · ") || "ninguno"}</p></Card></>}</Need>;
}

export function Rankings({ o, id, setId }: Ctx) {
  const s = useResult(id, "score");
  const rows = [...o.experiments].sort((a, b) => (b.score ?? -1) - (a.score ?? -1));
  return <>
    <Card title="Estrategias por robustez" note="La nota no aprueba a nadie: una estrategia con buena nota sigue rechazada si falla una prueba obligatoria.">
      <Table head={["Experimento", "Robustez", "Estado", "Configuraciones", "Por qué"]} selected={id} onPick={setId} rows={rows.map((e: any) => ({ key: e.id, cells: [e.title + (/-r\d+$/.test(e.id) ? ` (corrida ${e.id.match(/\d+$/)[0]})` : ""), e.score == null ? "sin nota" : num(e.score, 1), <span className="tag">{STATUS[e.status] ?? e.status}</span>, int(e.completed), (e.reasons ?? []).join("; ") || "sin objeciones"] }))} />
    </Card>
    {s.data && <Card title={`De dónde sale la nota: ${num(s.data.total, 1)} de 100`} note={s.data.note}><Table head={["Parte", "Puntos", "Peso", "Cómo se calcula"]} rows={s.data.components.map((x: any) => ({ key: x.component, cells: [label(x.component), x.missing ? "sin dato" : num(x.points, 1), int(x.weight), x.how] }))} /></Card>}
  </>;
}

export function Accounts({ id, o }: Ctx) {
  const r = useResult(id, "cuentas");
  const [mode, setMode] = useState("sigue en vivo");
  const [target, setTarget] = useState("3000");
  const [loss, setLoss] = useState("2000");
  const [mine, setMine] = useState<any>(null);
  if (!id) return <NoExp />;
  return <Need of={r} what="cuentas simuladas (solo aplican a estrategias de un minuto)">{(d) => {
    const rows = ["candidato", "referencia"].filter((w) => d[w]?.[mode]).flatMap((w) => Object.entries<any>(d[w][mode].segments).map(([seg, v]) => ({ w, seg, v })));
    const go = async () => {
      const chosen = o.experiments.find((e: any) => e.id === id)?.candidate;
      const res = await post<any>(`/api/lab/experiments/${id}/accounts/simulate`, { config: typeof chosen === "object" ? chosen?.index : chosen, rules: { mode, target: +target, max_loss: +loss } });
      setMine(res.ok ? res.data : { error: res.data?.detail ?? "No se pudo simular" });
    };
    const list = (segments: any, prefix = "") => Object.entries<any>(segments).map(([seg, v]) => ({ key: prefix + seg, cells: [seg, int(v.passed), int(v.failed), int(v.pending), pct(v.pass_rate_all), v.median_sessions_to_pass == null ? "ninguna" : int(v.median_sessions_to_pass), `${v.independent.passed} de ${v.independent.total}`] }));
    const head = ["Tramo", "Aprobadas", "Falladas", "Pendientes", "Aprobadas del total", "Días hasta aprobar", "Sin compartir días"];
    return <>
      <Card title="Una cuenta nueva cada mes" right={<Picker name="Límite de pérdida" value={mode} options={o.account_modes.map((m: string) => [m, m])} onChange={setMode} />} note="Cuenta de $50,000, meta de $3,000, pérdida máxima de $2,000 y 1 contrato MNQ. Son reglas de ejemplo, no de una empresa real. Las cuentas comparten días: la última columna cuenta solo las independientes.">
        {["candidato", "referencia"].map((w) => { const seg = Object.fromEntries(rows.filter((x) => x.w === w).map((x) => [x.seg, x.v])); return <div key={w} style={{ display: "grid", gap: 8 }}><h3>{w === "candidato" ? "Estrategia elegida" : "Configuración original"}</h3><Table head={head} rows={list(seg)} /></div>; })}
      </Card>
      <Card title="Probar otras reglas" note="Es exploración: no cambia ningún veredicto.">
        <div className="row"><label>Meta ($)<input inputMode="numeric" value={target} onChange={(e) => setTarget(e.target.value)} /></label><label>Pérdida máxima ($)<input inputMode="numeric" value={loss} onChange={(e) => setLoss(e.target.value)} /></label><button className="btn2 main" onClick={go}>Simular</button></div>
        {mine?.error ? <p className="attention" role="alert">{String(mine.error)}</p> : mine && <Table head={head} rows={list(mine.segments)} />}
      </Card></>;
  }}</Need>;
}

export function Paper({ o }: Ctx) {
  const ready = o.experiments.filter((e: any) => ["PAPER_TRADING_ELIGIBLE", "PAPER_TRADING"].includes(e.status));
  return <Card title="Listas para dinero ficticio" note="Aquí solo llega lo que pasó todas las pruebas y también el período reservado. Nada se activa solo y este laboratorio no puede enviar órdenes.">
    {ready.length ? <Table head={["Experimento", "Robustez"]} rows={ready.map((e: any) => ({ key: e.id, cells: [e.title, num(e.score, 1)] }))} /> : <p className="empty">Ninguna estrategia del laboratorio se lo ha ganado todavía. Los bots que ya operan con dinero ficticio siguen aparte, en Live.</p>}
  </Card>;
}

export function History(c: Ctx) {
  const { o, id, setId, exp } = c;
  const [text, setText] = useState("");
  const [status, setStatus] = useState("");
  const rows = o.experiments.filter((e: any) => (!status || e.status === status) && `${e.id} ${e.title} ${e.dataset}`.toLowerCase().includes(text.toLowerCase()));
  return <>
    <Card title="Todos los experimentos" note={`${int(o.totals.unique)} configuraciones distintas probadas en total, contando las que perdieron.`}>
      <div className="row"><label>Buscar<input value={text} onChange={(e) => setText(e.target.value)} /></label><Picker name="Estado" value={status} options={[["", "todos"], ...[...new Set<string>(o.experiments.map((e: any) => e.status))].map((s) => [s, STATUS[s] ?? s] as [string, string])]} onChange={setStatus} /></div>
      <Table head={["Experimento", "Datos", "Estado", "Probadas", "Robustez", "Creado", "Segundos"]} selected={id} onPick={setId} rows={rows.map((e: any) => ({ key: e.id, cells: [<>{e.title}<br /><span className="faint">{e.id}</span></>, e.dataset, <span className="tag">{STATUS[e.status] ?? e.status}</span>, int(e.completed), num(e.score, 1), when(e.created), num(e.seconds, 0)] }))} />
    </Card>
    {exp && <Card title={exp.title} right={["csv", "json", "parquet"].map((k) => <a key={k} className="btn2" href={`/api/lab/experiments/${id}/export/${k}`} download>Exportar {k.toUpperCase()}</a>)}>
      <Facts items={[["Versión del código", <span style={{ fontSize: 14 }}>{exp.code_version}</span>], ["Huella de los datos", <span style={{ fontSize: 14 }}>{exp.fingerprint}</span>], ["Semilla", String(exp.seed)], ["Viene de", exp.parent ?? "es original"]]} />
      <Table head={["Cuándo", "Qué pasó"]} rows={(exp.events ?? []).map((e: any, i: number) => ({ key: i, cells: [when(e.at), e.message] }))} />
    </Card>}
  </>;
}
export { GRAY };
