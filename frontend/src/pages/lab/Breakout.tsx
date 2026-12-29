/* eslint-disable @typescript-eslint/no-explicit-any */
import { ReactNode, useEffect, useMemo, useRef, useState } from "react";
import { post } from "../../api";
import { Edge, Figure, IconSwap, Morph, Ring, Switch } from "../../components/motion";
import { useFetch } from "../../components/ui";
import "../../live.css";
import { arc, useThumb } from "../../motion";
import "./simple.css";
import "./breakout.css";
import { BLUE, Chart, GRAY, int, money, num, pct, tone } from "./parts";

/** Crypto Breakout Lab. The essentials are on screen; everything else waits under "Ver detalles". */
const API = "/api/breakout";
const signed = (v?: number | null, d = 0) => (v == null ? "sin dato" : `${v > 0 ? "+" : ""}${money(v, d)}`);
const share = (v?: number | null, d = 0) => (v == null ? "sin dato" : `${v > 0 ? "+" : ""}${pct(v, d)}`);
const day = (ms?: number | null) => (ms == null ? "" : new Date(ms).toLocaleDateString("es-PR", { day: "numeric", month: "short", year: "numeric" }));
const when = (ms?: number | null) => (ms == null ? "" : new Date(ms).toLocaleString("es-PR", { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" }));
const month = (k: string) => new Date(`${k}-15T12:00:00`).toLocaleDateString("es-PR", { month: "short", year: "2-digit" });
const price = (v?: number | null) => (v == null ? "sin dato" : `$${v.toLocaleString("en-US", { maximumSignificantDigits: 5 })}`);
const way = (s: number) => (s > 0 ? "Compra" : "Venta en corto");

function Panel({ id, title, aside, children }: { id: string; title: string; aside?: ReactNode; children: ReactNode }) {
  return <section className="glass" id={id}><Edge /><header><h2>{title}</h2>{aside}</header>{children}</section>;
}

function Grid({ head, rows }: { head: string[]; rows: ReactNode[][] }) {
  return (
    <div className="grid-scroll" tabIndex={0}>
      <table className="cells">
        <thead><tr>{head.map((h, i) => <th key={i} scope="col">{h}</th>)}</tr></thead>
        <tbody>{rows.map((r, i) => <tr key={i}>{r.map((c, j) => (j ? <td key={j} className="fig">{c}</td> : <th key={j} scope="row">{c}</th>))}</tr>)}</tbody>
      </table>
    </div>
  );
}

function Figures({ items }: { items: [string, ReactNode, string?][] }) {
  return <dl className="figures">{items.map(([k, v, c]) => <div key={k}><dt>{k}</dt><dd className={`fig ${c ?? ""}`}>{typeof v === "string" && /^[-+$\d.,%]+$/.test(v) ? <Figure>{v}</Figure> : v}</dd></div>)}</dl>;
}

const Amount = ({ v }: { v?: number | null }) => <span className={tone(v)}>{signed(v)}</span>;

function Curve({ days, equity, btc, until }: { days: string[]; equity: number[]; btc: number[]; until?: number }) {
  const n = until ?? days.length;
  const data = useMemo(() => [
    { type: "scatter", mode: "lines", name: "Bitcoin sin vender", x: days.slice(0, n), y: btc.slice(0, n), line: { color: GRAY, width: 2 }, hovertemplate: "Bitcoin $%{y:,.0f}<extra></extra>" },
    { type: "scatter", mode: "lines", name: "El bot", x: days.slice(0, n), y: equity.slice(0, n), line: { color: BLUE, width: 3 }, hovertemplate: "Bot $%{y:,.0f}<extra></extra>" },
  ], [days, equity, btc, n]);
  const layout = useMemo(() => {
    const all = [...equity, ...btc], low = Math.min(...all), high = Math.max(...all), room = (high - low) * 0.05;
    return { hovermode: "x unified", margin: { l: 64, r: 16, t: 34, b: 40 }, yaxis: { tickformat: "$,.0f", range: [low - room, high + room] }, xaxis: { type: "date", range: [days[0], days[days.length - 1]] } };
  }, [days, equity, btc]);
  return <Chart height={340} data={data} layout={layout} />;
}

function Results({ o }: { o: any }) {
  const say = ["Años para comparar versiones.", "Se abrió una sola vez, al final.", "El mismo año que midió el bot original."];
  return (
    <Panel id="resultado" title="Resultado">
      <p className="soft">Empieza con $10,000, arriesga 1% en cada operación y ya paga comisiones, deslizamiento y funding, que es lo que se cobra por mantener la posición.</p>
      <div className="strategies">{o.periods.map((p: any, i: number) => (
        <div className="strategy" key={p.name}>
          <span className="who"><b>{p.name}</b><small>{say[i]}</small></span>
          <span><small>El bot</small><span className={`fig ${tone(p.net)}`}>{signed(p.net)}</span></span>
          <span><small>Bitcoin</small><span className={`fig ${tone(p.bitcoin)}`}>{signed(p.bitcoin * 10_000)}</span></span>
          <span className="soft">{int(p.trades)} operaciones, acertó {Math.round(p.win_rate * 100)} de cada 100. Su peor caída fue de {pct(p.max_drawdown)}.</span>
        </div>))}
      </div>
    </Panel>
  );
}

const LAST: Record<string, (v: any) => ReactNode> = { final: (v) => money(v), return: (v) => share(v), bitcoin: (v) => share(v), win_rate: (v) => pct(v), max_drawdown: (v) => pct(v), max_drawdown_dollars: (v) => money(v), top_5: (v) => money(v), other_trades: (v) => money(v), largest_win: (v) => money(v) };

function Year({ o }: { o: any }) {
  const r = useFetch<any>(`${API}/result/replay-b`).data;
  const rows = o.video.rows.filter((x: any) => ["return", "trades", "win_rate", "max_drawdown", "longest_losing"].includes(x.key));
  return (
    <Panel id="ano" title="Último año: el bot original y el nuestro">
      <p className="soft">Su autor dice que el bot original ganó 25%. El nuestro perdió {pct(-o.periods[2].return)} en las mismas fechas. No es una copia exacta, porque no publicó sus fórmulas ni todas sus monedas.</p>
      {r ? <Curve days={r.days} equity={r.equity} btc={r.btc} /> : <p className="empty" style={{ height: 340 }} data-busy>Cargando</p>}
      <Grid head={["", "Original", "Nuestro"]} rows={rows.map((x: any) => [x.name, (LAST[x.key] ?? int)(x.video), (LAST[x.key] ?? int)(x.b)])} />
    </Panel>
  );
}

const TREND: Record<string, string> = { "1": "subiendo", "-1": "bajando", "0": "sin rumbo claro" };
const ALLOWED: Record<string, string> = { "1": "Solo busca compras.", "-1": "Solo busca ventas en corto.", "0": "Por eso no entra en nada nuevo." };

function Market() {
  const [tick, setTick] = useState(0);
  const f = useFetch<any>(`${API}/account?n=${tick}`, 15_000), d = f.data;
  const [error, setError] = useState("");
  // A button keeps turning until the program itself reports the new state.
  const seen = `${d?.running} ${d?.paused}`;
  const [waiting, setWaiting] = useState<{ action: string; seen: string } | null>(null);
  useEffect(() => {
    if (!waiting) return;
    if (waiting.seen !== seen) return setWaiting(null);
    const id = setTimeout(() => setWaiting(null), 30_000);
    return () => clearTimeout(id);
  }, [waiting, seen]);
  const send = async (action: string) => {
    setWaiting({ action, seen });
    const r = await post(`${API}/account`, { action }).catch(() => ({ ok: false, data: null as any }));
    setError(r.ok ? "" : r.data?.detail ?? "No se pudo.");
    if (!r.ok) setWaiting(null);
    setTimeout(() => setTick((x) => x + 1), 1500);
  };
  if (!d) return <Panel id="ahora" title="Mercado ahora"><p className="empty" data-busy={!f.error}>{f.error ? "No se pudo cargar." : "Cargando"}</p></Panel>;
  const b = d.market.btc, a = d.account;
  const buttons = !d.running ? [] : [["cambiar", d.paused ? "seguir" : "pausar", d.paused ? "Seguir" : "Pausar"], ["detener", "detener", "Detener"]];
  return (
    <Panel id="ahora" title={d.started ? "Prueba en vivo" : "Mercado"} aside={<div className="row">{buttons.map(([key, action, l]) => <button className="act" key={key} aria-busy={waiting?.action === action} onClick={() => send(action)}><Ring state={waiting?.action === action ? "busy" : "idle"} /><Morph>{l}</Morph></button>)}</div>}>
      {error && <p className="note attention" role="alert">{error}</p>}
      <p className="soft"><b>Bitcoin está {TREND[b.direction]}</b>{b.since ? ` desde el ${day(b.since)}` : ""}. {ALLOWED[b.direction]} Datos hasta el {when(d.market.bar + 4 * 3_600_000)}</p>
      {a && <>
        <Figures items={[["Dinero ahora", money(a.equity, 2)], ["Ganancia", signed(a.equity - a.start_equity, 2), tone(a.equity - a.start_equity)], ["Posiciones", `${Object.keys(a.positions).length} de 3`], ["Límite diario", a.locked ? "Activado: no entra hoy" : "Libre"]]} />
        {a.blocked && <p className="note attention">No abre nada nuevo: {a.blocked}.</p>}
        {!d.running && <p className="note">El programa está detenido.</p>}
        {Object.keys(a.positions).length > 0 && <Grid head={["Moneda", "Lado", "Entrada", "Ahora", "Stop"]} rows={Object.entries<any>(a.positions).map(([c, q]) => [c, way(q.size), price(q.entry), price(a.prices[c]), price(q.stop)])} />}
      </>}
      <Grid head={["Moneda", "Precio", "Compra si cierra sobre", "Corto si cierra bajo", "Tamaño de la vela", "Funding (8 h)", "Señal"]}
        rows={d.market.coins.map((c: any) => [c.coin, price(c.price), <>{price(c.buy_above)} <small>{share(c.to_buy, 1)}</small></>, <>{price(c.sell_below)} <small>{share(c.to_sell, 1)}</small></>, c.expansion == null ? "sin dato" : `${num(c.expansion, 1)}x`, c.funding_8h == null ? "sin dato" : `${(c.funding_8h * 100).toFixed(3)}%`, c.side ? (c.reason ? `${way(c.side)}, rechazada: ${c.reason}` : way(c.side)) : "Ninguna"])} />
    </Panel>
  );
}

const PRESETS: [string, string, string][] = [["Último año", "2025-12-24", "2026-12-24"], ["Subida de 2020 y 2021", "2020-10-01", "2021-11-10"], ["Caída de 2022", "2021-11-10", "2022-12-31"], ["Mercado lento de 2023", "2023-03-15", "2023-10-15"], ["Todo", "2020-03-01", "2026-12-24"]];

function Try() {
  const [q, setQ] = useState<any>({ mode: "real", start: "2025-12-24", end: "2026-12-24", capital: 10000, funding: true, btc: "A", sides: "both", kind: "tendencias", seed: 0 });
  const [runs, setRuns] = useState<any[]>([]);
  const [state, setState] = useState<{ busy: boolean; error: string; done?: boolean }>({ busy: false, error: "" });
  const periods = useThumb<HTMLDivElement>();
  const panel = useRef<HTMLDivElement>(null);
  const [at, setAt] = useState<number | null>(null);
  const [going, setGoing] = useState(false);
  const set = (k: string, v: any) => setQ((o: any) => ({ ...o, [k]: v }));
  const now = runs[0];
  const run = async () => {
    setState({ busy: true, error: "" });
    const r = await post(`${API}/replay`, { ...q, capital: Number(q.capital) }).catch(() => ({ ok: false, data: { detail: "No hay conexión con el programa de la Mac." } as any }));
    const d = r.data?.detail;
    setState({ busy: false, done: r.ok, error: r.ok ? "" : typeof d === "string" ? d : "Revisa las fechas y la cantidad. La cuenta va de $100 a $1,000,000." });
    if (r.ok) { setRuns((x) => [r.data, ...x].slice(0, 6)); setAt(null); setGoing(false); }
  };
  useEffect(() => {
    if (!state.done) return;
    const id = setTimeout(() => setState((s) => ({ ...s, done: false })), 1800);
    return () => clearTimeout(id);
  }, [state]);
  // Each new result travels to its row in the list.
  useEffect(() => {
    if (runs.length > 1) arc(panel.current?.querySelector(".figures dd"), panel.current?.querySelector(".tries tbody td"), signed(runs[0].summary.net));
  }, [runs]);
  useEffect(() => {
    if (!going || !now) return;
    const step = Math.max(1, Math.round(now.days.length / 150));
    const id = setInterval(() => setAt((x) => {
      const next = (x ?? 0) + step;
      if (next >= now.days.length) { setGoing(false); return null; }
      return next;
    }), 100);
    return () => clearInterval(id);
  }, [going, now]);
  const save = () => {
    const keys = ["coin", "side", "opened", "closed", "entry", "exit", "quantity", "gross", "fees", "funding", "slippage", "net", "exit_kind"];
    const text = [keys.join(","), ...now.trades.map((t: any) => keys.map((k) => (k === "opened" || k === "closed" ? (t[k] ? new Date(t[k]).toISOString() : "") : t[k])).join(","))].join("\n");
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([text], { type: "text/csv" }));
    a.download = "operaciones.csv";
    a.click();
    URL.revokeObjectURL(a.href);
  };
  const title = (r: any) => (r.ask.mode === "real" ? `${r.ask.start} a ${r.ask.end}` : `Precios inventados, ${r.ask.kind}`);
  return (
    <Panel id="probar" title="Prueba otras fechas">
      <div className="choice" role="group" aria-label="Período" ref={periods}>
        <span className="thumb" aria-hidden />
        {PRESETS.map(([l, a, b]) => <button key={l} aria-pressed={q.mode === "real" && q.start === a && q.end === b} onClick={() => setQ({ ...q, mode: "real", start: a, end: b })}>{l}</button>)}
        <button aria-pressed={q.mode === "inventado"} onClick={() => set("mode", "inventado")}>Precios inventados</button>
      </div>
      <form className="ask" data-busy={state.busy} onSubmit={(e) => { e.preventDefault(); run(); }}>
        {q.mode === "real" ? <>
          <label>Desde<input type="date" min="2020-03-01" max="2026-12-10" value={q.start} onChange={(e) => set("start", e.target.value)} /></label>
          <label>Hasta<input type="date" min="2020-03-15" max="2026-12-24" value={q.end} onChange={(e) => set("end", e.target.value)} /></label>
        </> : <>
          <label>Mercado<select value={q.kind} onChange={(e) => set("kind", e.target.value)}><option>tendencias</option><option>sin rumbo</option><option>caída</option></select></label>
          <label>Variante<input type="number" min={0} max={9999} value={q.seed} onChange={(e) => set("seed", Number(e.target.value))} /></label>
        </>}
        <label>Cuenta<input type="number" min={100} step={100} value={q.capital} onChange={(e) => set("capital", e.target.value)} /></label>
        <label>Dirección<select value={q.sides} onChange={(e) => set("sides", e.target.value)}><option value="both">Compras y cortos</option><option value="long">Solo compras</option><option value="short">Solo cortos</option></select></label>
        <label>Filtro de Bitcoin<select value={q.btc} onChange={(e) => set("btc", e.target.value)}><option value="A">Promedios</option><option value="B">Máximos y mínimos</option><option value="C">Fuerza</option><option value="D">4 horas y diario</option><option value="none">Sin filtro</option></select></label>
        <Switch checked={q.funding} onChange={(on) => set("funding", on)}>Cobrar funding</Switch>
        <button className="act" disabled={state.busy}><Ring state={state.busy ? "busy" : state.done ? "done" : "idle"} /><Morph>{state.busy ? "Calculando" : state.done ? "Listo" : "Probar"}</Morph></button>
      </form>
      {state.error && <p className="note attention" role="alert">{state.error}</p>}
      {now && <div className="tried" ref={panel}>
        <Figures items={[["Ganancia", signed(now.summary.net), tone(now.summary.net)], ["Bitcoin", share(now.btc[now.btc.length - 1] / now.ask.capital - 1)], ["Operaciones", int(now.summary.trades)], ["Peor caída", pct(now.summary.max_drawdown)]]} />
        {now.ask.mode !== "real" && <p className="soft">Estos precios no existen. Solo sirven para revisar que el programa funciona.</p>}
        <Curve days={now.days} equity={now.equity} btc={now.btc} until={at ?? undefined} />
        <div className="row">
          <button className="act" onClick={() => { if (!going && at == null) setAt(1); setGoing(!going); }}><IconSwap icons={["play", "pause"]} show={going ? "pause" : "play"} /><Morph>{going ? "Pausar" : at == null ? "Ver día por día" : "Seguir"}</Morph></button>
          {at != null && <button className="act" onClick={() => { setGoing(false); setAt(null); }}>Detener</button>}
          <button className="act" onClick={save}>Descargar operaciones</button>
        </div>
        {runs.length > 1 && <div className="tries"><Grid head={["Tus pruebas", "Ganancia", "Operaciones", "Peor caída"]} rows={runs.map((r) => [`${title(r)}${r.ask.sides === "long" ? ", solo compras" : r.ask.sides === "short" ? ", solo cortos" : ""}${r.ask.btc === "none" ? ", sin filtro" : ""}${r.ask.funding ? "" : ", sin funding"}`, <Amount v={r.summary.net} />, int(r.summary.trades), pct(r.summary.max_drawdown)])} /></div>}
      </div>}
    </Panel>
  );
}

const PERIODS: [string, string][] = [["base-development", "2020 a 2024"], ["validation", "2024 a 2025"], ["replay-b", "Último año"]];
const SPAN: Record<string, string> = { desarrollo: "2020 a 2024", "validación": "2024 a 2025", "replay 365": "Último año", "todo Hyperliquid": "Todo lo que hay de Hyperliquid (2024 a 2026)" };
const SITUATION: Record<string, string> = { "sin la mejor": "Sin la mejor", "sin las 3 mejores": "Sin las 3 mejores", "sin las 5 mejores": "Sin las 5 mejores", "sin las 10 mejores": "Sin las 10 mejores" };

function Winners({ r }: { r: any }) {
  const c = r.concentration, months = Object.entries<number>(r.monthly);
  const bars = (rows: [string, number][]) => [{ type: "bar", x: rows.map((x) => x[0]), y: rows.map((x) => x[1]), marker: { color: rows.map((x) => (x[1] >= 0 ? "#5fd6a2" : "#f59089")) }, hovertemplate: "%{x}: $%{y:,.0f}<extra></extra>" }];
  const layout = { margin: { l: 58, r: 10, t: 10, b: 50 }, yaxis: { tickformat: "$,.0f" }, bargap: 0.3 };
  return <>
    <p className="soft">La mejor operación hizo {money(c.largest_win)} y las 5 mejores juntas {money(c.sums.top_5)}. El resultado total fue {signed(c.net)}{c.shares.top_5 == null ? "." : `, así que las 5 mejores son ${pct(c.shares.top_5)} de la ganancia.`}</p>
    <Grid head={["Si no hubieran pasado", "Restándolas", "Repitiendo todo sin ellas"]} rows={r.counterfactuals.map((x: any) => [SITUATION[x.case] ?? x.case[0].toUpperCase() + x.case.slice(1), <Amount v={x.simple.net} />, <Amount v={x.replayed?.net} />])} />
    <h3>Por moneda</h3><Chart height={230} data={bars(Object.entries<any>(c.by_coin).map(([k, v]) => [k, v.net]))} layout={layout} />
    <h3>Por mes</h3><Chart height={230} data={bars(months.map(([k, v]) => [month(k), v]))} layout={layout} />
    <Grid head={["Dirección", "Ganancia", "Operaciones", "Aciertos", "Funding", "Horas abierta"]} rows={["compras", "cortos"].map((s) => { const x = r.sides[s]; return [s === "compras" ? "Compras" : "Ventas en corto", <Amount v={x.net} />, int(x.wins + x.losses + x.breakeven), pct(x.win_rate), signed(x.funding), int(r.holding_hours[s])]; })} />
  </>;
}

function Losses({ r }: { r: any }) {
  const s = r.summary, f = r.future, h = r.streaks.histogram;
  const chart = useMemo(() => {
    const y = (k: string) => f.bands[k].map((v: number) => v * 100), line = (k: string, extra = {}) => ({ type: "scatter", mode: "lines", x: f.day, y: y(k), line: { width: 0, color: BLUE }, hoverinfo: "skip", showlegend: false, ...extra });
    return [line("5"), line("95", { fill: "tonexty", fillcolor: "rgba(57,135,229,0.3)" }), line("50", { line: { color: "#fff", width: 3 }, hoverinfo: "all", hovertemplate: "Día %{x}: %{y:.0f}%<extra></extra>" })];
  }, [f]);
  return <>
    <Figures items={[["Peor caída", `${pct(s.max_drawdown)} (${money(s.max_drawdown_dollars)})`], ["Pérdidas seguidas, máximo", int(r.streaks.longest_losing)], ["Más días sin recuperar", int(s.longest_underwater_days)], ["Más días sin ganar una", int(r.longest_days_without_win)], ["Peores 7 días", share(s.worst_7_days)], ["Peores 30 días", share(s.worst_30_days)], ["Peores 90 días", share(s.worst_90_days)], ["Límite diario activado", `${r.kills.length} días`]]} />
    <Grid head={["Pérdidas seguidas", ...Object.keys(r.streak_odds.odds)]} rows={[["Probabilidad en 80 operaciones", ...Object.values<number>(r.streak_odds.odds).map((v) => pct(v))]]} />
    <Grid head={["Rachas que hubo", ...Object.keys(h)]} rows={[["Veces", ...Object.values<number>(h).map((v) => int(v))]]} />
    <h3>Un año posible, mezclando los días de este período</h3>
    <Chart height={260} data={chart} layout={{ margin: { l: 58, r: 10, t: 10, b: 44 }, xaxis: { title: { text: "Día" } }, yaxis: { ticksuffix: "%" } }} />
    <p className="soft">La franja azul reúne 9 de cada 10 años imaginados. {Math.round(f.p_loss * 100)} de cada 100 terminan perdiendo y en {Math.round(f.p_drawdown_over_30 * 100)} de cada 100 la caída pasa de 30%.</p>
    {Object.entries<any>(r.when_losing).map(([k, g]) => <Grid key={k} head={[k[0].toUpperCase() + k.slice(1), "Operaciones", "Pierde", "Ganancia"]} rows={Object.entries<any>(g).map(([n, v]) => [n[0].toUpperCase() + n.slice(1), int(v.trades), pct(v.loss_rate), <Amount v={v.net} />])} />)}
  </>;
}

function Missed({ r }: { r: any }) {
  if (!r.missed) return null;
  return <>
    <Grid head={["Moneda", "Sin vender", "El bot", "Tendencias grandes", "Atrapó", "Rupturas", "Aceptó"]} rows={Object.entries<any>(r.missed.coins).map(([c, x]) => [c, share(x.buy_hold), <Amount v={x.strategy_net} />, int(x.trends), int(x.caught), int(x.breakouts), int(x.accepted)])} />
    <p className="soft">Qué habría pasado con cada señal por separado. "R" es lo que se arriesga en una operación: 0.5R es ganar la mitad de eso.</p>
    <Grid head={["Por qué", "Señales", "Resultado promedio", "Ganadoras", "De 5R o más"]} rows={Object.entries<any>(r.missed.reasons).map(([k, x]) => [k[0].toUpperCase() + k.slice(1), int(x.signals), `${x.average_r > 0 ? "+" : ""}${num(x.average_r)}R`, pct(x.winners), int(x.big_winners)])} />
  </>;
}

function Compare({ r }: { r: any }) {
  const c = useFetch<any>(`${API}/result/changes`).data;
  const [all, setAll] = useState(false);
  const rows = c ? Object.entries<any>(c).filter(([k]) => k !== "base").sort((a, b) => b[1].sharpe - a[1].sharpe) : [];
  return <>
    <Grid head={["En el mismo período", "Ganancia", "Peor caída", "Sharpe"]} rows={[["El bot", <Amount v={r.summary.net} />, pct(r.summary.max_drawdown), num(r.summary.sharpe)], ...Object.entries<any>(r.benchmarks).map(([k, x]) => [k, <Amount v={x.net} />, pct(x.max_drawdown), x.sharpe == null ? "no aplica" : num(x.sharpe)]), ...Object.entries<any>(r.variants).map(([k, x]) => [`El bot, ${k}`, <Amount v={x.net} />, pct(x.max_drawdown), num(x.sharpe)]), ...Object.entries<any>(r.cost_stress).map(([k, x]) => [k === "0x" ? "El bot, sin comisión ni deslizamiento" : `El bot, con costos ${k}`, <Amount v={x.net} />, pct(x.max_drawdown), num(x.sharpe)])]} />
    <h3>Cambiando una sola regla, de 2020 a 2024</h3>
    {c && <Grid head={["Cambio", "Ganancia", "Peor caída", "Sharpe", "Años mejores"]} rows={[["Sin cambios", <Amount v={c.base.net} />, pct(c.base.max_drawdown), num(c.base.sharpe), ""], ...(all ? rows : rows.slice(0, 8)).map(([k, x]) => [k[0].toUpperCase() + k.slice(1), <Amount v={x.net} />, pct(x.max_drawdown), num(x.sharpe), `${x.better_years} de ${x.years}`])]} />}
    {!all && <button className="act" onClick={() => setAll(true)}>Ver los {rows.length} cambios</button>}
  </>;
}

function Checks({ o }: { o: any }) {
  const list = (rows: any[]) => <ul className="criteria">{rows.map((c) => <li key={c.name} data-ok={c.ok}>{c.ok ? "✓" : "✕"} {c.name}</li>)}</ul>;
  const c = o.certainty, w = o.removed_coins.base;
  return <>
    <h3>Reglas fijas: {o.verdict.base_passed ? "pasaron" : "no pasaron"}</h3>{list(o.verdict.base)}
    <h3>La mejor de {int(o.tried.versions)} versiones: {o.verdict.chosen_passed ? "pasó" : "no pasó"}</h3>{list(o.verdict.chosen)}
    <h3>¿Pudo ser suerte?</h3>
    <Grid head={["Período", "Ganancia", "Así o mejor por pura suerte"]} rows={Object.entries<any>(c).map(([k, x]) => [SPAN[k] ?? k, <Amount v={x.net} />, pct(x.p_not_positive)])} />
    <p className="soft">Con las monedas más negociadas de cada momento, incluidas {o.removed_coins.removed.length} que luego desaparecieron, de 2020 a 2024 ganó {money(w.net)} en vez de {money(c.desarrollo.net)}.</p>
    <h3>Con cuentas más pequeñas</h3>
    <Grid head={["Cuenta", "2020 a 2024", "2024 a 2025", "Último año"]} rows={Object.entries<any>(o.accounts).map(([k, x]) => [money(Number(k)), share(x.desarrollo.return), share(x["validación"].return), share(x["replay 365"].return)])} />
  </>;
}

function Audit({ r, name }: { r: any; name: string }) {
  const [n, setN] = useState(15), a = r.audit;
  return <>
    <p className="soft">Otro programa rehízo las cuentas desde cada compra y venta. {a.verified ? `Llegó a ${money(a.rebuilt_equity, 2)}, igual que el bot, y no encontró posiciones encimadas ni órdenes repetidas.` : `Encontró diferencias: ${a.problems.join(", ")}.`}</p>
    <Figures items={[["Antes de costos", signed(r.summary.before_costs)], ["Comisiones", signed(-r.summary.fees)], ["Deslizamiento", signed(-r.summary.slippage)], ["Funding", signed(r.summary.funding)], ["Ganancia final", signed(r.summary.net), tone(r.summary.net)]]} />
    <Grid head={["Moneda", "Lado", "Abrió", "Cerró", "Entrada", "Salida", "Funding", "Ganancia"]} rows={r.trades.slice(-n).reverse().map((t: any) => [t.coin, way(t.side), when(t.opened), t.closed ? when(t.closed) : "Abierta", price(t.entry), t.exit == null ? "" : price(t.exit), signed(t.funding, 2), <span className={tone(t.net)}>{signed(t.net, 2)}</span>])} />
    <div className="row">{n < r.trades.length && <button className="act" onClick={() => setN(r.trades.length)}>Ver las {int(r.trades.length)}</button>}<a className="act" href={`${API}/export/${name}`} download>Descargar</a></div>
  </>;
}

function Details({ o }: { o: any }) {
  // Once opened it stays drawn, so closing has something to fold.
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("replay-b");
  const spans = useThumb<HTMLDivElement>();
  const r = useFetch<any>(open ? `${API}/result/${name}` : null).data;
  const parts: [string, (r: any) => ReactNode][] = [["Reglas y estadística", () => <Checks o={o} />], ["Dónde está la ganancia", (x) => <Winners r={x} />], ["Caídas y rachas", (x) => <Losses r={x} />], ["Oportunidades perdidas", (x) => <Missed r={x} />], ["Comparaciones", (x) => <Compare r={x} />], ["Operaciones y revisión de cuentas", (x) => <Audit r={x} name={name} />]];
  return (
    <section className="glass" id="detalles">
      <Edge />
      <details onToggle={(e) => { if (e.target === e.currentTarget && e.currentTarget.open) setOpen(true); }}>
        <summary><h2>Ver detalles</h2></summary>
        {open && <div className="more steps">
          <div className="choice" role="group" aria-label="Período" ref={spans}><span className="thumb" aria-hidden />{PERIODS.map(([k, l]) => <button key={k} aria-pressed={k === name} onClick={() => setName(k)}>{l}</button>)}</div>
          {r ? parts.map(([t, draw]) => <details key={t} className="part"><summary><b>{t}</b></summary><Late>{() => draw(r)}</Late></details>) : <p className="empty" data-busy>Cargando</p>}
        </div>}
      </details>
    </section>
  );
}

/** Charts measure their box, so a closed section is drawn only when it opens. */
function Late({ children }: { children: () => ReactNode }) {
  const [box, setBox] = useState<HTMLDivElement | null>(null);
  const [show, setShow] = useState(false);
  useEffect(() => {
    const parent = box?.parentElement as HTMLDetailsElement | null | undefined;
    if (!parent) return;
    const on = () => parent.open && setShow(true);
    on();
    parent.addEventListener("toggle", on);
    return () => parent.removeEventListener("toggle", on);
  }, [box]);
  return <div ref={setBox} className="more">{show && children()}</div>;
}

const go = (id: string) => document.getElementById(id)?.scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });

export default function Breakout() {
  const f = useFetch<any>(`${API}/overview`), o = f.data;
  return (
    <div className="live-root simple breakout" data-look="negro">
      <nav className="bar" aria-label="Rupturas en cripto">
        <a className="mark" href="#live">
          <svg width="22" height="22" viewBox="0 0 32 32" aria-hidden><path d="M5 25 13 7l6 12 3-6 5 12" fill="none" stroke="currentColor" strokeWidth="3" strokeLinejoin="round" strokeLinecap="round" /></svg>
          Quant AI
        </a>
        <div className="tests">{[["resultado", "Resultado"], ["ano", "Último año"], ["ahora", "Mercado"], ["probar", "Otras fechas"], ["detalles", "Detalles"]].map(([k, l]) => <button key={k} onClick={() => go(k)}>{l}</button>)}</div>
        <a className="back" href="#live">Volver a los bots</a>
      </nav>
      <main>
        <div className="status">
          <h1>Rupturas en cripto</h1>
          <p>Sigue a 8 monedas. Entra cuando una sale de su rango con fuerza, en la misma dirección que lleva Bitcoin.{o && <b> {o.verdict.base_passed ? "Pasó las pruebas de años anteriores, pero perdió en el último año." : "No pasó las pruebas."}</b>}</p>
        </div>
        {!o ? <section className="glass"><Edge /><p className="empty" data-busy={!f.error}>{f.error ? "No se pudieron cargar los resultados." : "Cargando"}</p></section> : <><Results o={o} /><Year o={o} /><Market /><Try /><Details o={o} /></>}
      </main>
    </div>
  );
}
