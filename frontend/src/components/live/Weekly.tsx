import type { OHLCV } from "@luxalgo/vela";
import { useMemo } from "react";
import { type CoinFill } from "../../coinCharts";
import { NA, isNum, money, pct, price, tone } from "../../format";
import { hourText, longDate, plural, useKept, useLive, useStable, whenText, type Test } from "../../live";
import { reveal } from "../../motion";
import { Edge } from "../motion";
import VelaChart, { type Look } from "../VelaChart";
import Calendar from "./Calendar";
import { Dates } from "./Waiting";
import { Disclosure, Figure, Glass } from "./parts";

type Trade = { opened_at: string; closed_at: string; side: "long" | "short"; entry: number; exit: number; reason: string; net_usd: number };
type WeeklyData = {
  updated_at: string | null; last_bar: string | null; sessions: number; discarded: number;
  summary: {
    net_usd: number; net_pct: number; gross_usd: number; costs_usd: number; closed: number;
    win_rate: number | null; avg_win: number | null; avg_loss: number | null; max_drop_usd: number;
  } | null;
  trades: Trade[]; fills: CoinFill[]; bars: OHLCV[];
};

const PAGE = 10;
const EXIT: Record<string, string> = {
  "señal": "Salió porque el movimiento perdió fuerza.", stop: "Tocó el stop de 1%.", cierre: "Salió al cierre del día.",
};

/** The written rule (nasdaq-minuto/preregistro.md, version 2) in plain words. */
function Rule() {
  return (
    <>
      <ul className="rule">
        <li><b>Mide lo normal.</b> Calcula cuánto suele moverse QQQ desde que abre, según los últimos 14 días. Eso es la zona de ruido.</li>
        <li><b>Decide cada media hora,</b> de 10:00 a. m. a 3:30 p. m. de Nueva York.</li>
        <li><b>Entra si el precio se sale de esa zona.</b> Si sube con fuerza, compra. Si baja con fuerza, vende en corto, que gana cuando el precio baja.</li>
        <li><b>Sale</b> si el movimiento pierde fuerza, si pierde 1% o al cierre del día. Nunca pasa la noche.</li>
        <li><b>Usa $1,500</b> por operación, una sola a la vez.</li>
      </ul>
      <Disclosure id="noise.goal" label="Cuándo pasa la prueba">
        <p className="soft">Se evalúa una sola vez, al final. Pasa si hizo 50 operaciones o más, terminó ganando después de costos, ganó al menos $1.10 por cada $1 que perdió y su ganancia promedio fue mayor que su pérdida promedio.</p>
      </Disclosure>
    </>
  );
}

function Trades({ trades }: { trades: Trade[] }) {
  const [shown, setShown] = useKept("qa.live.weekly.shown", PAGE);
  if (!trades.length) return <p className="note">Todavía no ha hecho operaciones. No entra si el precio se queda dentro de la zona de ruido.</p>;
  return (
    <>
      <ol className="signals">
        {[...trades].reverse().slice(0, shown).map((t) => (
          <li key={t.opened_at}>
            <b>{t.side === "long" ? "Compró" : "Vendió en corto"} a ${price(t.entry)}, salió a ${price(t.exit)}</b>
            <p>{EXIT[t.reason] ?? `Motivo guardado: ${t.reason}.`} <Figure className={tone(t.net_usd)}>{money(t.net_usd, true)}</Figure> netos.</p>
            <p className="faint">{longDate(t.opened_at)}, de {hourText(t.opened_at)} a {hourText(t.closed_at)}</p>
          </li>
        ))}
      </ol>
      {trades.length > shown && <button className="pill" onClick={() => setShown(shown + PAGE)}>Ver operaciones anteriores</button>}
    </>
  );
}

/** A test whose result arrives once a week. It never shows figures that the weekly file does not carry. */
export default function Weekly({ test, look }: { test: Test; look: Look }) {
  const base = `/api/follow/weekly/${test.id}`;
  const { data, error } = useLive<WeeklyData>(base, 60_000);
  const bars = useStable(data?.bars), fills = useStable(data?.fills ?? []);
  const s = data?.summary;
  const last = bars?.[bars.length - 1];
  const facts = useMemo<[string, string][]>(() => (s ? [
    ["Operaciones", String(s.closed)], ["Aciertos", isNum(s.win_rate) ? pct(s.win_rate, 0, false) : NA],
    ["Ganancia promedio", money(s.avg_win, true)], ["Pérdida promedio", money(s.avg_loss)],
    ["Peor caída", money(-s.max_drop_usd)], ["Días medidos", String(data.sessions)],
  ] : []), [s, data]);
  if (!data) return <section className="glass"><Edge /><p className="empty" data-busy={!error}>{error ? "No se pudo leer esta prueba. Se vuelve a intentar solo." : "Cargando la prueba."}</p></section>;
  if (!s) return <>{test.status !== "error" && test.start && test.end && <Dates test={test} long={longDate} />}<Glass title="Qué hace esta prueba"><Rule /></Glass></>;
  return (
    <>
      <div className="main">
        <Glass id="grafica" title="QQQ, el fondo del Nasdaq" className="chart-panel" aside={last && <><Figure className="spot">{`$${price(last.close)}`}</Figure> <span className="soft">último precio medido, {whenText(data.last_bar!)}</span></>}>
          <div className="chart">{bars?.length ? <VelaChart bars={bars} fills={fills} look={look} minutes={30} /> : <p className="empty">El archivo de esta semana no trajo precios para la gráfica.</p>}</div>
          <p className="faint">Velas de 30 minutos, en hora de Puerto Rico. Gráficas: <a href="https://velacharts.dev" target="_blank" rel="noreferrer">Vela</a>, de LuxAlgo.</p>
        </Glass>
        <Glass title="Resultado neto" source="weekly" className="results">
          <p className="net"><Figure className={tone(s.net_usd)}>{money(s.net_usd, true)}</Figure></p>
          <p className="net-pct"><Figure className={tone(s.net_usd)}>{pct(s.net_pct)}</Figure> <span className="soft">sobre $1,500</span></p>
          <dl className="sum">
            <div><dt>Antes de costos</dt><dd><Figure>{money(s.gross_usd, true)}</Figure></dd></div>
            <div><dt>Costos</dt><dd><Figure>{money(s.costs_usd ? -s.costs_usd : 0)}</Figure></dd></div>
            <div className="total"><dt>Neto, lo que cuenta</dt><dd><Figure>{money(s.net_usd, true)}</Figure></dd></div>
          </dl>
          <dl className="facts">{facts.map(([label, value]) => <div key={label}><dt>{label}</dt><dd><Figure>{value}</Figure></dd></div>)}</dl>
          {data.discarded > 0 && <p className="note attention">{plural(data.discarded, "día no se pudo medir", "días no se pudieron medir")} porque faltaban precios.</p>}
          <p className="faint">Resultado del {longDate(data.updated_at!)}.</p>
        </Glass>
      </div>
      <div className="split">
        <Glass title="Calendario"><Calendar key={test.id} testId={test.id} base={base} version="all" capital="all" show={() => reveal("grafica")} fills={fills} /></Glass>
        <Glass title="Operaciones" source="weekly"><Trades trades={data.trades} /></Glass>
      </div>
      <Glass title="Qué hace esta prueba"><Rule /></Glass>
    </>
  );
}
