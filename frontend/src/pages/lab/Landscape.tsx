/* eslint-disable @typescript-eslint/no-explicit-any */
import { useEffect, useState } from "react";
import { useFetch } from "../../components/ui";
import { BLUE, Card, Chart, Curves, DIVERGING, Facts, GREEN, ORANGE, Table, int, label, money, num, pct, show, text, tone } from "./parts";

const METRICS = ["net", "sharpe", "profit_factor", "max_drawdown", "expectancy", "win_rate", "calmar", "sortino", "trades", "later_net", "later_sharpe"];
const AGG: Record<string, string> = { mejor: "la mejor", mediana: "la mediana", promedio: "el promedio" };

export function Picker({ name, value, options, onChange }: { name: string; value: string; options: [string, string][]; onChange: (v: string) => void }) {
  return <label>{name}<select value={value} onChange={(e) => onChange(e.target.value)}>{options.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></label>;
}

/** Interactive 3D landscape over any two parameters. A click opens the real configuration behind that point. */
export function Landscape({ id, parameters, onPick }: { id: string; parameters: Record<string, any[]>; onPick: (i: number) => void }) {
  const names = Object.keys(parameters);
  const [x, setX] = useState(names.includes("stop_mult") ? "stop_mult" : names[0]);
  const [y, setY] = useState(names.includes("target_mult") ? "target_mult" : names[1]);
  const [metric, setMetric] = useState("net");
  const [aggregate, setAggregate] = useState("mediana");
  const [flat, setFlat] = useState(false);
  const [filters, setFilters] = useState<Record<string, string>>({});
  const live = Object.fromEntries(Object.entries(filters).filter(([k, v]) => v && k !== x && k !== y));
  const query = new URLSearchParams({ x, y, metric, aggregate, filters: JSON.stringify(live) });
  const s = useFetch<any>(x !== y ? `/api/lab/experiments/${id}/surface?${query}` : null);
  const d = s.data;
  const opts = names.map((n) => [n, label(n)] as [string, string]);
  const values = d ? d.z.flat().filter((v: any) => v != null) : [];
  const signed = values.some((v: number) => v < 0) && metric !== "max_drawdown";
  const limit = Math.max(...values.map(Math.abs), 1e-9);
  const color = signed ? { colorscale: DIVERGING, cmin: -limit, cmax: limit } : { colorscale: [[0, "#5a5a60"], [1, "#ffd84a"]], cmin: Math.min(...values), cmax: Math.max(...values) };
  const bar = { title: { text: label(metric), side: "right" }, thickness: 12, len: 0.7, outlinewidth: 0 };
  const hover = `${label(x)}: %{x}<br>${label(y)}: %{y}<br>${label(metric)}: %{z:,.2f}<extra></extra>`;
  const open = (p: any) => {
    const c = p.data.name === "Mejor" ? d.best.config : d.config[d.y.findIndex((v: any) => String(v) === String(p.y))]?.[d.x.findIndex((v: any) => String(v) === String(p.x))];
    if (c != null) onPick(c);
  };
  const axis = (n: string) => ({ title: { text: label(n) }, gridcolor: "rgba(255,255,255,0.12)", zerolinecolor: "rgba(255,255,255,0.3)", backgroundcolor: "rgba(0,0,0,0)" });
  return (
    <Card title="Paisaje de configuraciones" full
      right={<button className="btn2" onClick={() => setFlat(!flat)}>{flat ? "Ver en 3D" : "Ver mapa plano"}</button>}
      note={d && `Cada punto muestra ${AGG[aggregate]} de unas ${int(d.per_cell)} configuraciones con esos dos valores, medida en el tramo de búsqueda. Se incluyen ${int(d.count)} configuraciones. Toca un punto para abrir la mejor de esa casilla.`}>
      <div className="row">
        <Picker name="Eje X" value={x} options={opts.filter(([v]) => v !== y)} onChange={setX} />
        <Picker name="Eje Y" value={y} options={opts.filter(([v]) => v !== x)} onChange={setY} />
        <Picker name="Altura" value={metric} options={METRICS.map((m) => [m, label(m)])} onChange={setMetric} />
        <Picker name="Cada punto es" value={aggregate} options={Object.entries(AGG)} onChange={setAggregate} />
        {names.filter((n) => n !== x && n !== y).map((n) => (
          <Picker key={n} name={label(n)} value={filters[n] ?? ""} options={[["", "todos"], ...parameters[n].map((v) => [String(v), text(v)] as [string, string])]} onChange={(v) => setFilters({ ...filters, [n]: v })} />))}
      </div>
      {d ? (flat ? (
        <Chart height={520} onClick={open} tools data={[
          { type: "heatmap", x: d.x.map(String), y: d.y.map(String), z: d.z, colorscale: color.colorscale, zmin: color.cmin, zmax: color.cmax, colorbar: bar, hovertemplate: hover, xgap: 1, ygap: 1, showlegend: false },
          { type: "scatter", mode: "markers", name: "Mejor", x: [String(d.best.x)], y: [String(d.best.y)], marker: { size: 15, color: "rgba(0,0,0,0)", line: { color: "#fff", width: 3 } }, hovertemplate: `Mejor: ${show(metric, d.best.z)}<extra></extra>` },
        ]} layout={{ showlegend: false, xaxis: { title: { text: label(x) }, type: "category" }, yaxis: { title: { text: label(y) }, type: "category" } }} />
      ) : (
        <Chart height={560} onClick={open} tools data={[
          { type: "surface", x: d.x, y: d.y, z: d.z, ...color, colorbar: bar, hovertemplate: hover, showlegend: false, contours: { z: { show: true, usecolormap: true, width: 1 } } },
          { type: "scatter3d", mode: "markers+text", name: "Mejor", x: [d.best.x], y: [d.best.y], z: [d.best.z], text: ["Mejor"], textposition: "top center", textfont: { color: "#fff", size: 13 }, marker: { size: 6, color: "#fff" }, hovertemplate: `Mejor: ${show(metric, d.best.z)}<extra></extra>` },
        ]} layout={{ showlegend: false, margin: { l: 0, r: 0, t: 36, b: 0 }, scene: { xaxis: axis(x), yaxis: axis(y), zaxis: axis(metric), camera: { eye: { x: 1.25, y: -1.25, z: 0.75 } }, aspectratio: { x: 1.2, y: 1.2, z: 0.75 } } }} />
      )) : <p className="empty">{s.error ? "No hay datos para esa combinación de filtros." : "Cargando el paisaje"}</p>}
    </Card>
  );
}

export function TopConfigs({ id, parameters, onPick, selected }: { id: string; parameters: string[]; onPick: (i: number) => void; selected: number | null }) {
  const [sort, setSort] = useState("sharpe");
  const [up, setUp] = useState(false);
  const [min, setMin] = useState("30");
  const [page, setPage] = useState(0);
  useEffect(() => setPage(0), [sort, up, min, id]);
  const t = useFetch<any>(`/api/lab/experiments/${id}/configs?sort=${sort}&ascending=${up}&min_trades=${Number(min) || 0}&limit=50&offset=${page * 50}`);
  const cols = ["net", "profit_factor", "sharpe", "max_drawdown", "trades", "later_net", "later_sharpe"];
  return (
    <Card title="Todas las configuraciones" note="Incluye las que perdieron. Las columnas «después» miden el tramo que la búsqueda no vio."
      right={<><button className="btn2" disabled={!page} onClick={() => setPage(page - 1)}>Anteriores</button><button className="btn2" disabled={!t.data || (page + 1) * 50 >= t.data.total} onClick={() => setPage(page + 1)}>Siguientes</button></>}>
      <div className="row">
        <Picker name="Ordenar por" value={sort} options={METRICS.map((m) => [m, label(m)])} onChange={setSort} />
        <Picker name="Orden" value={String(up)} options={[["false", "de mayor a menor"], ["true", "de menor a mayor"]]} onChange={(v) => setUp(v === "true")} />
        <label>Mínimo de operaciones<input inputMode="numeric" value={min} onChange={(e) => setMin(e.target.value)} /></label>
        {t.data && <span className="faint">{int(t.data.total)} cumplen</span>}
      </div>
      {t.data && <Table head={["N.º", ...parameters.map(label), ...cols.map(label)]} selected={selected} onPick={onPick}
        rows={t.data.rows.map((r: any) => ({ key: r.config, cells: [int(r.config), ...parameters.map((p) => text(r[p])), ...cols.map((c) => <span className={/net|sharpe/.test(c) ? tone(r[c]) : ""}>{show(c, r[c])}</span>)] }))} />}
    </Card>
  );
}

const PERIOD: Record<string, string> = { development: "Búsqueda", validation: "Después" };

export function ConfigDetail({ id, index, onClose }: { id: string; index: number; onClose?: () => void }) {
  const c = useFetch<any>(`/api/lab/experiments/${id}/config/${index}`);
  const [period, setPeriod] = useState("development");
  if (!c.data) return <Card title={`Configuración ${int(index)}`}><p className="empty">{c.error ?? "Simulando de nuevo esta configuración"}</p></Card>;
  const p = c.data.periods, now = p[period] ?? p.development, m = now.metrics;
  return (
    <Card title={`Configuración ${int(index)}`} full right={onClose && <button className="btn2" onClick={onClose}>Cerrar</button>}
      note={Object.entries(c.data.config).map(([k, v]) => `${label(k)}: ${text(v)}`).join(" · ")}>
      <Curves periods={Object.entries<any>(p).map(([k, v]) => ({ name: PERIOD[k], dates: v.dates, y: v.equity, color: k === "development" ? BLUE : ORANGE }))} />
      <Picker name="Tramo" value={period} options={Object.keys(p).map((k) => [k, PERIOD[k]])} onChange={setPeriod} />
      <Facts items={[["Ganancia neta", money(m.net), tone(m.net)], ["Profit factor", num(m.profit_factor)], ["Sharpe", num(m.sharpe)], ["Caída máxima", money(m.max_drawdown)], ["Operaciones", int(m.trades)], ["Aciertos", pct(m.win_rate)], ["Años positivos", pct(m.positive_years)], ["Costo / bruto", pct(m.cost_to_gross)]]} />
      <h3>Sus operaciones</h3>
      <Table head={["Fecha", "Instrumento", "Lado", "Entrada", "Salida", "Motivo", "Bruto", "Costo", "Neto"]}
        rows={now.trades.slice(-400).reverse().map((t: any, i: number) => ({ key: i, cells: [t.date, t.symbol ?? "", t.side, `${t.entry_time ?? ""} ${num(t.entry)}`, `${t.exit_time ?? ""} ${num(t.exit)}`, t.reason, money(t.gross, 2), money(t.cost, 2), <span className={tone(t.net)}>{money(t.net, 2)}</span>] }))} />
      {now.trades.length > 400 && <p className="faint">Se ven las últimas 400 de {int(now.trades.length)}. La exportación las trae todas para la elegida.</p>}
    </Card>
  );
}
export { PERIOD, GREEN };
