/* eslint-disable @typescript-eslint/no-explicit-any */
import { ReactNode, useEffect, useMemo, useState } from "react";
import { Choice as Pills } from "../../components/live/parts";
import { Edge } from "../../components/motion";
import { useFetch } from "../../components/ui";
import "../../live.css";
import "./simple.css";
import { BLUE, Chart, DIVERGING, NAMES, int, money, titled, tone } from "./parts";

/** The short lab: what was tried and whether it passed, the 3D map and Monte Carlo. The full one stays at #lab-completo. */
type Row = { net: number; later_net?: number; max_drawdown: number; later_max_drawdown?: number };
type Group = { key: string; ids: string[]; axes: [string, string]; words: [string, string]; second: string; original?: Record<string, string | number> };
const GROUPS: Group[] = [
  { key: "ORB", ids: ["ORB-MNQ-B", "ORB-NQ-A"], axes: ["range_min", "target_mult"], words: ["Minutos que mide al abrir", "Meta (veces el riesgo)"], second: "Con un contrato NQ, que es 10 veces más grande," },
  { key: "IFVG", ids: ["IFVG-LARGO", "IFVG-CORTO"], axes: ["objetivo", "entrada"], words: ["Cuándo vende", "Cómo entra"], second: "En ventas en corto",
    original: { velas: 5, ventana: 60, niveles: "todos", entrada: "confirmación", stop: "barrido", objetivo: "2R", por_dia: 1 } },
  { key: "SUBASTA", ids: ["SUBASTA-LARGO", "SUBASTA-CORTO"], axes: ["objetivo", "fuera"], words: ["Cuándo vende", "Minutos afuera de la zona"], second: "En ventas en corto" },
];
const signed = (v?: number | null) => (v == null ? "no llegó" : `${v > 0 ? "+" : ""}${money(v)}`);
const API = "/api/lab/experiments";

/** The newest finished run of an experiment: the list already comes newest first. */
const find = (all: any[] | undefined, name: string) => all?.filter((e) => e.id.startsWith(name) && e.run_state === "done").sort((a, b) => b.created.localeCompare(a.created))[0] ?? null;

function useBest(exp: any): Row | null {
  const chosen = useFetch<any>(exp?.candidate != null ? `${API}/${exp.id}/configs?limit=1&filters=${encodeURIComponent(JSON.stringify({ config: exp.candidate }))}` : null);
  const top = useFetch<any>(exp && exp.candidate == null ? `${API}/${exp.id}/configs?limit=1&sort=net` : null);
  return (chosen.data ?? top.data)?.rows[0] ?? null;
}

const passed = (e: any) => ["HOLDOUT_PENDING", "HOLDOUT_EVALUATED", "PAPER_TRADING_ELIGIBLE", "PAPER_TRADING"].includes(e.status);

function why(e: any, r: Row) {
  if (passed(e)) return "Pasó todas las pruebas.";
  if (r.later_net == null) return r.net > 0 ? `Casi no ganó y llegó a caer ${money(r.max_drawdown)}.` : "Ninguna versión ganó dinero.";
  if (r.later_net < 0) return "Ganó en los primeros años y perdió en los siguientes.";
  return `Después ganó mucho menos y llegó a caer ${money(r.later_max_drawdown)}.`;
}

function Strategy({ g, all, on, pick }: { g: Group; all: any[]; on: boolean; pick: () => void }) {
  const [a, b] = g.ids.map((n) => find(all, n));
  const first = useBest(a), other = useBest(b);
  const o = useFetch<any>(a && g.original ? `${API}/${a.id}/configs?limit=1&filters=${encodeURIComponent(JSON.stringify(g.original))}` : null).data?.rows[0] as Row | undefined;
  if (!a || !first) return null;
  return (
    <button className="strategy" aria-pressed={on} onClick={pick}>
      <span className="who"><b>{NAMES[g.key][0]}</b><span className="verdict" data-ok={passed(a)}>{passed(a) ? "✓ Pasó" : "✕ No pasó"}</span></span>
      <span><small>Primeros años</small><span className={`fig ${tone(first.net)}`}>{signed(first.net)}</span></span>
      <span><small>Años siguientes</small><span className={`fig ${tone(first.later_net)}`}>{signed(first.later_net)}</span></span>
      <span className="soft">{why(a, first)}{o && ` La versión original hizo ${signed(o.net)} y después ${signed(o.later_net)}.`}{other && b && !passed(b) && ` ${g.second} tampoco pasó.`}</span>
    </button>
  );
}

function Choice({ label, options, value, set }: { label: string; options: [string, string][]; value: string; set: (v: string) => void }) {
  return <Pills label={label} options={Object.fromEntries(options)} value={value} onChange={set} />;
}

function Panel({ id, title, aside, children }: { id: string; title: string; aside?: ReactNode; children: ReactNode }) {
  return <section className="glass" id={id}><Edge /><header><h2>{title}</h2>{aside}</header>{children}</section>;
}

const PLAIN: Record<string, string> = {
  "1R": "gana 1x", "1.5R": "gana 1.5x", "2R": "gana 2x", liquidez: "otro máximo", parcial: "por partes", POC: "centro", "lado opuesto": "otro lado",
  "confirmación": "enseguida", "primer retest": "al regresar", mitad: "a la mitad", borde: "al borde", "retest confirmado": "confirmado",
};
const ORDER = Object.keys(PLAIN);
const order = (v: any[]) => v.map((_, i) => i).sort((a, b) => (typeof v[a] === "number" ? v[a] - v[b] : ORDER.indexOf(v[a]) - ORDER.indexOf(v[b])));
const plain = (v: any) => (typeof v === "number" ? v : PLAIN[v] ?? v);

function Mountain({ g, exp, pickers }: { g: Group; exp: any; pickers: ReactNode }) {
  const [metric, setMetric] = useState("net");
  const later = exp.candidate != null;
  const use = later ? metric : "net";
  const s = useFetch<any>(`${API}/${exp.id}/surface?${new URLSearchParams({ x: g.axes[0], y: g.axes[1], metric: use, aggregate: "mediana" })}`);
  const d = s.data;
  const [data, layout] = useMemo(() => {
    if (!d) return [[], {}];
    const ox = order(d.x), oy = order(d.y), x = ox.map((i) => plain(d.x[i])), y = oy.map((i) => plain(d.y[i])), z = oy.map((j) => ox.map((i) => d.z[j][i]));
    // One extreme corner must not wash out the colour of the rest.
    const size = z.flat().filter((v: any) => v != null).map(Math.abs).sort((a: number, b: number) => a - b), limit = size[Math.floor(size.length * 0.85)] || 1;
    const far = window.innerWidth < 700 ? 2.1 : 1;
    const axis = (title: string, extra = {}) => ({ title: { text: title, font: { size: far > 1 ? 11 : 13 } }, gridcolor: "#3c3c42", zerolinecolor: "#8d8d93", backgroundcolor: "rgba(0,0,0,0)", tickfont: { size: 11 }, ...extra });
    // Words sit at whole numbers, so the surface is drawn the same way for every strategy.
    const words = (v: any[]) => (typeof v[0] === "number" ? {} : { tickvals: v.map((_, i) => i), ticktext: v });
    const at = (v: any[]) => (typeof v[0] === "number" ? v : v.map((_, i) => i));
    return [[{
      type: "surface", x: at(x), y: at(y), z, colorscale: DIVERGING, cmin: -limit, cmax: limit, showscale: false, showlegend: false,
      // A surface reads its text by column first, unlike its heights.
      text: x.map((a: any, i: number) => y.map((b: any, j: number) => `${g.words[0]}: ${a}<br>${g.words[1]}: ${b}<br><b>${money(z[j][i])}</b>`)), hovertemplate: "%{text}<extra></extra>",
      lighting: { ambient: 0.85, diffuse: 0.4, specular: 0.05 }, contours: { x: { show: true, color: "rgba(255,255,255,0.18)", width: 1 }, y: { show: true, color: "rgba(255,255,255,0.18)", width: 1 } },
    }], { showlegend: false, margin: { l: 0, r: 0, t: 0, b: 0 }, scene: { xaxis: axis(g.words[0], words(x)), yaxis: axis(g.words[1], words(y)), zaxis: axis("Ganancia", { tickformat: "$~s", nticks: 6 }), camera: { eye: { x: 1.3 * far, y: -1.3 * far, z: 0.7 * far }, center: { x: 0, y: 0, z: -0.16 } }, aspectratio: { x: 1.25, y: 1.25, z: 0.75 } } }];
  }, [d, g]);
  return (
    <Panel id="mapa" title="Mapa 3D" aside={pickers}>
      <p className="soft">Cada punto junta versiones parecidas de la estrategia. Mientras más alto, más ganaron. Arrástralo para girarlo.</p>
      {later && <Choice label="Años" options={[["net", "Primeros años"], ["later_net", "Años siguientes"]]} value={metric} set={setMetric} />}
      {d ? <Chart height={window.innerWidth < 700 ? 400 : 500} data={data as any[]} layout={layout} /> : <p className="empty" style={{ height: 500 }} data-busy={!s.error}>{s.error ? "No se pudo cargar el mapa." : "Cargando el mapa"}</p>}
      <p className="scale"><span>Pierde</span><i aria-hidden /><span>Gana</span></p>
    </Panel>
  );
}

function Futures({ exp, pickers }: { exp: any; pickers: ReactNode }) {
  const r = useFetch<any>(exp.candidate != null ? `${API}/${exp.id}/result/monte_carlo` : null);
  const b = r.data?.scenarios.bloques;
  const data = useMemo(() => {
    if (!b) return [];
    const x = b.bands.day, edge = (k: string, extra = {}) => ({ type: "scatter", mode: "lines", x, y: b.bands[k], line: { width: 0, color: BLUE }, hoverinfo: "skip", showlegend: false, ...extra });
    return [...b.paths.map((p: number[]) => ({ type: "scatter", mode: "lines", x, y: p, line: { width: 1, color: "rgba(255,255,255,0.13)" }, hoverinfo: "skip", showlegend: false })),
      edge("p5"), edge("p95", { fill: "tonexty", fillcolor: "rgba(57,135,229,0.3)" }),
      { type: "scatter", mode: "lines", name: "Año típico", showlegend: false, x, y: b.bands.p50, line: { color: "#fff", width: 3 }, hovertemplate: "Día %{x}: $%{y:,.0f}<extra></extra>" }];
  }, [b]);
  const layout = useMemo(() => ({ margin: { l: 64, r: 16, t: 10, b: 44 }, xaxis: { title: { text: "Días de operación" } }, yaxis: { title: { text: "Ganancia" }, tickformat: "$,.0f" } }), []);
  return (
    <Panel id="montecarlo" title="Monte Carlo" aside={pickers}>
      {exp.candidate == null ? <p className="empty">Ninguna versión llegó hasta esta prueba.</p> : !b ? <p className="empty" data-busy={!r.error}>{r.error ? "No se pudo cargar." : "Cargando"}</p> : <>
        <p className="soft">Mezcla los días de los primeros años para imaginar {int(b.simulations)} años posibles con la mejor versión. La línea blanca es el año típico y la franja azul reúne 9 de cada 10. Como usa los años en que mejor le fue, la realidad puede ser peor.</p>
        <dl className="three">
          <div><dt>Año típico</dt><dd className={`fig ${tone(b.median)}`}>{signed(b.median)}</dd></div>
          <div><dt>Termina perdiendo</dt><dd className="fig">{Math.round(b.p_loss * 100)} de cada 100 años</dd></div>
          <div><dt>Caída en un año malo</dt><dd className="fig">{money(b.drawdown_p95)}</dd></div>
        </dl>
        <Chart height={380} data={data} layout={layout} />
      </>}
    </Panel>
  );
}

const go = (id: string) => document.getElementById(id)?.scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });

export default function Lab() {
  const [key, setKey] = useState(() => sessionStorage.getItem("lab-strategy") ?? "ORB");
  useEffect(() => sessionStorage.setItem("lab-strategy", key), [key]);
  const o = useFetch<any>("/api/lab/overview");
  const all = useMemo(() => o.data?.experiments.map(titled) as any[] | undefined, [o.data]);
  const g = GROUPS.find((x) => x.key === key) ?? GROUPS[0];
  const exp = find(all, g.ids[0]);
  const shown = GROUPS.map((x) => find(all, x.ids[0])).filter(Boolean), ok = shown.filter(passed).length;
  const pickers = <Choice label="Estrategia" options={GROUPS.map((x) => [x.key, NAMES[x.key][0].replace(/ \(.*/, "")])} value={g.key} set={setKey} />;
  return (
    <div className="live-root simple" data-look="negro">
      <nav className="bar" aria-label="Strategy Lab">
        <a className="mark" href="#live">
          <svg width="22" height="22" viewBox="0 0 32 32" aria-hidden><path d="M5 25 13 7l6 12 3-6 5 12" fill="none" stroke="currentColor" strokeWidth="3" strokeLinejoin="round" strokeLinecap="round" /></svg>
          Quant AI
        </a>
        <div className="tests">{[["resultados", "Resultados"], ["mapa", "Mapa 3D"], ["montecarlo", "Monte Carlo"]].map(([k, l]) => <button key={k} onClick={() => go(k)}>{l}</button>)}</div>
        <a className="back" href="#live">Volver a los bots</a>
      </nav>
      <main>
        <div className="status">
          <h1>Strategy Lab</h1>
          {all && <p>Probamos {shown.length} estrategias con precios de años pasados. <b>{ok ? `${ok} pasó.` : "Ninguna pasó."}</b></p>}
        </div>
        {!all ? <section className="glass"><Edge /><p className="empty" data-busy={!o.error}>{o.error ? "El laboratorio no responde." : "Cargando"}</p></section> : <>
          <Panel id="resultados" title="Resultados">
            <p className="soft">Buscamos la mejor versión de cada una en los primeros años (2016 a mediados de 2022) y la probamos en los siguientes (hasta septiembre de 2024). Si solo gana en los primeros, no es confiable.</p>
            <div className="strategies steps">{GROUPS.map((x) => <Strategy key={x.key} g={x} all={all} on={x.key === g.key} pick={() => setKey(x.key)} />)}</div>
            <p className="soft"><b>{NAMES[g.key][0]}.</b> {NAMES[g.key][1]}</p>
          </Panel>
          {exp && <Mountain key={`m${exp.id}`} g={g} exp={exp} pickers={pickers} />}
          {exp && <Futures key={`f${exp.id}`} exp={exp} pickers={pickers} />}
        </>}
      </main>
    </div>
  );
}
