/* eslint-disable @typescript-eslint/no-explicit-any */
import { ReactNode, useMemo, useState } from "react";
import { Edge } from "../../components/motion";
import { useFetch } from "../../components/ui";
import { calm, useThumb } from "../../motion";
import "../../live.css";
import "./simple.css";
import "./breakout.css";
import { BLUE, Chart, GRAY, int, money, num, ORANGE, pct } from "./parts";

/** Order flow: which signals predict, how long they last and whether there is time. Everything else waits under "Ver detalles". */
const NAMES: Record<string, [string, string]> = {
  desbalance_mejor: ["Desbalance en el mejor precio", "Hay más contratos esperando para comprar que para vender, o al revés."],
  desbalance_5: ["Desbalance en 5 niveles", "Lo mismo, sumando los cinco mejores precios."],
  microprecio: ["Microprecio", "El precio medio, inclinado hacia el lado con menos contratos."],
  ofi: ["OFI", "Suma de lo que entra y sale del mejor precio de compra y de venta."],
  ofi_normalizado: ["OFI normalizado", "El OFI comparado con lo usual en los últimos 5 minutos."],
  ofi_profundidad: ["OFI entre profundidad", "El OFI dividido por los contratos que hay esperando."],
  ofi_5_niveles: ["OFI de 5 niveles", "El OFI sumando los cinco mejores precios."],
  desbalance_operaciones: ["Compras contra ventas", "Contratos comprados menos vendidos a mercado."],
  aceleracion_ofi: ["Aceleración del OFI", "Si el OFI crece o se frena."],
  persistencia_ofi: ["Persistencia del OFI", "Si lleva varias ventanas hacia el mismo lado."],
  divergencia_ofi_precio: ["Presión sin respuesta", "Las órdenes empujan hacia un lado y el precio todavía no va."],
  retiros: ["Órdenes retiradas", "De qué lado se cancelan más órdenes."],
  ordenes_nuevas: ["Órdenes nuevas", "De qué lado se añaden más órdenes."],
  reposicion: ["Reposición", "Qué lado vuelve a llenarse después de operarse."],
  absorcion: ["Absorción", "Mucho volumen y el precio casi no se mueve."],
  agotamiento: ["Agotamiento", "El movimiento sigue y el volumen cae."],
  precio_reciente: ["Movimiento reciente", "Control: solo precio, no es order flow."],
};
const split = (n: string): [string, string] => { const m = n.match(/^(.*)_(\d+)s$/); return m ? [m[1], m[2]] : [n, ""]; };
const named = (n: string) => { const [b, w] = split(n); return `${NAMES[b]?.[0] ?? b}${w ? `, ${w} s` : ""}`; };
const time = (ms?: number | null) => (ms == null ? "sin dato" : ms < 1000 ? `${int(ms)} ms` : ms < 60_000 ? `${num(ms / 1000, Math.round(ms / 100) % 10 ? 1 : 0)} s` : `${int(ms / 60_000)} min`);
const horizon = (k: string) => (k.endsWith("c") ? `${k.slice(0, -1)} ${k === "1c" ? "cambio" : "cambios"} de precio` : time(Number(k.slice(0, -2))));
const r2 = (v?: number | null) => (v == null ? "no aplica" : pct(Math.max(v, 0), v > 0.095 ? 0 : 1));
const SAYS: Record<string, string> = {
  "VALIDATED EXECUTABLE EDGE": "Ventaja comprobada", "PREDICTIVE BUT TOO FAST TO EXECUTE": "Muy rápida para nosotros", "EXPLANATORY ONLY": "Solo explica", "CONTEXT DEPENDENT": "Depende del momento",
  "INSUFFICIENT DATA": "Faltan datos", "STATISTICALLY INSIGNIFICANT": "Sin evidencia", OVERFITTED: "Sobreajustada", "DECAYING EDGE": "Se está gastando", "NEGATIVE AFTER COSTS": "No cubre los costos", REJECTED: "Rechazada",
};
const CONTEXTS: Record<string, string> = { tendencia: "Tendencia", volatilidad: "Volatilidad", liquidez: "Liquidez", volumen_relativo: "Volumen relativo", diferencial: "Diferencial", hora: "Hora", vwap: "VWAP", "nivel de ayer": "Nivel de ayer", nivel_de_ayer: "Nivel de ayer", ruptura: "Ruptura" };

function Panel({ id, title, children }: { id: string; title: string; children: ReactNode }) {
  return <section className="glass" id={id}><Edge /><header><h2>{title}</h2></header>{children}</section>;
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

function Figures({ items }: { items: [string, ReactNode][] }) {
  return <dl className="figures">{items.map(([k, v]) => <div key={k}><dt>{k}</dt><dd className="fig">{v}</dd></div>)}</dl>;
}

function Part({ title, children }: { title: string; children: ReactNode }) {
  // Once opened it stays drawn, so closing has something to fold.
  const [open, setOpen] = useState(false);
  return <details className="part" onToggle={(e) => { if (e.target === e.currentTarget && e.currentTarget.open) setOpen(true); }}><summary><b>{title}</b></summary>{open && <div className="more">{children}</div>}</details>;
}

function Working({ o }: { o: any }) {
  return (
    <Panel id="senales" title="Las señales que más anticipan">
      <p className="soft">Medidas con cada orden del NQ y repetidas en un día guardado aparte. Las cantidades son por contrato y por operación.</p>
      <div className="strategies">{o.nq.headline.map((h: any) => (
        <div className="strategy edge" key={h.name}>
          <span className="who"><b>{named(h.name)}</b><small>{NAMES[split(h.name)[0]]?.[1]}</small></span>
          <span><small>Mueve</small><span className="fig">{money(h.move_usd, 2)}</span></span>
          <span><small>Cuesta</small><span className="fig">{money(h.cost_usd, 2)}</span></span>
          <span className="soft">Cuando el precio se mueve, acierta {Math.round(h.hit * 100)} de cada 100. {h.half_life_ms == null ? "Pasados 5 segundos aún conserva más de la mitad." : `Pierde la mitad en ${time(h.half_life_ms)}.`} <b>{h.label === "REJECTED" ? "Rechazada: ganó un día y no lo repitió." : `${SAYS[h.label]}.`}</b></span>
        </div>))}
      </div>
    </Panel>
  );
}

function Decay({ o }: { o: any }) {
  const late = o.latency.realistic_ms, h = o.nq.headline[0], tick = 5;
  const data = useMemo(() => {
    const x = h.decay.delays.map((d: number) => time(d));
    return [{ type: "scatter", mode: "lines+markers", name: named(h.name), x, y: h.decay.left.map((v: number) => v * tick), line: { color: BLUE, width: 2 }, marker: { size: 8 }, hovertemplate: "Si llega %{x} tarde<br>quedan $%{y:.2f}<extra></extra>" }];
  }, [h]);
  const layout = useMemo(() => {
    const d = h.decay.delays, k = d.findIndex((v: number) => v >= late), at = k < 1 ? 0 : k - 1 + (late - d[k - 1]) / (d[k] - d[k - 1]);
    return { margin: { l: 64, r: 16, t: 34, b: 50 }, xaxis: { type: "category", title: { text: "Retraso de la orden" } }, yaxis: { tickformat: "$.2f", rangemode: "tozero" },
      shapes: [{ type: "line", x0: at, x1: at, yref: "paper", y0: 0, y1: 1, line: { color: ORANGE, width: 2, dash: "dot" } }],
      annotations: [{ x: at, yref: "paper", y: 1.02, yanchor: "bottom", text: `Nosotros, ${time(late)}`, showarrow: false, font: { color: "#fff", size: 13 } }] };
  }, [h, late]);
  return (
    <Panel id="tiempo" title="¿Da tiempo?">
      <p className="soft">La más fuerte es el desbalance. Al instante quedan {money(h.move_usd, 2)} por ganar. Nuestra orden llegaría en unos {time(late)}, y ya quedan {money(h.arrive_usd, 2)}. Operar cuesta {money(h.cost_usd, 2)}, así que <b>ni llegando al instante alcanza</b>.</p>
      <Chart height={300} data={data} layout={layout} />
    </Panel>
  );
}

function Explain({ o }: { o: any }) {
  const pick = ["ofi_1s", "ofi_5_niveles_1s", "desbalance_mejor"].map((n) => o.nq.signals.find((s: any) => s.name === n));
  const top = (s: any) => Math.max(...s.horizons.filter((h: any) => h.enough).map((h: any) => h.r2));
  return (
    <Panel id="explica" title="Explicar no es anticipar">
      <p className="soft">El OFI suma las órdenes que entran y salen en los mejores precios, para ver qué lado empuja más. Describe muy bien lo que el precio acaba de hacer. Sobre lo que hará después no dice casi nada.</p>
      <Grid head={["Señal", "Explica del movimiento que ya pasó", "Anticipa del siguiente"]} rows={pick.map((s: any) => [named(s.name), r2(s.explains_r2), r2(top(s))])} />
    </Panel>
  );
}

function Signals({ m, reserve }: { m: any; reserve: boolean }) {
  const [label, setLabel] = useState("");
  const box = useThumb<HTMLDivElement>();
  const count: Record<string, number> = {};
  m.signals.forEach((s: any) => { count[s.label] = (count[s.label] ?? 0) + 1; });
  const rows = m.signals.filter((s: any) => !label || s.label === label);
  return <>
    <div className="choice" role="group" aria-label="Resultado" ref={box}>
      <span className="thumb" aria-hidden />
      <button aria-pressed={!label} onClick={() => setLabel("")}>Todas ({m.signals.length})</button>
      {Object.entries(count).sort((a, b) => b[1] - a[1]).map(([k, n]) => <button key={k} aria-pressed={label === k} onClick={() => setLabel(k)}>{SAYS[k]} ({n})</button>)}
    </div>
    <Grid head={["Señal", "Resultado", "Explica", "Anticipa", "Mejor plazo", "Acierta", "Mitad en", ...(reserve ? ["Bruto", "Neto"] : [])]} rows={rows.map((s: any) => {
      const h = s.available ? s.horizons[s.best] : null, b = s.plain;
      return [<span key="n" title={s.definition}>{named(s.name)}<br /><small>{s.why}</small></span>, SAYS[s.label], h ? r2(s.explains_r2) : "sin dato", h ? r2(h.r2) : "sin dato", h ? horizon(s.best_key) : "sin dato", h?.hit != null ? pct(Math.max(h.hit, 1 - h.hit)) : "sin dato",
        h ? (s.half_life_ms == null ? "no se ve" : time(s.half_life_ms)) : "sin dato", ...(reserve ? [money(b?.gross_usd, 2), money(b?.net_usd, 2)] : [])];
    })} />
    {reserve && <p className="soft">Bruto y neto por operación con la misma regla para todas: entrar cuando la señal está en su 10% más fuerte y salir a los 10 segundos. Se probaron {int(m.versions)} versiones. {m.reserve.simulations.length} ganaron con claridad el día de prueba y ninguna lo repitió en el día guardado.</p>}
  </>;
}

function Horizons({ m }: { m: any }) {
  const have = m.signals.filter((s: any) => s.available);
  const [name, setName] = useState("desbalance_mejor");
  const s = have.find((x: any) => x.name === name) ?? have[0];
  const data = useMemo(() => {
    const h = s.horizons.filter((x: any) => x.enough && !x.key.endsWith("c"));
    return [{ type: "bar", name: named(s.name), x: h.map((x: any) => horizon(x.key)), y: h.map((x: any) => Math.max(x.r2, 0)), marker: { color: BLUE }, hovertemplate: "%{x}<br>anticipa %{y:.2%}<extra></extra>" }];
  }, [s]);
  const missing = s.horizons.filter((x: any) => !x.enough).map((x: any) => horizon(x.key));
  return <>
    <div className="ask"><label>Señal<select value={s.name} onChange={(e) => setName(e.target.value)}>{have.map((x: any) => <option key={x.name} value={x.name}>{named(x.name)}</option>)}</select></label></div>
    <Chart height={270} data={data} layout={{ bargap: 0.35, xaxis: { type: "category", title: { text: "Plazo" } }, yaxis: { tickformat: ".1%", rangemode: "tozero" } }} />
    {missing.length > 0 && <p className="soft">Faltan datos para {missing.join(", ")}: en un día no hay suficientes tramos separados.</p>}
  </>;
}

function Delay({ o }: { o: any }) {
  const l = o.latency_final ?? o.latency, n = l.network;
  return <>
    <Figures items={[["Retraso normal", time(l.realistic_ms)], ["En los momentos lentos", time(l.pessimistic_ms)], ["Calcular la señal", "menos de 1 ms"], ["Error posible del reloj", `± ${time(n.clock_error_ms)}`]]} />
    <Grid head={["Tramo", "Normal", "Lento (1 de cada 20)"]} rows={[
      ["Llega el dato", time(l.parts.p50.llegada), time(l.parts.p95.llegada)], ["Sale la orden", time(l.parts.p50.salida), time(l.parts.p95.salida)],
      ...Object.keys(l.unmeasured).map((k) => [<span key={k} className="cap">{k}</span>, "no disponible", "no disponible"]),
    ]} />
    <p className="soft">Se midió con mensajes públicos de Coinbase desde esta Mac, sin enviar órdenes. Lo no disponible cuenta como cero, a favor de las señales. Un bróker real tardaría más. Las simulaciones usan {time(o.latency.realistic_ms)}.</p>
  </>;
}

function Pieces({ m }: { m: any }) {
  const cell = (rows: any[], key: string, name: string, hold: number) => rows.find((r) => r[key] === name && r.hold === hold);
  const table = (rows: any[], key: string) => [...new Set(rows.map((r) => r[key]))].map((n: any) => [<span key={n} className="cap">{String(n).replace(/^[A-G]\. /, "")}</span>, ...[1, 10, 60].map((h) => { const r = cell(rows, key, n, h); return r?.r2 == null ? "no aplica" : r2(r.r2); }), money(cell(rows, key, n, 10)?.test_real?.net_usd, 2)]);
  const head = ["", "Anticipa 1 s", "Anticipa 10 s", "Anticipa 60 s", "Neto por operación, 10 s"];
  const lost = m.importance.filter((r: any) => r.hold === 10).sort((a: any, b: any) => b.r2_lost - a.r2_lost).slice(0, 5);
  return <>
    <h3>Qué aporta cada pieza</h3>
    <Grid head={head} rows={table(m.ablation, "set")} />
    <h3>Modelos</h3>
    <Grid head={head} rows={table(m.models, "model")} />
    <p className="soft">Ningún modelo complejo superó al sencillo (ridge). Redes temporales y de libro profundo: faltan datos, porque solo hay un día para entrenar.</p>
    <h3>Qué se pierde al quitar cada señal, a 10 s</h3>
    <Grid head={["Señal", "Anticipación perdida"]} rows={lost.map((r: any) => [NAMES[r.without]?.[0] ?? r.without, pct(r.r2_lost, 2)])} />
  </>;
}

function Contexts({ m }: { m: any }) {
  const s = m.signals.find((x: any) => x.name === "desbalance_mejor");
  const label = (n: string) => { const [a, b] = n.split(": "); return `${CONTEXTS[a] ?? a}: ${b}`; };
  return <>
    <p className="soft">Fuerza del desbalance en cada momento del mercado. Va de 0 (nada) a 1 (perfecta). Ninguna señal funcionó solo en un contexto.</p>
    <Grid head={["Momento", "Parte del día", "Fuerza"]} rows={s.contexts.filter((c: any) => c.share > 0).map((c: any) => [label(c.name), pct(c.share), num(c.ic, 2)])} />
    <h3>Cómo se define</h3>
    <Grid head={["Contexto", "Cálculo", "Cuándo se activa"]} rows={Object.entries<any>(m.context_definitions).map(([k, v]) => [CONTEXTS[k] ?? k, v[0], v[1]])} />
    <h3>Sin datos</h3>
    <ul className="criteria">{Object.entries<any>(m.missing).map(([k, v]) => <li key={k}><span className="cap">{k}</span>: {v}.</li>)}</ul>
  </>;
}

function Book({ m }: { m: any }) {
  const b = m.by_minute;
  const flow = useMemo(() => [{ type: "bar", name: "OFI", x: b.time, y: b.ofi, marker: { color: BLUE }, hovertemplate: "%{x}<br>OFI %{y:,.0f}<extra></extra>" }], [b]);
  const line = useMemo(() => [{ type: "scatter", mode: "lines", name: "NQ", x: b.time, y: b.price, line: { color: GRAY, width: 2 }, hovertemplate: "%{x}<br>%{y:,.2f}<extra></extra>" }], [b]);
  const axis = { type: "category", nticks: 8 };
  return <>
    <h3>OFI por minuto, 5 de junio de 2024</h3>
    <Chart height={210} data={flow} layout={{ xaxis: axis, yaxis: { tickformat: ",.0f" }, bargap: 0.2, margin: { l: 64, r: 16, t: 10, b: 40 } }} />
    <h3>Precio del NQ</h3>
    <Chart height={210} data={line} layout={{ xaxis: axis, yaxis: { tickformat: ",.0f" }, margin: { l: 64, r: 16, t: 10, b: 40 } }} />
    <h3>Órdenes contra operaciones</h3>
    <Grid head={["", ...m.activity.map((a: any) => a.day.replace("NQ ", ""))]} rows={([
      ["Contratos operados", (a: any) => int(a.contracts)], ["Contratos añadidos cerca del precio", (a: any) => int(a.added)], ["Contratos retirados", (a: any) => int(a.cancelled)],
      ["Retirados por cada contrato operado", (a: any) => num(a.cancel_per_trade, 1)], ["Cancelaciones por cada orden nueva", (a: any) => num(a.cancel_to_order, 2)], ["Diferencial medio, en ticks", (a: any) => num(a.spread_ticks, 2)],
      ["Lo que tarda en cerrarse el diferencial", (a: any) => `${num(a.spread_recovery_ms.p50, 2)} ms`], ["Pausas del mercado", (a: any) => int(a.halts)],
    ] as [string, (a: any) => string][]).map(([k, f]) => [k, ...m.activity.map(f)])} />
  </>;
}

function Proof({ o }: { o: any }) {
  const m = o.nq, e = m.example;
  const clock = (s: string) => s.slice(11, 23);
  return <>
    <Figures items={[["Versiones simuladas en NQ", int(m.versions)], ["Ganaron en promedio el día de prueba", int(m.positive_real)], ["Abiertas en el día guardado", int(m.reserve.simulations.length)], ["Aprobadas", "0"]]} />
    <Figures items={[["Riesgo de sobreajuste (PBO)", pct(m.luck.pbo)], ["Sharpe corregido por suerte", pct(m.luck.deflated_sharpe)], ["Señales al azar que pasarían", pct(m.tests.random_pass_share, 2)], ["Pruebas de señal y plazo", int(m.tests.count)]]} />
    <h3>Una operación real de la simulación</h3>
    <p className="soft">{named(e.signal)}, {e.side}. Decide a las {clock(e.decided)}, entra a las {clock(e.entered)} a {num(e.entry_price)} y sale a las {clock(e.left)} a {num(e.exit_price)}. Resultado: {money(e.result_usd, 2)}. En las {int(e.trades)} operaciones de esa versión hubo {e.overlaps} posiciones superpuestas.</p>
    <h3>Lo que falta</h3>
    <ul className="criteria">
      <li>Más días del libro completo: hay 3 y hacen falta al menos 60 para aprobar algo.</li>
      <li>Desgaste en 7, 30 y 90 días: hacen falta entre 14 y 180 días.</li>
      <li>Order flow sobre las estrategias que ya existen: en 3 días hacen unas 3 operaciones cada una.</li>
      <li>Tiempo de respuesta del bróker: solo se sabe enviando órdenes.</li>
    </ul>
  </>;
}

function Others({ o }: { o: any }) {
  const coins = Object.entries<any>(o.coins ?? {});
  return <>
    {o.qqq ? <><h3>QQQ, 10 días de noviembre de 2026</h3><p className="soft">Solo trae el mejor precio, y quién inició cada operación se deduce. No tiene día guardado, así que aquí no se aprueba nada.</p><Signals m={o.qqq} reserve={false} /></> : <p className="empty">QQQ: sin dato</p>}
    <h3>Monedas</h3>
    {coins.length ? <Grid head={["Moneda", "Minutos de prueba", "Señales que anticipan", "La más fuerte", "Acierta"]} rows={coins.map(([k, c]) => { const good = c.signals.filter((s: any) => s.first_pass).sort((a: any, b: any) => Math.abs(b.t) - Math.abs(a.t)); return [k, int(c.minutes), int(good.length), good[0] ? named(good[0].name) : "ninguna", good[0]?.hit != null ? pct(Math.max(good[0].hit, 1 - good[0].hit)) : "sin dato"]; })} /> : <p className="empty">Todavía sin medir</p>}
  </>;
}

const go = (id: string) => document.getElementById(id)?.scrollIntoView({ behavior: calm() ? "auto" : "smooth", block: "start" });

export default function OrderFlow() {
  const f = useFetch<any>("/api/orderflow/overview"), o = f.data;
  const [open, setOpen] = useState(false);
  return (
    <div className="live-root simple breakout" data-look="negro">
      <nav className="bar" aria-label="Order flow">
        <a className="mark" href="#live">
          <svg width="22" height="22" viewBox="0 0 32 32" aria-hidden><path d="M5 25 13 7l6 12 3-6 5 12" fill="none" stroke="currentColor" strokeWidth="3" strokeLinejoin="round" strokeLinecap="round" /></svg>
          Quant AI
        </a>
        <div className="tests">{[["senales", "Señales"], ["tiempo", "Tiempo"], ["explica", "Explica"], ["detalles", "Detalles"]].map(([k, l]) => <button key={k} onClick={() => go(k)}>{l}</button>)}</div>
        <a className="back" href="#live">Volver a los bots</a>
      </nav>
      <main>
        <div className="status">
          <h1>Order flow</h1>
          <p>Mira las órdenes que esperan en el libro para saber hacia dónde irá el precio.{o && <b> Sí anticipa un poco, pero el movimiento es mucho más pequeño que el costo de operar.</b>}</p>
        </div>
        {!o ? <section className="glass"><Edge /><p className="empty" data-busy={!f.error}>{f.error ? "Los resultados aparecen aquí después de reiniciar el tablero." : "Cargando"}</p></section> : <>
          <Working o={o} /><Decay o={o} /><Explain o={o} />
          <section className="glass" id="detalles">
            <details onToggle={(e) => { if (e.target === e.currentTarget && e.currentTarget.open) setOpen(true); }}>
              <summary><h2>Ver detalles</h2></summary>
              {open && <div className="more steps">
                <Part title="Las 45 señales"><Signals m={o.nq} reserve /></Part>
                <Part title="Cuánto anticipa cada una, por plazo"><Horizons m={o.nq} /></Part>
                <Part title="Retraso de esta Mac"><Delay o={o} /></Part>
                <Part title="Piezas y modelos"><Pieces m={o.nq} /></Part>
                <Part title="Momentos del mercado"><Contexts m={o.nq} /></Part>
                <Part title="El libro y el OFI"><Book m={o.nq} /></Part>
                <Part title="QQQ y monedas"><Others o={o} /></Part>
                <Part title="Cuánto confiar y qué falta"><Proof o={o} /></Part>
              </div>}
            </details>
          </section>
        </>}
      </main>
    </div>
  );
}
