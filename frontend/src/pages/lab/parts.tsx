/* eslint-disable @typescript-eslint/no-explicit-any */
import { ReactNode, useMemo, useRef } from "react";
import Plot from "../../components/Plot";
import { useFetch } from "../../components/ui";

export const BLUE = "#3987e5", ORANGE = "#d95926", GREEN = "#199e70", GRAY = "#8d8d93";
export const DIVERGING = [[0, "#6b3fd6"], [0.25, "#3b6fe0"], [0.5, "#5a5a60"], [0.75, "#e8871e"], [1, "#ffd84a"]];
const FONT = { family: '"Avenir Next", Avenir, sans-serif', size: 12, color: "rgba(255,255,255,0.72)" };
const AXIS = { gridcolor: "rgba(255,255,255,0.07)", zerolinecolor: "rgba(255,255,255,0.28)", linecolor: "rgba(255,255,255,0.15)", automargin: true };

export const money = (v: any, d = 0) => (v == null || !isFinite(v) ? "sin dato" : `${v < 0 ? "-" : ""}$${Math.abs(v).toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d })}`);
export const num = (v: any, d = 2) => (v == null || !isFinite(v) ? "sin dato" : Number(v).toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d }));
export const int = (v: any) => num(v, 0);
export const pct = (v: any, d = 0) => (v == null || !isFinite(v) ? "sin dato" : `${(v * 100).toFixed(d)}%`);
export const tone = (v: any) => (v == null ? "" : v > 0 ? "gain" : v < 0 ? "loss" : "");

export const LABEL: Record<string, string> = {
  net: "Ganancia neta", sharpe: "Sharpe", profit_factor: "Profit factor", max_drawdown: "Caída máxima", trades: "Operaciones", expectancy: "Ganancia por operación",
  win_rate: "Aciertos", sortino: "Sortino", calmar: "Calmar", recovery: "Recuperación", positive_years: "Años positivos", cost_to_gross: "Costo / bruto", costs: "Costos", gross: "Bruto",
  worst_day: "Peor día", top5_share: "Peso de los 5 mejores días", ambiguous: "Operaciones dudosas", later_net: "Neto después", later_sharpe: "Sharpe después", range_min: "Rango inicial (min)",
  target_mult: "Objetivo (× riesgo)", stop_mult: "Stop (× rango)", exit_time: "Salida", direction: "Dirección", family: "Familia", symbol: "Instrumento",
};
export const label = (k: string) => LABEL[k] ?? k.replace(/_/g, " ");
export const text = (v: any) => String(v ?? "").replace(/_/g, " ");
export const show = (k: string, v: any) =>
  v == null ? "" : typeof v !== "number" ? text(v)
    : ["net", "max_drawdown", "expectancy", "costs", "gross", "worst_day", "later_net", "later_max_drawdown"].includes(k) ? money(v)
      : ["win_rate", "positive_years", "cost_to_gross", "top5_share"].includes(k) ? pct(v) : Number.isInteger(v) ? int(v) : num(v);

export const STATUS: Record<string, string> = {
  GENERATED: "Creado", BACKTESTING: "Probando", OPTIMIZING: "Buscando", STATISTICAL_VALIDATION: "Pruebas estadísticas", WALK_FORWARD_VALIDATION: "Walk-forward",
  HOLDOUT_PENDING: "Listo para la reserva", HOLDOUT_EVALUATED: "Reserva evaluada", PAPER_TRADING_ELIGIBLE: "Apto para dinero ficticio", PAPER_TRADING: "Con dinero ficticio",
  REJECTED: "Rechazado", INCONCLUSIVE: "Inconcluso", ARCHIVED: "Archivado",
};
export const RUN: Record<string, string> = { queued: "en cola", running: "trabajando", paused: "en pausa", done: "terminado", failed: "falló", cancelled: "cancelado" };

export function Card({ title, right, children, note, full }: { title: string; right?: ReactNode; children: ReactNode; note?: ReactNode; full?: boolean }) {
  const ref = useRef<HTMLElement>(null);
  return (
    <section className="card" ref={ref}>
      <header>
        <h2>{title}</h2>
        <div className="row">
          {right}
          {full && <button className="btn2" onClick={() => (document.fullscreenElement ? document.exitFullscreen() : ref.current?.requestFullscreen())}>Pantalla completa</button>}
        </div>
      </header>
      {note && <p className="faint">{note}</p>}
      {children}
    </section>
  );
}

export function Facts({ items }: { items: [string, ReactNode, string?][] }) {
  return <dl className="facts">{items.map(([k, v, c]) => <div key={k}><dt>{k}</dt><dd className={c}>{v}</dd></div>)}</dl>;
}

export function Table({ head, rows, onPick, selected }: { head: string[]; rows: { key: any; cells: ReactNode[] }[]; onPick?: (key: any) => void; selected?: any }) {
  return (
    <div className="scroll">
      <table>
        <thead><tr>{head.map((h) => <th key={h}>{h}</th>)}</tr></thead>
        <tbody>{rows.map((r) => (
          <tr key={r.key} className={onPick ? "pick" : ""} aria-selected={selected === r.key} tabIndex={onPick ? 0 : undefined}
            onClick={() => onPick?.(r.key)} onKeyDown={(e) => e.key === "Enter" && onPick?.(r.key)}>
            {r.cells.map((c, i) => <td key={i}>{c}</td>)}
          </tr>))}</tbody>
      </table>
    </div>
  );
}

export function Chart({ data, layout, height = 300, onClick, tools }: { data: any[]; layout?: any; height?: number; onClick?: (p: any) => void; tools?: boolean }) {
  // Polling re-renders the page; an unchanged chart must keep its zoom and camera.
  const key = JSON.stringify([data, layout]);
  const stable = useMemo(() => data, [key]);
  const full = useMemo(() => {
    const { xaxis, yaxis, ...rest } = layout ?? {};
    return { font: FONT, margin: { l: 58, r: 16, t: 34, b: 44 }, xaxis: { ...AXIS, ...xaxis }, yaxis: { ...AXIS, ...yaxis }, hovermode: "closest", showlegend: data.filter((d) => d.name && d.showlegend !== false).length > 1,
      legend: { orientation: "h", y: 1.02, yanchor: "bottom", x: 0, font: { size: 12, color: "rgba(255,255,255,0.8)" } }, hoverlabel: { bgcolor: "#2a2a2d", bordercolor: "#55555a", font: { ...FONT, color: "#fff" } }, uirevision: "keep", modebar: { orientation: "h", bgcolor: "rgba(0,0,0,0)", color: "rgba(255,255,255,0.6)", activecolor: "#fff" }, ...rest };
  }, [key]);
  return <Plot data={stable} layout={full} height={height} onClick={onClick} tools={tools} />;
}

export function Bars({ hist, name, color = BLUE, marks = [], x }: { hist: any; name: string; color?: string; marks?: { x: number; text: string }[]; x: string }) {
  const data = useMemo(() => {
    const mid = hist.counts.map((_: any, i: number) => (hist.edges[i] + hist.edges[i + 1]) / 2);
    return [{ type: "bar", x: mid, y: hist.counts, name, marker: { color, line: { width: 0 } }, hovertemplate: `${x}: %{x:,.2f}<br>casos: %{y:,}<extra></extra>` }];
  }, [hist, name, color, x]);
  const layout = useMemo(() => ({
    bargap: 0.08, xaxis: { title: { text: x } }, yaxis: { title: { text: "Casos" } },
    shapes: marks.map((m) => ({ type: "line", x0: m.x, x1: m.x, yref: "paper", y0: 0, y1: 1, line: { color: "#fff", width: 2, dash: "dot" } })),
    annotations: marks.map((m) => ({ x: m.x, yref: "paper", y: 1.06, text: m.text, showarrow: false, font: { color: "#fff", size: 12 } })),
  }), [marks, x]);
  return <Chart data={data} layout={layout} height={270} />;
}

export function useResult(id: string | null, name: string) {
  return useFetch<any>(id ? `/api/lab/experiments/${id}/result/${encodeURIComponent(name)}` : null);
}

export function Need({ of, children, what }: { of: { data: any; loading: boolean; error: string | null }; children: (d: any) => ReactNode; what: string }) {
  if (of.data) return <>{children(of.data)}</>;
  return <section className="card"><p className="empty">{of.error ? `No se pudo leer: ${of.error}` : of.loading ? "Cargando" : `Este experimento no tiene ${what}. Aparece cuando esa parte termina.`}</p></section>;
}

export function Curves({ periods, field = "equity", height = 320 }: { periods: { name: string; dates: string[]; y: (number | null)[]; color: string; dash?: string }[]; field?: string; height?: number }) {
  const data = useMemo(() => periods.map((p) => ({ type: "scatter", mode: "lines", name: p.name, x: p.dates, y: p.y, line: { color: p.color, width: 2, dash: p.dash }, hovertemplate: field === "rolling_sharpe" ? "%{y:.2f}" : "$%{y:,.0f}" })), [periods, field]);
  const layout = useMemo(() => ({ hovermode: "x unified", yaxis: { title: { text: field === "rolling_sharpe" ? "Sharpe de 6 meses" : "Dólares" } } }), [field]);
  return <Chart data={data} layout={layout} height={height} />;
}

/** Real name and a plain explanation of each strategy. The only place where they are written. */
export const NAMES: Record<string, [string, string]> = {
  ORB: ["Ruptura de apertura (ORB)", "Mide el máximo y el mínimo de los primeros minutos del día. Si el precio sale de esa zona, entra en esa dirección."],
  IFVG: ["IFVG (hueco invertido)", "El precio baja de un mínimo importante y regresa. En la caída dejó un hueco: una zona que cruzó tan rápido que casi no se operó. Si vuelve a subir por encima de ese hueco, compra. En cortos es al revés."],
  SUBASTA: ["Subasta fallida", "El precio sale de la zona donde más se operó ayer, no consigue quedarse afuera y regresa. Entra apostando a que cruce la zona hacia el otro lado."],
};
const TITLES: [string, string][] = [["ORB-NQ-A", "Ruptura de apertura (ORB) en NQ, 2023 a 2026"], ["ORB-MNQ-B", "Ruptura de apertura (ORB) con 1 MNQ, desde 2016"], ["FAMILIAS-C", "Nueve estrategias diarias en QQQ, SPY, IWM, GLD y TLT"],
  ["IFVG-LARGO", "IFVG (hueco invertido), compras"], ["IFVG-CORTO", "IFVG (hueco invertido), ventas en corto"], ["SUBASTA-LARGO", "Subasta fallida, compras"], ["SUBASTA-CORTO", "Subasta fallida, ventas en corto"]];
export const titled = <T extends { id: string; title: string }>(e: T): T => ({ ...e, title: TITLES.find(([k]) => e.id.startsWith(k))?.[1] ?? e.title });
export const strategyOf = (id?: string | null) => NAMES[(id ?? "").split("-")[0]];
