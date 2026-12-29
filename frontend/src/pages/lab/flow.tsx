/* eslint-disable @typescript-eslint/no-explicit-any */
import { ReactNode, useEffect, useMemo, useRef, useState } from "react";
import { useFetch } from "../../components/ui";
import { NAMES, BLUE, Card, Chart, Facts, GRAY, GREEN, Need, ORANGE, Table, int, money, num, pct, tone } from "./parts";

const RED = "#e5484d", UP = "#22a06b", GOLD = "#ffd84a";
const END = 23400;
const px = (v: any) => num(v, 2);
/** Seconds after 09:30 as New York time. */
export const at = (s: number) => { const t = 34200 + Math.round(s), p = (n: number) => String(n).padStart(2, "0"); return `${p(Math.floor(t / 3600))}:${p(Math.floor(t / 60) % 60)}:${p(t % 60)}`; };
const minute = (s: number) => at(s).slice(0, 5);
const KIND: Record<string, string> = { tiempo: "Tiempo", transacciones: "Transacciones", volumen: "Volumen", rango: "Rango", "reversión": "Reversión" };
const SIZES: Record<string, [number, string][]> = {
  tiempo: [[15, "15 segundos"], [60, "1 minuto"], [300, "5 minutos"]], transacciones: [[1000, "1,000"], [2000, "2,000"], [5000, "5,000"]],
  volumen: [[1000, "1,000 contratos"], [3000, "3,000 contratos"], [10000, "10,000 contratos"]], rango: [[40, "10 puntos"], [80, "20 puntos"], [160, "40 puntos"]],
  "reversión": [[20, "5 puntos"], [40, "10 puntos"], [80, "20 puntos"]],
};
const STATE: Record<string, string> = { PROBADA: "gain", "PROBADA CON ESTIMACIÓN": "", "FALTAN DATOS": "loss" };

type Ctx = { o: any; day: string; d: any; t: number; setT: (s: number) => void; setTab: (k: string) => void; kind: string; size: number; date: string; setDate: (d: string) => void; side: string; setSide: (s: string) => void };

/** Bars, events and prints known at the replay moment. Nothing later is passed to a chart. */
function useKnown(c: Ctx) {
  return useMemo(() => {
    const b = c.d.bars, n = b.end.filter((x: number) => x <= c.t).length, out: any = {};
    for (const k of Object.keys(b)) out[k] = b[k].slice(0, n);
    return { b: out, n, events: c.d.events.filter((e: any) => e.second <= c.t), large: c.d.large.filter((e: any) => e.second < c.t), signals: c.d.signals.filter((e: any) => e.second <= c.t) };
  }, [c.d, c.t]);
}

const xaxis = (c: Ctx) => ({ range: [0, Math.min(END, Math.max(c.t * 1.03, 1800))], tickvals: Array.from({ length: 14 }, (_, i) => i * 1800), ticktext: Array.from({ length: 14 }, (_, i) => minute(i * 1800)) });
const candles = (b: any, name = "Precio") => ({ type: "candlestick", name, x: b.start, open: b.o, high: b.h, low: b.l, close: b.c, increasing: { line: { color: UP, width: 1 } }, decreasing: { line: { color: RED, width: 1 } }, text: b.start.map(at), hoverinfo: "text+y", showlegend: false });
const line = (x: any[], y: any[], name: string, color: string, dash?: string) => ({ type: "scatter", mode: "lines", name, x, y, line: { color, width: 1.6, dash }, hovertemplate: `${name}: %{y:,.2f}<extra></extra>` });
const MARK: Record<string, [string, string]> = { "absorción": ["diamond", "#4cc9d9"], agotamiento: ["x", GOLD], iniciativa: ["triangle-up", "#b07cff"], "posibles atrapados": ["star", ORANGE], "subasta fallida": ["square", "#ff9ecb"], "subasta terminada": ["hexagon", "#9aa5b8"], "doble distribución": ["bowtie", "#7ee0a8"], "LVN rechazado": ["pentagon", "#c4b5fd"], "LVN aceptado": ["pentagon-open", "#c4b5fd"], "aceptación fuera de valor": ["circle-open", "#fff"], divergencia: ["line-ns-open", GRAY] };
const marks = (events: any[], kinds: string[]) => kinds.map((k) => { const e = events.filter((x) => x.kind === k); const [symbol, color] = MARK[k]; return { type: "scatter", mode: "markers", name: k, x: e.map((x) => x.second), y: e.map((x) => (x.side > 0 ? x.low : x.high)), marker: { symbol, color, size: 11, line: { color: "#000", width: 1 } }, text: e.map((x) => `${k} ${x.side > 0 ? "hacia arriba" : "hacia abajo"}<br>${at(x.second)}`), hoverinfo: "text" }; }).filter((x) => x.x.length);
const bubbles = (large: any[]) => [1, -1].map((s) => { const g = large.filter((x) => x.side === s); return { type: "scatter", mode: "markers", name: s > 0 ? "Compra grande" : "Venta grande", x: g.map((x) => x.second), y: g.map((x) => x.price), marker: { size: g.map((x) => Math.min(6 + Math.sqrt(x.size) * 1.6, 44)), color: s > 0 ? UP : RED, opacity: 0.55, line: { width: 1, color: "#fff" } }, text: g.map((x) => `${s > 0 ? "Compra" : "Venta"} de ${x.size} a ${px(x.price)}<br>${at(x.second)}`), hoverinfo: "text" }; });
const hline = (y: number, color: string, dash = "dot") => ({ type: "line", xref: "paper", x0: 0, x1: 1, y0: y, y1: y, line: { color, width: 1.2, dash } });

function Overview(c: Ctx) {
  const k = useKnown(c), b = k.b;
  const count: Record<string, number> = {};
  b.effort.forEach((x: string) => x && (count[x] = (count[x] ?? 0) + 1));
  const last = b.c.length - 1;
  return <>
    <Card title="Agresores: quién cruzó el precio" note="Solo operaciones reales. Las que la bolsa publica sin lado cuentan en el volumen, nunca como compra o venta.">
      <Facts items={[["Volumen", int(b.volume.reduce((a: number, x: number) => a + x, 0))], ["Delta acumulado", int(b.cvd[last]), tone(b.cvd[last])], ["Ritmo", last < 0 ? "sin dato" : `${num(b.intensity[last], 1)} contratos/s`], ["Eventos", int(k.events.length)], ["Sin lado", int(c.d.report.without_side)]]} />
      <Chart height={430} tools data={[candles(b), ...marks(k.events, ["absorción", "agotamiento", "iniciativa", "posibles atrapados"])]} layout={{ xaxis: { ...xaxis(c), rangeslider: { visible: false } }, yaxis: { title: { text: "Precio" }, tickformat: ",.0f" } }} />
    </Card>
    <Card title="Esfuerzo contra resultado" note="Esfuerzo es la agresión neta y resultado es lo que se movió el precio a su favor, comparados con las 60 barras anteriores.">
      <Facts items={[["A: mucho y avanzó", int(count.A ?? 0)], ["B: mucho y no avanzó", int(count.B ?? 0)], ["C: poco y avanzó", int(count.C ?? 0)], ["D: poco y no avanzó", int(count.D ?? 0)]]} />
      <Chart height={260} data={[{ type: "bar", x: b.start, y: b.delta, marker: { color: b.delta.map((x: number) => (x >= 0 ? UP : RED)) }, name: "Delta", text: b.start.map((s: number, i: number) => `${at(s)}<br>delta ${int(b.delta[i])}${b.effort[i] ? `<br>clase ${b.effort[i]}` : ""}`), hoverinfo: "text" }]} layout={{ xaxis: xaxis(c), yaxis: { title: { text: "Delta" } }, bargap: 0.1 }} />
    </Card>
    <Precision {...c} />
  </>;
}

function Precision(c: Ctx) {
  return <Card title="Qué pasó después de cada patrón" note="Mide 15 barras después, contra todas las barras del mismo día. Acierto significa que avanzó más de 1.5 puntos. Son datos de un día: sirven para revisar el detector, no para saber si gana dinero.">
    {c.t < END ? <p className="empty">Aparece al llegar al cierre, porque usa lo que pasó después.</p>
      : <Table head={["Patrón", "Dirección", "Casos", "Movimiento promedio", "Acierto", "Falsos", "Acierto de cualquier barra"]} rows={c.d.precision.map((p: any, i: number) => ({ key: i, cells: [p.kind, p.side > 0 ? "arriba" : "abajo", int(p.events), `${num(p.mean_ticks * 0.25, 1)} puntos`, pct(p.hit), pct(p.false_positive), pct(p.base_hit)] }))} />}
  </Card>;
}

function Footprint(c: Ctx) {
  const k = useKnown(c);
  const [mode, setMode] = useState("color"), [ratio, setRatio] = useState(3), [min, setMin] = useState(10), [group, setGroup] = useState(8), [cell, setCell] = useState<any>(null);
  const COUNT = 8, first = Math.max(k.n - COUNT, 0);
  const f = useFetch<any>(`/api/lab/flow/footprint/${c.day}?kind=${encodeURIComponent(c.kind)}&size=${c.size}&first=${first}&count=${COUNT}&group=${group}&ratio=${ratio}&minimum=${min}`);
  const known = f.data ? { ...f.data, bars: f.data.bars.filter((x: any) => x.end <= c.t) } : null;
  return <Card title="Footprint" note={mode === "color" ? "Ventas a la izquierda y compras a la derecha de cada precio. Verde: ganaron las compras. Rojo: ganaron las ventas. Más intenso es más volumen. El borde amarillo marca el desequilibrio diagonal." : "Largo de la barra: volumen en ese precio. La línea amarilla es el precio con más volumen y la zona clara cubre el 68%."}
    right={<>
      <label>Vista<select value={mode} onChange={(e) => setMode(e.target.value)}><option value="color">Color</option><option value="forma">Forma</option></select></label>
      <label>Fila<select value={group} onChange={(e) => setGroup(+e.target.value)}>{[4, 8, 20, 40].map((g) => <option key={g} value={g}>{g / 4} {g === 4 ? "punto" : "puntos"}</option>)}</select></label>
      <label>Desequilibrio<select value={ratio} onChange={(e) => setRatio(+e.target.value)}>{[1.5, 2, 3, 4].map((g) => <option key={g} value={g}>{g * 100}%</option>)}</select></label>
      <label>Mínimo<select value={min} onChange={(e) => setMin(+e.target.value)}>{[5, 10, 25, 50, 100].map((g) => <option key={g} value={g}>{g} contratos</option>)}</select></label></>}>
    {known?.bars.length ? <Grid f={known} mode={mode} onCell={setCell} /> : <p className="empty">{f.error ?? (f.data ? "Todavía no hay barras completas." : "Cargando")}</p>}
    {cell && <Facts items={[["Barra", `${at(cell.b.start)} a ${at(cell.b.end)}`], ["Precio", px(cell.p)], ["Ventas", int(cell.sell)], ["Compras", int(cell.buy)], ["Delta", int(cell.buy - cell.sell), tone(cell.buy - cell.sell)], ["Desequilibrio", cell.im ? `${cell.im.side}, ${cell.im.ratio == null ? "contra cero" : pct(cell.im.ratio)}` : "no"]]} />}
    {known && <Table head={["Barra", "Volumen", "Delta", "Delta máximo", "Delta mínimo", "POC", "Desequilibrios apilados"]} rows={known.bars.map((x: any) => ({ key: x.index, cells: [at(x.start), int(x.volume), <span className={tone(x.delta)}>{int(x.delta)}</span>, int(x.max_delta), int(x.min_delta), px(x.poc), x.stacked.map((s: any) => `${s.side} ${px(s.low)} a ${px(s.high)}`).join("; ") || "ninguno"] }))} />}
  </Card>;
}

function Grid({ f, mode, onCell }: { f: any; mode: string; onCell: (c: any) => void }) {
  const row = f.row, low = Math.min(...f.bars.map((b: any) => b.price[0])), high = Math.max(...f.bars.map((b: any) => b.price[b.price.length - 1]));
  const rows = Math.round((high - low) / row) + 1, H = Math.max(Math.min(560 / rows, 26), 11), W = 128, L = 74, top = Math.max(...f.bars.flatMap((b: any) => b.total));
  const y = (p: number) => (high - p) / row * H + 26, w = L + W * f.bars.length + 6, h = rows * H + 52, size = Math.min(H - 2, 12);
  const step = Math.max(Math.ceil(18 / H), 1);
  return <div className="scroll"><svg width={w} height={h} role="img" aria-label="Footprint por barra y precio" style={{ fontFamily: "inherit", fontVariantNumeric: "tabular-nums" }}>
    {Array.from({ length: rows }, (_, i) => i % step === 0 && <text key={i} x={L - 8} y={i * H + 26 + H / 2 + 4} textAnchor="end" fontSize={11} fill="rgba(255,255,255,.6)">{px(high - i * row)}</text>)}
    {f.bars.map((b: any, i: number) => {
      const x = L + i * W, im = new Map(b.diagonal.map((d: any) => [d.price, d]));
      return <g key={b.index}>
        <text x={x + W / 2} y={15} textAnchor="middle" fontSize={12} fill="#fff">{at(b.start)}</text>
        {b.price.map((p: number, j: number) => {
          const d = b.buy[j] - b.sell[j], share = b.total[j] / top, hot: any = im.get(p), poc = b.poc >= p && b.poc < p + row, inside = p + row > b.val && p <= b.vah;
          return <g key={p} onClick={() => onCell({ b, p, buy: b.buy[j], sell: b.sell[j], im: hot })} style={{ cursor: "pointer" }}>
            <title>{`${px(p)}: ventas ${b.sell[j]}, compras ${b.buy[j]}`}</title>
            {mode === "color" ? <>
              <rect x={x + 3} y={y(p)} width={W - 6} height={H - 1} fill={d >= 0 ? UP : RED} fillOpacity={0.08 + 0.72 * Math.sqrt(share)} stroke={hot ? GOLD : "none"} strokeWidth={1.5} />
              {H >= 11 && <><text x={x + W / 2 - 6} y={y(p) + H / 2 + size / 2 - 2} textAnchor="end" fontSize={size} fill="#fff">{b.sell[j]}</text><text x={x + W / 2 + 6} y={y(p) + H / 2 + size / 2 - 2} fontSize={size} fill="#fff">{b.buy[j]}</text></>}
            </> : <rect x={x + 4} y={y(p)} width={Math.max((W - 12) * b.total[j] / Math.max(...b.total), 1)} height={H - 1} fill={poc ? GOLD : inside ? "#8fb8f5" : "#3f5f8c"} />}
          </g>;
        })}
        <text x={x + W / 2} y={h - 8} textAnchor="middle" fontSize={12} fill={b.delta >= 0 ? "#5fd39a" : "#ff8d8d"}>{`delta ${int(b.delta)}`}</text>
      </g>;
    })}
  </svg></div>;
}

const HEAT = [[0, "#07080c"], [0.15, "#10204a"], [0.4, "#1f5fbf"], [0.65, "#e8871e"], [0.85, "#ffd84a"], [1, "#ffffff"]];
function Heatmap(c: Ctx) {
  const [span, setSpan] = useState(600), [show, setShow] = useState("todos"), [pick, setPick] = useState<any>(null);
  const start = Math.max(Math.min(Math.floor((c.t - span) / 60) * 60 + 60, END - span), 0);
  const h = useFetch<any>(`/api/lab/flow/heatmap/${c.day}?start=${start}&seconds=${span}`);
  const v = useFetch<any>(pick ? `/api/lab/flow/level/${c.day}?price=${pick.price}&side=${pick.side}` : null);
  const x = h.data;
  const data = useMemo(() => {
    if (!x) return [];
    const n = x.second.filter((s: number) => s <= c.t).length, z = x.quantity.map((r: any[]) => r.slice(0, n)), all = z.flat().filter((q: any) => q != null).sort((a: number, b: number) => a - b);
    const cap = all[Math.floor(all.length * 0.995)] ?? 1, s = x.second.slice(0, n), tr = x.trades.filter((t: any) => t.second < c.t);
    const lv = x.levels.filter((l: any) => l.known <= c.t && (show === "todos" ? ["absorbente", "reposición", "consumida"].includes(l.kind) : l.kind === show));
    return [{ type: "heatmap", x: s, y: x.price, z, zmin: 0, zmax: cap, colorscale: HEAT, colorbar: { title: { text: "Contratos" }, thickness: 12 }, hovertemplate: "%{y:,.2f}<br>mostrado: %{z}<extra></extra>", name: "Libro" },
      { ...line(s, x.bid.slice(0, n), "Mejor compra", "#7ee0a8"), line: { color: "#7ee0a8", width: 1.4, shape: "hv" } }, { ...line(s, x.ask.slice(0, n), "Mejor venta", "#ff9a9a"), line: { color: "#ff9a9a", width: 1.4, shape: "hv" } },
      ...[1, -1].map((k) => { const g = tr.filter((t: any) => t.side === k && t.size >= 15); return { type: "scatter", mode: "markers", name: k > 0 ? "Compras" : "Ventas", x: g.map((t: any) => t.second), y: g.map((t: any) => t.price), marker: { size: g.map((t: any) => Math.min(4 + Math.sqrt(t.size), 26)), color: k > 0 ? UP : RED, opacity: 0.7, line: { width: 0.8, color: "#fff" } }, text: g.map((t: any) => `${k > 0 ? "Compras" : "Ventas"}: ${t.size} contratos<br>${at(t.second)}`), hoverinfo: "text" }; }),
      { type: "scatter", mode: "markers", name: "Niveles grandes", x: lv.map((l: any) => l.known), y: lv.map((l: any) => l.price), marker: { symbol: "diamond-open", size: 12, color: "#4cc9d9", line: { width: 2 } }, text: lv.map((l: any) => `${l.kind}: mostró ${l.size}, se ejecutaron ${l.executed}<br>${at(l.known)}`), hoverinfo: "text" }];
  }, [x, c.t, show]);
  const ticks = Array.from({ length: 7 }, (_, i) => start + (span * i) / 6);
  const kinds = x ? [...new Set<string>(x.levels.filter((l: any) => l.known <= c.t).map((l: any) => l.kind))] : [];
  return <>
    <Card title="Mapa de liquidez" full note="Cantidad mostrada de verdad en el libro, segundo a segundo, 20 precios por lado. Lo que queda negro no estaba guardado. Toca un precio para ver su historia."
      right={<><label>Ventana<select value={span} onChange={(e) => setSpan(+e.target.value)}><option value={300}>5 minutos</option><option value={600}>10 minutos</option><option value={1800}>30 minutos</option><option value={3600}>1 hora</option></select></label>
        <label>Niveles<select value={show} onChange={(e) => setShow(e.target.value)}><option value="todos">los que se ejecutaron</option>{Object.keys(c.o.behaviour).map((k) => <option key={k}>{k}</option>)}</select></label></>}>
      {x ? <Chart height={560} tools data={data} onClick={(p) => typeof p.y === "number" && setPick({ price: p.y, side: p.y <= (x.bid[x.second.findIndex((s: number) => s >= p.x)] ?? 0) ? "compra" : "venta" })} layout={{ xaxis: { range: [start, start + span], tickvals: ticks, ticktext: ticks.map(at) }, yaxis: { title: { text: "Precio" }, tickformat: ",.0f" } }} /> : <p className="empty">{h.error ?? "Cargando"}</p>}
      {pick && <><p>Cantidad mostrada en {px(pick.price)} ({pick.side}). En el día se añadieron {int(v.data?.totals["añadida"])}, se retiraron {int(v.data?.totals.retirada)} y se ejecutaron {int(v.data?.totals.ejecutada)} contratos cerca del precio.</p>
        {v.data && <Chart height={200} data={[line(v.data.second.filter((s: number) => s <= c.t), v.data.quantity.slice(0, v.data.second.filter((s: number) => s <= c.t).length), "Mostrado", BLUE)]} layout={{ xaxis: xaxis(c), yaxis: { title: { text: "Contratos" } } }} />}</>}
    </Card>
    {x && <Card title="Qué hizo la liquidez grande" note="Describe lo observado. No dice quién puso la orden ni con qué intención.">
      <Table head={["Conducta", "Significa", "En esta ventana"]} rows={kinds.map((k) => ({ key: k, cells: [k, c.o.behaviour[k], int(x.levels.filter((l: any) => l.kind === k && l.known <= c.t).length)] }))} />
      <Chart height={220} data={[["added", "Añadida", BLUE], ["removed", "Retirada", ORANGE], ["executed", "Ejecutada", GREEN]].map(([k, n, col]) => { const m = x.flow.second.filter((s: number) => s + 5 <= c.t).length; return line(x.flow.second.slice(0, m), x.flow[k].slice(0, m), n, col); })} layout={{ xaxis: { range: [start, start + span], tickvals: ticks, ticktext: ticks.map(at) }, yaxis: { title: { text: "Contratos cada 5 s" } } }} />
    </Card>}
  </>;
}

function Profile(c: Ctx) {
  const k = useKnown(c), p = useFetch<any>(`/api/lab/flow/profile/${c.day}?second=${Math.max(c.t, 60)}`), b = k.b, v = p.data;
  return <>
    <Card title="Perfil de volumen" note="Volumen ejecutado por precio desde las 09:30. El área de valor cubre 68%. Las líneas del gráfico son las que se conocían en cada momento.">
      {v && <Facts items={[["POC", px(v.poc)], ["VAH", px(v.vah)], ["VAL", px(v.val)], ["VWAP", px(v.vwap)], ["Forma", `${v.shape}: ${c.o.shapes[v.shape]}`]]} />}
      <Chart height={480} tools data={[candles(b), line(b.start, b.poc, "POC", GOLD), line(b.start, b.vah, "VAH", BLUE, "dot"), line(b.start, b.val, "VAL", BLUE, "dot"), line(b.start, b.vwap, "VWAP", ORANGE),
        ...(v ? [{ type: "bar", orientation: "h", xaxis: "x2", name: "Volumen", showlegend: false, y: v.price, x: v.volume, marker: { color: v.price.map((q: number) => (q >= v.val && q <= v.vah ? "rgba(76,141,255,.75)" : "rgba(150,155,170,.5)")) }, hovertemplate: "%{y:,.2f}: %{x:,} contratos<extra></extra>" }] : [])]}
        layout={{ xaxis: { ...xaxis(c), domain: [0, 0.76], rangeslider: { visible: false } }, xaxis2: { domain: [0.79, 1], showgrid: false, tickfont: { size: 11 } }, yaxis: { title: { text: "Precio" }, tickformat: ",.0f" }, bargap: 0,
          shapes: (v?.lvn ?? []).map((l: any) => ({ type: "rect", xref: "paper", x0: 0, x1: 1, y0: l.low, y1: l.high, fillcolor: "rgba(196,181,253,.13)", line: { width: 0 } })) }} />
      {v && <p>Nodos de mucho volumen: {v.hvn.map(px).join(", ")}. Zonas de poco volumen: {v.lvn.length ? v.lvn.map((l: any) => `${px(l.low)} a ${px(l.high)}`).join(", ") : "ninguna"}.</p>}
    </Card>
    <Card title="¿Sirve estimar el perfil con velas?" note="Para los años sin operaciones reales, el perfil se estima repartiendo cada vela en su rango. Aquí está el error en los días que tenemos completos.">
      <Table head={["Día", "Error del POC", "Error del VAL", "Error del VAH", "Forma real", "Forma estimada"]} rows={(c.o.profile_error?.days ?? []).map((r: any) => ({ key: r.day, cells: [r.day, ...["poc", "val", "vah"].map((q) => `${num(Math.abs(r[`${q}_error`]) / 4, 2)} puntos (${pct(r[`${q}_error_share`], 1)} del rango)`), r.real_shape, r.estimated_shape] }))} />
    </Card>
  </>;
}

function Auction(c: Ctx) {
  const k = useKnown(c), kinds = ["subasta fallida", "aceptación fuera de valor", "subasta terminada", "doble distribución", "LVN rechazado", "LVN aceptado"], v = c.d.previous_value;
  const now = c.d.auction?.[k.n - 1];
  return <Card title="Análisis de subasta" note={`Subasta fallida: ${NAMES.SUBASTA[1]} ` + (v ? "Compara el precio con el área de valor de la sesión real anterior." : "Falta la sesión real anterior, así que no hay área de valor previa para comparar. Los demás patrones sí se calculan.")}>
    {v && <Facts items={[["Estado", now ?? "sin dato"], ["VAL de ayer", px(v.val)], ["POC de ayer", px(v.poc)], ["VAH de ayer", px(v.vah)]]} />}
    <Chart height={430} tools data={[candles(k.b), ...marks(k.events, kinds)]} layout={{ xaxis: { ...xaxis(c), rangeslider: { visible: false } }, yaxis: { title: { text: "Precio" }, tickformat: ",.0f" }, shapes: v ? [hline(v.val, BLUE), hline(v.poc, GOLD), hline(v.vah, BLUE)] : [] }} />
    <EventTable c={c} events={k.events.filter((e: any) => kinds.includes(e.kind))} />
  </Card>;
}

function EventTable({ c, events }: { c: Ctx; events: any[] }) {
  if (!events.length) return <p className="empty">Ninguno hasta este momento.</p>;
  return <Table head={["Hora", "Patrón", "Apunta a", "Zona", "Medidas", "15 barras después"]} onPick={(i) => c.setT(events[i].second)} rows={events.map((e, i) => ({ key: i, cells: [at(e.second), e.kind, e.side > 0 ? "arriba" : "abajo", `${px(e.low)} a ${px(e.high)}`, measures(e.measures), c.t < END ? "se ve al cierre" : e.after["15"] == null ? "sin dato" : <span className={tone(e.after["15"])}>{num(e.after["15"] / 4, 1)} puntos</span>] }))} />;
}
const WORD: Record<string, string> = { volume: "volumen", share: "concentración", tests: "pruebas", delta: "delta", force: "fuerza", effort: "esfuerzo", result: "resultado", opposing: "respuesta contraria", aggression: "agresión", bars_outside: "barras fuera", excursion: "excursión (ticks)", thin_ratio: "volumen en el extremo", release_ticks: "salida (ticks)", pullback: "retroceso", contraction: "volumen del retroceso", bars: "barras" };
const measures = (m: any) => Object.entries(WORD).filter(([k]) => typeof m[k] === "number").slice(0, 4).map(([k, w]) => `${w} ${num(m[k], Number.isInteger(m[k]) ? 0 : 2)}`).join(", ");

function Absorption(c: Ctx) {
  const k = useKnown(c), kinds = ["absorción", "agotamiento", "iniciativa", "posibles atrapados"];
  return <>
    <Card title="Absorción, agotamiento, iniciativa y atrapados" note="Cada patrón se detecta por separado y solo cuando su última barra cierra. Con velas de 15 segundos aparecen más absorciones que con las de 1 minuto.">
      <Chart height={430} tools data={[candles(k.b), ...marks(k.events, kinds)]} layout={{ xaxis: { ...xaxis(c), rangeslider: { visible: false } }, yaxis: { title: { text: "Precio" }, tickformat: ",.0f" } }} />
      <EventTable c={c} events={k.events.filter((e: any) => kinds.includes(e.kind))} />
    </Card>
    <Precision {...c} />
  </>;
}

function Large(c: Ctx) {
  const k = useKnown(c), [side, setSide] = useState(0), [least, setLeast] = useState(0);
  const g = k.large.filter((x: any) => (!side || x.side === side) && x.size >= least);
  return <Card title="Operaciones grandes" note="Una operación es grande si pasa el percentil 99 de las 5,000 anteriores del mismo día. El tamaño no dice quién operó."
    right={<><label>Lado<select value={side} onChange={(e) => setSide(+e.target.value)}><option value={0}>ambos</option><option value={1}>compras</option><option value={-1}>ventas</option></select></label>
      <label>Tamaño<select value={least} onChange={(e) => setLeast(+e.target.value)}><option value={0}>todas</option>{[25, 50, 100, 200].map((x) => <option key={x} value={x}>{x} o más</option>)}</select></label></>}>
    <Facts items={[["Cantidad", int(g.length)], ["Compras", int(g.filter((x: any) => x.side > 0).reduce((a: number, x: any) => a + x.size, 0))], ["Ventas", int(g.filter((x: any) => x.side < 0).reduce((a: number, x: any) => a + x.size, 0))], ["Mayor", g.length ? int(Math.max(...g.map((x: any) => x.size))) : "sin dato"]]} />
    <Chart height={480} tools data={[line(k.b.end, k.b.c, "Precio", "rgba(255,255,255,.75)"), ...bubbles(g)]} layout={{ xaxis: xaxis(c), yaxis: { title: { text: "Precio" }, tickformat: ",.0f" } }} />
    <Table head={["Hora", "Lado", "Contratos", "Precio promedio", "Precios que cruzó"]} rows={[...g].sort((a: any, b: any) => b.size - a.size).slice(0, 15).map((x: any, i: number) => ({ key: i, cells: [at(x.second), x.side > 0 ? "compra" : "venta", int(x.size), px(x.price), int(x.levels)] }))} />
  </Card>;
}

function Depth(c: Ctx) {
  const s = Math.min(Math.floor(c.t), END - 1), l = useFetch<any>(`/api/lab/flow/ladder/${c.day}?second=${s}`);
  return <Need of={l} what="libro de órdenes">{(d) => {
    const top = Math.max(...d.rows.map((r: any) => r.quantity));
    return <>
      <Card title={`Libro a las ${at(d.second)}`} note="Lo mostrado se puede cancelar en cualquier momento. Es una pista a comprobar, no una predicción.">
        <Table head={["Niveles", "Compra mostrada", "Venta mostrada", "Desequilibrio", "Camino más fácil"]} rows={d.windows.map((w: any) => ({ key: w.levels, cells: [w.levels, int(w.bid), int(w.ask), num(w.imbalance), w.imbalance == null ? "libro incompleto" : w.imbalance > 0.15 ? "arriba" : w.imbalance < -0.15 ? "abajo" : "equilibrado"] }))} />
        <p>Para mover el precio 2 puntos había {int(d.move["8"].arriba)} contratos hacia arriba y {int(d.move["8"].abajo)} hacia abajo. Comprar 50 contratos de golpe habría costado un deslizamiento promedio de {num(d.example["50"].slippage)} puntos.</p>
      </Card>
      <Card title="Escalera de precios" note="La barra es la cantidad mostrada. Las columnas de los lados son contratos ejecutados en los últimos 60 segundos.">
        <div className="scroll" style={{ maxHeight: "none" }}><table className="tight"><thead><tr><th>Vendidos 60 s</th><th>Compra mostrada</th><th>Precio</th><th>Venta mostrada</th><th>Comprados 60 s</th></tr></thead><tbody>
          {d.rows.map((r: any) => <tr key={r.price}><td>{r.sold || ""}</td>
            <td style={{ background: r.side === "compra" ? `linear-gradient(to left, rgba(34,160,107,.5) ${(100 * r.quantity) / top}%, transparent 0)` : undefined }}>{r.side === "compra" ? r.quantity : ""}</td><td>{px(r.price)}</td>
            <td style={{ background: r.side === "venta" ? `linear-gradient(to right, rgba(229,72,77,.5) ${(100 * r.quantity) / top}%, transparent 0)` : undefined, textAlign: "left" }}>{r.side === "venta" ? r.quantity : ""}</td><td>{r.bought || ""}</td></tr>)}
        </tbody></table></div>
      </Card>
    </>;
  }}</Need>;
}

function Cvd(c: Ctx) {
  const k = useKnown(c), b = k.b;
  return <Card title="CVD: compras menos ventas acumuladas" note="Empieza en cero a las 09:30. Una divergencia es contexto, nunca una señal por sí sola.">
    <Chart height={300} tools data={[candles(b), ...marks(k.events, ["divergencia"])]} layout={{ xaxis: { ...xaxis(c), rangeslider: { visible: false } }, yaxis: { title: { text: "Precio" }, tickformat: ",.0f" } }} />
    <Chart height={240} data={[line(b.start, b.cvd, "CVD", BLUE)]} layout={{ xaxis: xaxis(c), yaxis: { title: { text: "Contratos" } } }} />
    <Chart height={220} data={[line(b.start, b.rolling, "Delta de 5 barras", ORANGE), line(b.start, b.acceleration, "Aceleración", GRAY)]} layout={{ xaxis: xaxis(c), yaxis: { title: { text: "Contratos" } } }} />
  </Card>;
}

function SidePick({ c }: { c: Ctx }) {
  return <label>Dirección<select value={c.side} onChange={(e) => c.setSide(e.target.value)}><option value="largo">largos</option><option value="corto">cortos</option></select></label>;
}

function Sweeps(c: Ctx) {
  const s = useFetch<any>(`/api/lab/flow/scan?date=${c.date}&side=${c.side}`);
  return <Card title="Barridos de liquidez" right={<><SidePick c={c} /><DatePick c={c} /></>} note="Un barrido solo cuenta si el nivel existía antes y nadie lo había roto. Si no se recupera en 60 minutos se anota como ruptura.">
    {s.data ? <><DayChart s={s.data} levels /><Table head={["Barrido", "Nivel", "Precio", "Extremo", "Qué pasó"]} rows={[
      ...s.data.setups.map((x: any, i: number) => ({ key: `a${i}`, cells: [x.swept, x.levels.join(", "), px(x.level), px(x.extreme), `recuperó a las ${x.recovered} y superó el hueco a las ${x.confirmed}`] })),
      ...s.data.failed.map((x: any, i: number) => ({ key: `b${i}`, cells: [x.swept, x.level, px(x.price), px(x.low), x.accepted ? "ruptura: el precio se quedó del otro lado" : "sin confirmación"] }))].sort((a, b) => String(a.cells[0]).localeCompare(String(b.cells[0])))} /></> : <p className="empty">{s.error ?? "Cargando"}</p>}
  </Card>;
}

function DatePick({ c }: { c: Ctx }) {
  return <label>Día<input type="date" value={c.date} min="2016-01-04" max="2024-09-20" onChange={(e) => e.target.value && c.setDate(e.target.value)} /></label>;
}

function DayChart({ s, trade, levels }: { s: any; trade?: any; levels?: boolean }) {
  const x = s.candles, n = x.time.length, pos = (t: string) => x.time.indexOf(t);
  const shapes: any[] = [], notes: any[] = [], pad = (Math.max(...x.h) - Math.min(...x.l)) * 0.06;
  s.setups.forEach((q: any) => shapes.push({ type: "rect", x0: Math.max(pos(q.gap_formed) - 10, 0), x1: Math.min(pos(q.confirmed) + 25, n), y0: q.gap[0], y1: q.gap[1], fillcolor: "rgba(76,201,217,.28)", line: { color: "#4cc9d9", width: 1 } }));
  if (levels) s.levels.filter((l: any) => l.side === "por barrer").slice(0, 14).forEach((l: any) => { const a = Math.max(pos(l.known), 0), z = l.broken ? pos(l.broken) : n; if (z > 0) shapes.push({ type: "line", x0: a, x1: z, y0: l.price, y1: l.price, line: { color: "rgba(255,216,74,.7)", width: 1.2, dash: "dot" } }); });
  if (trade) {
    const a = pos(trade.entry_time), z = pos(trade.exit_time);
    shapes.push({ type: "rect", x0: a, x1: z, y0: trade.entry, y1: trade.target, fillcolor: "rgba(34,160,107,.18)", line: { width: 0 } }, { type: "rect", x0: a, x1: z, y0: trade.entry, y1: trade.stop, fillcolor: "rgba(229,72,77,.18)", line: { width: 0 } });
    notes.push({ x: a, y: trade.entry, text: "entrada", ax: -34, ay: -28, font: { color: "#fff" }, arrowcolor: "#fff" }, { x: z, y: trade.exit, text: "salida", ax: 34, ay: -28, font: { color: "#fff" }, arrowcolor: "#fff" });
  }
  const tick = x.time.map((t: string, i: number) => [t, i]).filter(([t]: any) => t.endsWith(":00"));
  return <Chart height={430} tools data={[{ ...candles({ start: x.time.map((_: any, i: number) => i), o: x.o, h: x.h, l: x.l, c: x.c }), text: x.time }]} layout={{ shapes, annotations: notes, xaxis: { rangeslider: { visible: false }, tickvals: tick.map((q: any) => q[1]), ticktext: tick.map((q: any) => q[0]) }, yaxis: { title: { text: "Precio" }, tickformat: ",.0f", range: [Math.min(...x.l) - pad, Math.max(...x.h) + pad] } }} />;
}

function Scanner(c: Ctx) {
  const l = useFetch<any>(`/api/lab/flow/trades?side=${c.side}`), s = useFetch<any>(`/api/lab/flow/scan?date=${c.date}&side=${c.side}`);
  const rows = l.data?.rows ?? [], total = rows.reduce((a: number, r: any) => a + r.net, 0);
  const trade = s.data?.setups.find((x: any) => x.accepted)?.trade;
  return <>
    <Card title="IFVG (hueco invertido)" right={<><SidePick c={c} /><DatePick c={c} /></>} note={`${NAMES.IFVG[1]} Celeste: el hueco. Verde: hacia el objetivo. Rojo: hacia el stop. Usa velas de 5 minutos, stop detrás del barrido, busca ganar el doble de lo que arriesga y hace una operación al día.`}>
      {s.data ? <DayChart s={s.data} trade={trade} levels /> : <p className="empty">{s.error ?? "Cargando"}</p>}
    </Card>
    {s.data && <Explain s={s.data} />}
    <Card title="Todas las operaciones de IFVG" note={l.data ? `${l.data.start} a ${l.data.end}, ${int(l.data.sessions)} sesiones. Toca una para ver lo que se sabía antes de entrar.` : undefined}>
      {l.data ? <><Facts items={[["Operaciones", int(rows.length)], ["Neto", money(total), tone(total)], ["Aciertos", pct(rows.filter((r: any) => r.net > 0).length / Math.max(rows.length, 1))], ["R promedio", num(rows.reduce((a: number, r: any) => a + r.r, 0) / Math.max(rows.length, 1), 3)]]} />
        <Table head={["Día", "Entrada", "Salida", "Nivel barrido", "Contratos", "Neto", "R", "Motivo"]} selected={c.date} onPick={(d) => { c.setDate(d); window.scrollTo?.({ top: 0 }); }} rows={rows.slice(-150).reverse().map((r: any) => ({ key: r.date, cells: [r.date, `${r.entry_time} a ${px(r.entry)}`, `${r.exit_time} a ${px(r.exit)}`, r.level, int(r.quantity), <span className={tone(r.net)}>{money(r.net, 2)}</span>, num(r.r), r.reason] }))} /></> : <p className="empty">{l.error ?? "Cargando"}</p>}
    </Card>
  </>;
}

function Explain({ s }: { s: any }) {
  if (!s.setups.length) return <Card title="Por qué no hubo operación"><p>Ningún barrido de ese día recuperó el nivel y superó un hueco a tiempo.</p></Card>;
  return <Card title="Explicación" note="Todo lo que va antes de «Después» se conocía a la hora de la confirmación.">
    {s.setups.map((x: any, i: number) => <div key={i} style={{ borderTop: i ? "1px solid rgba(255,255,255,.1)" : undefined, paddingTop: i ? 14 : 0, display: "grid", gap: 8 }}>
      <h3>{x.confirmed}: {x.accepted ? "se operó" : `no se operó, ${x.why}`}</h3>
      <p>El precio pasó {px(x.depth)} puntos más allá de {x.levels.join(", ")} ({px(x.level)}) a las {x.swept}. Volvió a cerrar de este lado por primera vez a las {x.recovered} y, hasta la confirmación, {x.minutes_beyond} minutos cerraron del otro lado. El hueco de {px(x.gap[0])} a {px(x.gap[1])}, formado a las {x.gap_formed}, se invirtió a las {x.confirmed}.</p>
      {!!x.targets.length && <p>Liquidez a favor en ese momento: {x.targets.slice(0, 3).map((t: any) => `${px(t.price)} (${t.name})`).join(", ")}.</p>}
      {x.flow ? <Conditions rows={x.flow} /> : <p className="faint">Compradores, vendedores y libro: faltan datos para este día. Solo hay del 4 al 6 de junio de 2024.</p>}
      {x.trade && <p>Después: entró a {px(x.trade.entry)}, stop {px(x.trade.stop)}, objetivo {px(x.trade.target)} y salió a las {x.trade.exit_time} por {x.trade.reason}. Neto <b className={tone(x.trade.net)}>{money(x.trade.net, 2)}</b> con {int(x.trade.quantity)} contratos MNQ. Llegó a tener {num(x.trade.mfe_r, 1)}R a favor y {num(x.trade.mae_r, 1)}R en contra.</p>}
    </div>)}
  </Card>;
}

function Conditions({ rows }: { rows: any[] }) {
  return <Table head={["Filtro", "Resultado", "Dato"]} rows={rows.map((r, i) => ({ key: i, cells: [r.name, r.passed == null ? "sin datos" : <span className={r.passed ? "gain" : "loss"}>{r.passed ? "pasó" : "no pasó"}</span>, r.detail] }))} />;
}

function Confluence(c: Ctx) {
  const k = useKnown(c), st = c.o.studies[c.side];
  return <>
    <Card title="Estrategias A a J" note="Con 3 días de operaciones y libro se comprueba que los detectores funcionan. No alcanza para decir si una estrategia gana.">
      <Table head={["", "Estrategia", "Regla", "Necesita", "Datos disponibles", "Estado", "Señales hasta aquí"]} rows={c.o.strategies.map((s: any) => ({ key: s.id, cells: [s.id, s.name, s.rule, s.needs, s.available, <span className={STATE[s.status]}>{s.status}</span>, "FGHIJ".includes(s.id) ? int(k.signals.filter((x: any) => x.strategy === s.id).length) : "ver buscador"] }))} />
    </Card>
    <Card title="¿Algún filtro mejora el IFVG?" right={<SidePick c={c} />} note={st ? `Ganancia por operación con y sin cada filtro. Búsqueda ${st.periods.development.join(" a ")}, después ${st.periods.validation.join(" a ")}. Aporta solo si mejora en los dos períodos y supera al azar.` : undefined}>
      {st ? <><Table head={["Filtro", "Operaciones", "Búsqueda: sin / con", "Después: sin / con", "Ganadoras que quita", "p", "¿Aporta?"]} rows={st.filters.map((f: any) => ({ key: f.filter, cells: [f.meaning, `${int(f.development.kept.trades)} de ${int(f.development.base.trades)}`, `${money(f.development.base.per_trade, 2)} / ${money(f.development.kept.per_trade, 2)}`, `${money(f.validation.base.per_trade, 2)} / ${money(f.validation.kept.per_trade, 2)}`, pct(f.development.winners_rejected), num(f.p, 3), f.adds ? <span className="gain">sí</span> : "no"] }))} />
        <p>Un modelo con las 22 variables a la vez separó ganadoras de perdedoras con nota de {num(st.ablation.all.walk_forward_auc, 3)} en la búsqueda y {num(st.ablation.all.validation_auc, 3)} después. 0.500 es lanzar una moneda.</p></> : <p className="empty">El estudio no se ha corrido.</p>}
    </Card>
    <Card title="Variables para los modelos" note="Cada una usa solo el pasado y lleva una marca que dice si había datos.">
      <Table head={["Variable", "Nivel de datos", "Definición"]} rows={c.o.features.map((f: any) => ({ key: f.tier + f.name, cells: [f.name.replace(/_/g, " "), f.tier, f.definition] }))} />
    </Card>
  </>;
}

function Replay(c: Ctx) {
  const k = useKnown(c), b = k.b;
  return <>
    <Card title="Repetición sincronizada" full note="Mueve la hora arriba o dale a reproducir. Todos los gráficos y tablas muestran solo lo que se conocía en ese segundo.">
      <Chart height={620} tools data={[candles(b), line(b.start, b.poc, "POC", GOLD), line(b.start, b.vah, "VAH", BLUE, "dot"), line(b.start, b.val, "VAL", BLUE, "dot"), ...bubbles(k.large.filter((x: any) => x.size >= 40)), ...marks(k.events, ["absorción", "agotamiento", "iniciativa", "posibles atrapados"]),
        { type: "bar", x: b.start, y: b.delta, yaxis: "y2", name: "Delta", showlegend: false, marker: { color: b.delta.map((v: number) => (v >= 0 ? UP : RED)) }, hovertemplate: "delta %{y:,}<extra></extra>" }, { ...line(b.start, b.cvd, "CVD", "#4cc9d9"), yaxis: "y3" }]}
        layout={{ xaxis: { ...xaxis(c), anchor: "y3", rangeslider: { visible: false } }, yaxis: { domain: [0.42, 1], title: { text: "Precio" }, tickformat: ",.0f" }, yaxis2: { domain: [0.21, 0.38], title: { text: "Delta" }, gridcolor: "rgba(255,255,255,.07)" }, yaxis3: { domain: [0, 0.17], title: { text: "CVD" }, gridcolor: "rgba(255,255,255,.07)" } }} />
    </Card>
    <Footprint {...c} /><Heatmap {...c} /><Depth {...c} />
  </>;
}

export const FLOW: [string, string, (c: Ctx) => ReactNode, boolean][] = [
  ["flujo", "Order flow", Overview, true], ["footprint", "Footprint", Footprint, true], ["mapa", "Mapa de liquidez", Heatmap, true], ["perfil", "Perfil de volumen", Profile, true], ["subasta", "Subasta", Auction, true],
  ["barridos", "Barridos", Sweeps, false], ["ifvg", "Buscador IFVG", Scanner, false], ["absorcion", "Absorción", Absorption, true], ["grandes", "Operaciones grandes", Large, true], ["libro", "Libro", Depth, true], ["cvd", "CVD", Cvd, true],
  ["confluencia", "Confluencia", Confluence, true], ["repeticion", "Repetición", Replay, true],
];

export default function OrderFlow() {
  const o = useFetch<any>("/api/lab/flow/overview");
  const [tab, setTab] = useState(() => sessionStorage.getItem("flow-tab") ?? "ifvg"), [chosen, setDay] = useState<string | null>(null), [t, setT] = useState(END), [play, setPlay] = useState(0);
  const [kind, setKind] = useState("tiempo"), [size, setSize] = useState(60), [side, setSide] = useState("largo"), [date, setDate] = useState("2024-06-05");
  const day = chosen ?? o.data?.days.at(-1)?.name ?? null;
  const d = useFetch<any>(day ? `/api/lab/flow/day/${day}?kind=${encodeURIComponent(kind)}&size=${size}` : null);
  const clock = useRef(t);
  clock.current = t;
  useEffect(() => sessionStorage.setItem("flow-tab", tab), [tab]);
  useEffect(() => {
    if (!play) return;
    const id = setInterval(() => { const n = Math.min(clock.current + play, END); setT(n); if (n === END) setPlay(0); }, 1000);
    return () => clearInterval(id);
  }, [play]);
  if (!o.data) return <section className="card"><p className="empty">{o.error ? "El laboratorio no responde. Reinicia el dashboard para cargarlo." : "Cargando"}</p></section>;
  const [, title, View, needs] = FLOW.find(([k]) => k === tab) ?? FLOW[6];
  const ready = d.data?.name === day ? d.data : null;
  const ctx: Ctx = { o: o.data, day: day ?? "", d: ready, t, setT: (s) => { setPlay(0); setT(Math.min(Math.max(s, 60), END)); }, setTab, kind, size, date, setDate, side, setSide };
  return <>
    <nav className="lab-tabs" role="tablist" aria-label="Secciones de order flow">{FLOW.map(([k, l]) => <button key={k} role="tab" aria-selected={k === tab} onClick={() => setTab(k)}>{l}</button>)}</nav>
    {needs && <div className="replay row">
      <label>Día real<select value={day ?? ""} onChange={(e) => setDay(e.target.value)}>{o.data.days.map((x: any) => <option key={x.name} value={x.name}>{x.day}</option>)}</select></label>
      <label>Barras<select value={kind} onChange={(e) => { setKind(e.target.value); setSize(SIZES[e.target.value][1][0]); }}>{Object.keys(KIND).map((k) => <option key={k} value={k}>{KIND[k]}</option>)}</select></label>
      <label>Tamaño<select value={size} onChange={(e) => setSize(+e.target.value)}>{SIZES[kind].map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></label>
      <button className="btn2" onClick={() => { if (!play && t >= END) setT(1800); setPlay(play ? 0 : 60); }}>{play ? "Pausa" : "Reproducir"}</button>
      <label>Velocidad<select value={play || 60} onChange={(e) => play && setPlay(+e.target.value)} disabled={!play}><option value={1}>real</option><option value={10}>10×</option><option value={60}>60×</option><option value={300}>300×</option></select></label>
      <label className="time"><b>{at(t)}</b><input type="range" min={60} max={END} step={kind === "tiempo" ? 15 : 5} value={t} aria-label="Hora de la repetición" onChange={(e) => { setPlay(0); setT(+e.target.value); }} /></label>
    </div>}
    <div role="tabpanel" aria-label={title} style={{ display: "grid", gap: 18, gridTemplateColumns: "minmax(0, 1fr)" }}>
      {!needs || ready ? <View key={tab} {...ctx} /> : <section className="card"><p className="empty">{d.error ?? (day ? "Cargando" : "FALTAN DATOS: no hay ningún día con operaciones y libro reales.")}</p></section>}
    </div>
  </>;
}
