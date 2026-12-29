import { useRef, useState } from "react";
import { ZONE, versionName, type CoinFill } from "../../coinCharts";
import { money, pct } from "../../format";
import { coinName, hourText, plural, today, useKept, useLive, type CalendarData, type Period } from "../../live";
import { morph } from "../../motion";
import { Genie, Morph } from "../motion";
import { Choice, Figure, Select } from "./parts";

const MONTHS = ["Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio", "Julio", "Agosto", "Septiembre", "Octubre", "Noviembre", "Diciembre"];
const WEEKDAYS = ["Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom"];
const SOURCES = { live: "En vivo", past: "Historial simulado" };
const COSTS = { binance_us: "Binance.US", average: "Promedio de exchanges", robinhood: "Robinhood", zero: "Sin comisiones" };
const two = (n: number) => String(n).padStart(2, "0");

/** Below half a hundredth of a percent the figure reads 0.00%, so it is neither green nor red. */
const sign = (p: Period) => (Math.abs(p.pct) < 0.00005 ? "flat" : p.pct > 0 ? "gain" : "loss");
const summary = (p: Period) => `${sign(p) === "flat" ? "sin cambios" : pct(p.pct)}, ${money(p.usd, true)}, ${plural(p.closed, "operación cerrada", "operaciones cerradas")}`;

const dayOf = new Intl.DateTimeFormat("en-CA", { timeZone: ZONE });
/** An hour saved at midnight closes the day before, as in the calendar totals. */
const closedOn = (ts: string) => dayOf.format(new Date(Date.parse(ts) - 1));
const MAX = 8;

/** What closed on one day. The simulated history keeps only its totals. */
function Day({ title, row, fills, show, close }: { title: string; row: Period; fills: CoinFill[] | null; show: (symbol: string, from?: Element) => void; close: () => void }) {
  const closed = [...(fills ?? [])].sort((a, b) => Math.abs(b.net_pnl_usd ?? 0) - Math.abs(a.net_pnl_usd ?? 0));
  return (
    <div className="day" aria-live="polite">
      <header><h4>{title}</h4><button className="round" onClick={close} aria-label="Cerrar el día">×</button></header>
      <p><b className={`fig ${sign(row)}`}>{pct(row.pct)}</b> <span className="soft">{money(row.usd, true)}, {plural(row.closed, "operación cerrada", "operaciones cerradas")}</span></p>
      {closed.length > 0 && <ul className="steps">{closed.slice(0, MAX).map((f) => (
        <li key={f.id}><button onClick={(e) => show(f.symbol, e.currentTarget)} title={`Ver ${coinName(f.symbol)} en la gráfica`}>
          <span>{coinName(f.symbol)}<small>{versionName(f.version)}, <time dateTime={f.ts}>{hourText(f.ts)}</time></small></span>
          <b className={`fig ${(f.net_pnl_usd ?? 0) < 0 ? "loss" : "gain"}`}>{money(f.net_pnl_usd, true)}</b>
        </button></li>))}</ul>}
      {closed.length > MAX && <p className="faint">Se ven las {MAX} de mayor resultado. Hubo {closed.length}.</p>}
    </div>
  );
}

function Result({ row }: { row: Period }) {
  return (
    <>
      <span className="fig">{pct(row.pct)}</span>
      <small>{sign(row) === "flat" ? "Sin cambios" : money(row.usd, true)}</small>
    </>
  );
}

export default function Calendar({ testId, version, capital, fills, show, base = `/api/follow/tests/${testId}` }: { base?: string; testId: string; version: string; capital: string; fills: CoinFill[]; show: (symbol: string, from?: Element) => void }) {
  const box = useRef<HTMLDivElement>(null);
  const [picked, pick] = useState("");
  const [turn, setTurn] = useState(0);
  const [source, setSource] = useKept<keyof typeof SOURCES>(`qa.live.cal.source.${testId}`, "live");
  const [cost, setCost] = useKept("qa.live.cal.cost", "binance_us");
  const [pastVersion, setPastVersion] = useKept("qa.live.cal.version", "");
  const [year, setYear] = useKept<number | null>(`qa.live.cal.year.${testId}`, null);
  const [month, setMonth] = useKept<number | null>(`qa.live.cal.month.${testId}`, null);
  const weekly = base.includes("/weekly/");
  const past = !weekly && source === "past";
  const query = new URLSearchParams(past
    ? { scenario: cost, version: pastVersion }
    : { ...(version !== "all" && { version }), ...(capital !== "all" && { capital }) });
  const { data, error } = useLive<CalendarData>(past ? `/api/follow/history/calendar?${query}` : `${base}/calendar?${query}`, 60_000);

  const now = today();
  const years = [...new Set((data?.months ?? []).map((m) => Number(m.period.slice(0, 4))))];
  const latest = years.length ? Math.max(...years) : Number(now.slice(0, 4));
  const y = year ?? latest;
  const rows = new Map((month === null ? data?.months : data?.days)?.map((p) => [p.period, p]));
  const prefix = month === null ? `${y}-` : `${y}-${two(month + 1)}-`;
  const inView = [...rows.values()].filter((p) => p.period.startsWith(prefix));
  const strongest = Math.max(...inView.map((p) => Math.abs(p.pct)), 0.0001);
  const depth = (p: Period) => ({ "--depth": 0.25 + 0.75 * Math.sqrt(Math.abs(p.pct) / strongest) }) as React.CSSProperties;

  const tile = (m: number) => box.current?.querySelector<HTMLElement>(`[data-month="${m}"]`) ?? null;
  const grid = () => box.current?.querySelector<HTMLElement>(".days") ?? null;
  const dayTile = (day: string) => box.current?.querySelector<HTMLElement>(`[data-day="${day}"]`) ?? null;
  const open = (m: number) => morph(() => { setYear(y); setMonth(m); pick(""); }, () => tile(m), grid);
  const back = () => { const m = month!; morph(() => { setMonth(null); pick(""); }, grid, () => tile(m)); };

  const step = (by: number) => {
    setTurn(by);
    pick("");
    if (month === null) return setYear(y + by);
    const next = new Date(Date.UTC(y, month + by, 1));
    setYear(next.getUTCFullYear());
    setMonth(next.getUTCMonth());
  };
  const change = (next: keyof typeof SOURCES) => { setSource(next); setYear(null); setMonth(null); pick(""); };

  const blanks = month === null ? 0 : (new Date(Date.UTC(y, month, 1)).getUTCDay() + 6) % 7;
  const length = month === null ? 0 : new Date(Date.UTC(y, month + 1, 0)).getUTCDate();
  const total = month === null ? null : data?.months.find((m) => m.period === `${y}-${two(month + 1)}`);
  return (
    <div ref={box} className={past ? "calendar simulated" : "calendar"}>
      <div className="row">
        {!weekly && <Choice label="Qué calendario ver" value={source} options={SOURCES} onChange={change} />}
        {past && data?.available && (
          <>
            <Select label="Versión" value={pastVersion || data.version || ""} onChange={setPastVersion}>{data.versions?.map((v) => <option key={v} value={v}>{versionName(v)}</option>)}</Select>
            <Select label="Costo" value={cost} onChange={setCost}>{Object.entries(COSTS).map(([id, name]) => <option key={id} value={id}>{name}</option>)}</Select>
          </>
        )}
      </div>
      {!data ? <p className="empty" data-busy={!error}>{error ? "Sin conexión con el programa. Se vuelve a intentar solo." : "Cargando el calendario."}</p>
        : !data.available ? <p className="empty">{past ? "El estudio del historial todavía no ha terminado. Cuando termine, sus meses saldrán aquí." : weekly ? "Todavía no ha cerrado ninguna operación." : "Esta prueba todavía no ha guardado resultados. El primer día saldrá después de su primera hora."}</p>
          : (
            <>
              <div className="cal-head">
                <button className="round" onClick={() => step(-1)} aria-label={month === null ? "Año anterior" : "Mes anterior"}>‹</button>
                <h3><Morph>{month === null ? String(y) : `${MONTHS[month]} de ${y}`}</Morph></h3>
                <button className="round" onClick={() => step(1)} aria-label={month === null ? "Año siguiente" : "Mes siguiente"}>›</button>
                {month !== null && <button className="pill" onClick={back}>Ver todo el año</button>}
                {total && <span className="cal-total">Mes: <b><Figure className={sign(total)}>{pct(total.pct)}</Figure></b> {money(total.usd, true)}</span>}
              </div>
              {month === null ? (
                <div className="months" key={y} data-turn={turn}>
                  {MONTHS.map((name, i) => {
                    const row = rows.get(`${y}-${two(i + 1)}`);
                    const current = now.startsWith(`${y}-${two(i + 1)}`);
                    return row
                      ? <button key={name} className="tile" data-sign={sign(row)} data-now={!past && current} style={depth(row)} data-month={i} onClick={() => open(i)} aria-label={`${name}: ${summary(row)}. Ver sus días.`}><b>{name}</b><Result row={row} /></button>
                      : <div key={name} className="tile" data-now={!past && current}><b>{name}</b><small>{past && data.hidden_from && `${y}-${two(i + 1)}-01` >= data.hidden_from ? "Oculto" : "Sin datos"}</small></div>;
                  })}
                </div>
              ) : (
                <div className="days" key={prefix} data-turn={turn}>
                  {WEEKDAYS.map((d) => <span key={d} className="weekday">{d}</span>)}
                  {Array.from({ length: blanks }, (_, i) => <span key={`b${i}`} />)}
                  {Array.from({ length }, (_, i) => {
                    const id = `${prefix}${two(i + 1)}`;
                    const row = rows.get(id);
                    return row
                      ? <button key={id} className="tile" data-day={id} aria-pressed={picked === id} onClick={() => pick(picked === id ? "" : id)} data-sign={sign(row)} data-now={!past && id === now} style={depth(row)} title={summary(row)} aria-label={`${i + 1} de ${MONTHS[month]}: ${summary(row)}`}><b>{i + 1}</b><Result row={row} /></button>
                      : <div key={id} className="tile" data-now={!past && id === now}><b>{i + 1}</b></div>;
                  })}
                </div>
              )}
              <Genie id={month !== null && rows.get(picked) ? picked : ""} origin={dayTile}>
                {month !== null && rows.get(picked) && <Day key={picked} title={`${Number(picked.slice(8))} de ${MONTHS[month].toLowerCase()}`} row={rows.get(picked)!} show={show} close={() => { dayTile(picked)?.focus({ preventScroll: true }); pick(""); }}
                  fills={past ? null : fills.filter((f) => f.net_pnl_usd !== null && closedOn(f.ts) === picked)} />}
              </Genie>
              <p className="faint">{past ? `Precios del pasado, cuenta de $10,000, después de costos.${data.hidden_from ? " Llega hasta junio de 2024." : ""}` : weekly ? "Después de costos, sobre $1,500. Se actualiza los sábados." : "Después de comisiones, con las posiciones abiertas a su último precio. Días en hora de Puerto Rico."}</p>
            </>
          )}
    </div>
  );
}
