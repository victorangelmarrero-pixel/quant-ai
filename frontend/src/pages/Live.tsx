import type { OHLCV } from "@luxalgo/vela";
import { useEffect, useMemo, useRef, useState } from "react";
import { localTime, versionName } from "../coinCharts";
import VelaChart, { type Look } from "../components/VelaChart";
import Board from "../components/live/Board";
import Calendar from "../components/live/Calendar";
import Decisions, { signalKey, type Ask } from "../components/live/Decisions";
import { Results, Versions, type Column } from "../components/live/Results";
import Study from "../components/live/Study";
import Waiting, { waitingFor } from "../components/live/Waiting";
import Weekly from "../components/live/Weekly";
import { Choice, Disclosure, Figure, Glass, Select } from "../components/live/parts";
import { isNum, money, pct, price, tone } from "../format";
import "../live.css";
import { IconSwap, Morph, Pop, Switch } from "../components/motion";
import { arc, follow, reveal, useThumb } from "../motion";
import { sceneOf } from "../trace";
import {
  FAMILIES, byCoin, coinName, dayText, duration, hourText, list, longDate, plural, sentenceEnd, useLastReady, useLive, useNow, useStable, useStored, whenText, why,
  type Account, type Detail, type Hurdle, type Price, type Reasoning, type Test,
} from "../live";

const DAY = 86_400_000;
const HOUR = 3_600_000;
/** An hour normally saves in seconds. After this it is worth a warning. */
const LATE = 3 * 60_000;
/** A plain date has no time zone, so it is read and written in UTC. */
const longDay = (date: string) => new Date(date).toLocaleDateString("es-PR", { timeZone: "UTC", day: "numeric", month: "long", year: "numeric" });
const STATUS: Record<Test["status"], string> = {
  running: "Corriendo", starting: "Arrancando", scheduled: "Por empezar", blocked: "Detenida", silent: "No responde", complete: "Terminada", stopped: "Detenida",
  pending: "En proceso", ready: "Lista", error: "Con error",
};

/** A weekly test is never "live": it says when the next result comes. */
function weeklyText(t: Test) {
  const next = t.next_update_at && longDate(t.next_update_at);
  switch (t.status) {
    case "scheduled": return `Empieza a medir el ${longDate(t.start!)}. El primer resultado sale el ${next}.`;
    case "starting": return `Ya está midiendo. El primer resultado sale el ${next}.`;
    case "running": return `Se actualiza los sábados, no en vivo.${next ? ` Próximo resultado: ${next}.` : ""}`;
    case "silent": return `No llegó el resultado del sábado. ${t.updated_at ? `Lo que ves es del ${longDate(t.updated_at)}.` : "Todavía no hay nada que enseñar."}`;
    case "complete": return `Terminó el ${longDate(t.end!)}.`;
    default: return "Su archivo no se puede leer o no pasó la revisión, así que no enseño sus números. Las otras pruebas no se afectan.";
  }
}

function statusText(t: Test, now: number) {
  if (t.kind === "weekly") return weeklyText(t);
  switch (t.status) {
    case "running": {
      const next = t.next_decision_at ? Date.parse(t.next_decision_at) - now : null;
      if (next === null) return "Esperando el final de la prueba.";
      if (next > 0) return `Próxima decisión en ${duration(next)}.`;
      return next > -LATE ? "Decidiendo ahora." : `Se está tardando: debió guardar su decisión hace ${duration(-next)}. El programa responde, así que puede ser que la Mac esté muy ocupada.`;
    }
    case "starting": {
      const late = t.first_data_at ? now - Date.parse(t.first_data_at) : 0;
      return late > LATE ? `Se está tardando: debió guardar sus primeros datos hace ${duration(late)}.` : "Ya arrancó y está esperando sus primeros datos.";
    }
    case "scheduled": return t.start ? sentenceEnd(`Empieza el ${localTime(t.start)}`) : "Todavía no tiene fecha de inicio.";
    case "blocked": return t.ended ? "Ya no corre. Se detuvo sola por seguridad y su tiempo terminó, así que no va a seguir. Lo que guardó sigue aquí."
      : "Está detenida por un problema y ahora no toma decisiones. Lo vuelve a intentar sola.";
    case "silent": return `El programa no responde desde hace ${t.heartbeat ? duration(now - Date.parse(t.heartbeat)) : "un rato"}. Puede que la Mac esté muy ocupada, apagada o sin internet. Si vuelve, la prueba recupera las horas que falten.`;
    case "complete": return `Terminó${t.end ? ` el ${dayText(t.end)}` : ""}.`;
    case "stopped": return `Detenida el ${dayText(t.end!)}. Ya no corre, pero lo que guardó sigue aquí.`;
    case "pending": return "Todavía no ha terminado su primera corrida, así que no hay nada que enseñar.";
    case "ready": return `Terminó su corrida${t.end ? `. Cubre los datos hasta el ${longDay(t.end)}` : ""}.`;
    case "error": return "Sus archivos no se pueden leer ahora mismo. Las otras pruebas no se afectan.";
  }
}

const DETAILED = new Set<Test["status"]>(["blocked", "silent", "error"]);

/** The times and the cost that tell a quiet test from a broken one. */
function Vitals({ test: t, now }: { test: Test; now: number }) {
  const rows: [string, string][] = [["Estado", STATUS[t.status]]];
  if (t.heartbeat && !t.ended) rows.push(["El programa respondió", `hace ${now - Date.parse(t.heartbeat) < 60_000 ? "menos de 1 min" : duration(now - Date.parse(t.heartbeat))}`]);
  if (t.as_of) rows.push(["Última hora guardada", whenText(t.as_of)]);
  if (t.status === "scheduled" && t.start) rows.push(["Empieza", whenText(t.start)]);
  if (t.first_data_at && !t.as_of) rows.push(["Primeros datos", whenText(t.first_data_at)]);
  if (t.next_decision_at) rows.push([t.as_of ? "Próxima decisión" : "Primera decisión", whenText(t.next_decision_at)]);
  if (t.late_hours) rows.push(["Horas procesadas tarde", String(t.late_hours)]);
  if (isNum(t.cost_bps_per_side)) rows.push(["Costo de comprar y vender", pct((2 * t.cost_bps_per_side) / 10_000, 2, false)]);
  return <dl className="vitals">{rows.map(([label, value]) => <div key={label}><dt>{label}</dt><dd data-status={label === "Estado" ? t.status : undefined}>{value}</dd></div>)}</dl>;
}

/** Says in one sentence why there are no trades, only while the test itself is working. */
function Quiet({ test, data, version }: { test: Test; data: Reasoning | null; version: string }) {
  if (test.status !== "running" || data?.state !== "ready" || data.events.length < data.events_total) return null;
  if (test.next_decision_at && Date.now() - Date.parse(test.next_decision_at) > LATE) return null;
  const events = data.events.filter((e) => version === "all" || e.versions.includes(version));
  if (events.some((e) => e.kind === "buy")) return null;
  const last = events[0];
  if (!data.verified) return last ? <p className="note"><b>Todavía no ha comprado.</b> Última decisión: {why(last.reason)}</p> : null;
  const signals = new Set(events.filter((e) => e.kind === "discarded" || e.kind === "signal").map(signalKey)).size;
  const buys = new Set(events.filter((e) => e.kind === "signal" || (e.kind === "discarded" && e.reason !== "short_not_supported")).map(signalKey)).size;
  return (
    <p className="note">
      <b>Todavía no ha comprado.</b>{" "}
      {buys ? `Hubo ${plural(buys, "señal de compra", "señales de compra")}, pero ninguna terminó en compra. Los motivos están en Decisiones.`
        : signals ? `No ha salido ninguna señal de compra. ${signals === 1 ? "La única señal fue de venta" : `Las ${signals} señales fueron de venta`}, y este bot solo compra.`
          : "Ninguna moneda ha cumplido todas las condiciones de una estrategia."}
    </p>
  );
}

function TestStatus({ test }: { test: Test }) {
  const now = useNow(10_000);
  const start = test.start ? Date.parse(test.start) : null, end = test.end ? Date.parse(test.end) : null;
  const active = start !== null && end !== null && now >= start && !test.ended && test.status !== "error";
  const days = active ? Math.round((end - start) / DAY) : 0;
  return (
    <div className="status">
      <h1>{test.name}</h1>
      {test.summary && <p>{test.summary}</p>}
      <p>{active && <b>Día {Math.min(days, Math.floor((now - start) / DAY) + 1)} de {days}. </b>}{statusText(test, now)}</p>
      {active && <div className="progress" aria-hidden><i style={{ width: `${Math.min(100, ((now - start) / (end - start)) * 100)}%` }} /></div>}
      <Disclosure id="about" label="Detalles de la prueba">
        <p className="soft">{test.description}</p>
        {test.kind === "paper" && <Vitals test={test} now={now} />}
      </Disclosure>
      {!!test.missing_closes?.length && (
        <p className="note attention" role="alert">
          <b>Atención:</b> a esta prueba le falta el precio de cierre del {list(test.missing_closes.map(longDay))}. Sin él no se puede calcular el promedio, así que su regla puede pasar hasta 200 días sin decidir. Mientras tanto se queda como estaba.
        </p>
      )}
      {test.status_detail && DETAILED.has(test.status) && <Disclosure id={`${test.id}.why`} label="Ver el motivo técnico">{test.status_detail}</Disclosure>}
    </div>
  );
}

function Pulse({ updated, error, weekly }: { updated: number | null; error: boolean; weekly: boolean }) {
  const now = useNow(1_000);
  return (
    <span className="pulse" data-error={error} role="status">
      <i aria-hidden />
      <span><Morph>{error ? "Sin conexión, se muestran los últimos datos" : weekly ? "Se actualiza los sábados" : updated ? "En vivo" : "Conectando"}</Morph>{!error && !weekly && updated && <span aria-live="off">, hace {Math.max(0, Math.round((now - updated) / 1000))} s</span>}</span>
    </span>
  );
}

function Bar({ tests, id, select, tools, updated, error }: { tests: Test[]; id: string; select: (id: string) => void; tools: (readonly [string, string])[]; updated: number | null; error: boolean }) {
  const [open, setOpen] = useState(false);
  const live = tests.filter((t) => !t.ended && t.kind !== "study");
  const ended = tests.filter((t) => t.ended && t.kind !== "study");
  const studies = tests.filter((t) => t.kind === "study");
  const stored = (t: Test) => <button key={t.id} aria-pressed={t.id === id} onClick={() => { select(t.id); setOpen(false); }}>{t.name}<small>{STATUS[t.status]}</small></button>;
  const menu = useRef<HTMLDivElement>(null);
  const row = useThumb<HTMLDivElement>();
  // A click outside or Escape closes an open menu.
  useEffect(() => {
    if (!open) return;
    const close = (e: Event) => {
      const inside = menu.current?.contains(e instanceof KeyboardEvent ? document.activeElement : e.target as Node);
      if (e instanceof KeyboardEvent ? e.key !== "Escape" : inside) return;
      setOpen(false);
      if (e instanceof KeyboardEvent && inside) menu.current?.querySelector("button")?.focus();
    };
    document.addEventListener("pointerdown", close);
    document.addEventListener("keydown", close);
    return () => { document.removeEventListener("pointerdown", close); document.removeEventListener("keydown", close); };
  }, [open]);
  return (
    <nav className="bar tests-bar" aria-label="Pruebas">
      <span className="mark">
        <svg width="22" height="22" viewBox="0 0 32 32" aria-hidden><path d="M5 25 13 7l6 12 3-6 5 12" fill="none" stroke="currentColor" strokeWidth="3" strokeLinejoin="round" strokeLinecap="round" /></svg>
        Quant AI
      </span>
      <div className="tests" ref={row}>
        <span className="thumb" aria-hidden />
        {live.map((t) => (
          <button key={t.id} aria-pressed={t.id === id} onClick={() => select(t.id)} title={STATUS[t.status]}>
            <i className="dot" data-status={t.status} aria-hidden />{t.name}
            {t.net_pct !== null ? <Figure className={tone(t.net_pct)}>{pct(t.net_pct)}</Figure> : <small>{STATUS[t.status]}</small>}
          </button>
        ))}
      </div>
      <Pulse updated={updated} error={error} weekly={tests.find((t) => t.id === id)?.kind === "weekly"} />
      <a className="lab-link" href="#lab">Laboratorio</a>
      <div className="menu" ref={menu}>
        <button aria-expanded={open} aria-controls="mas" aria-current={[...ended, ...studies].some((t) => t.id === id)} onClick={() => setOpen(!open)}>Más<IconSwap icons={["menu", "close"]} show={open ? "close" : "menu"} /></button>
        <Pop id="mas" open={open}>
          {ended.length > 0 && <h2>Pruebas que ya no corren</h2>}
          {ended.map(stored)}
          {studies.length > 0 && <h2>Estudios</h2>}
          {studies.map(stored)}
          <h2>Otras páginas</h2>
          {tools.filter(([page]) => page !== "lab").map(([page, label]) => <a key={page} href={`#${page}`}>{label}</a>)}
        </Pop>
      </div>
    </nav>
  );
}

/** Before its first saved hour a test has nothing to show, so it says when that comes. */
function Soon({ test }: { test: Test }) {
  if (test.as_of || !test.first_data_at || !test.start || !["scheduled", "starting"].includes(test.status)) return null;
  const started = Date.now() >= Date.parse(test.start);
  return <p className="note">{!started && <b>Empieza {sentenceEnd(whenText(test.start))} </b>}Sus primeros datos llegan {sentenceEnd(whenText(test.first_data_at))} Ahí verás los precios y qué le falta a cada moneda para comprar.</p>;
}

/** Says when a test stands still because its versions already made every purchase their daily limit allows. */
function DailyLimit({ accounts, daily }: { accounts: Account[]; daily: Detail["daily"] }) {
  if (!daily || Date.now() >= Date.parse(daily.resets_at)) return null;
  const full = accounts.filter((a) => (daily.used[a.id] ?? 0) >= daily.limit);
  if (!full.length) return null;
  const at = hourText(daily.resets_at);
  const versions = new Set(accounts.map((a) => a.version)).size === accounts.length;
  const who = accounts.length === 1 ? `Ya hizo sus ${daily.limit} compras del día.`
    : full.length === accounts.length ? `Todas ya hicieron sus ${daily.limit} compras del día.`
      : `${full.length} de las ${accounts.length} ${versions ? "versiones" : "cuentas"} ya ${full.length === 1 ? "hizo" : "hicieron"} sus ${daily.limit} compras del día.`;
  return (
    <p className="note">
      <b>{who}</b> {accounts.length > 1 && full.length < accounts.length ? "Esas pueden" : full.length > 1 ? "Pueden" : "Puede"} volver a comprar desde {at.startsWith("1:") ? "la" : "las"} {sentenceEnd(at)}
      {accounts.every((a) => !a.open.length) && " Ahora no hay nada abierto, por eso el resultado no se mueve."}
    </p>
  );
}

function PaperTest({ test }: { test: Test }) {
  const base = `/api/follow/tests/${test.id}`;
  const [version, setVersion] = useStored("qa.live.version", "all");
  const [capital, setCapital] = useStored("qa.live.capital", "all");
  const [coin, setCoin] = useStored("qa.live.coin", "BTC/USD");
  const [family, setFamily] = useStored("qa.live.family", "trend_following");
  const [marks, setMarks] = useStored("qa.live.marks", "on");
  const [draw, setDraw] = useStored("qa.live.draw", "on");
  const [tools, setTools] = useStored("qa.live.tools", "off");
  const [replay, setReplay] = useState(0);
  const [ask, setAsk] = useState<Ask | null>(null);
  const [sort, setSort] = useState<Column>("pct");
  const coins = useThumb<HTMLDivElement>();
  const show = (s: string, from?: Element) => {
    setCoin(s);
    arc(from, document.querySelector(`#grafica [data-coin="${s}"]`), coinName(s), reveal("grafica"));
  };
  const symbols = [...test.symbols].sort(byCoin);
  // A stored choice may not exist in this test (seven coins, one account size).
  const symbol = symbols.includes(coin) ? coin : symbols[0];
  const v = test.versions.includes(version) ? version : test.main && test.versions.length ? test.main : "all";
  const c = test.capitals.includes(Number(capital)) ? capital : "all";

  const detail = useLive<Detail>(base, 15_000);
  const thinking = useLive<Reasoning>(`${base}/reasoning`, 15_000);
  const reasoning = useLastReady(thinking.data);
  const now = useNow(5_000);
  const quotes = useLive<{ prices: Price[] }>(test.has_quotes && !test.ended ? `${base}/prices` : null, 10_000);
  const feed = useLive<{ bars: OHLCV[] }>(symbol && !(test.main && test.accounts === null) ? `${base}/bars?symbol=${encodeURIComponent(symbol)}` : null, 60_000);

  const accounts = (detail.data?.accounts ?? []).filter((a) => (v === "all" || a.version === v) && (c === "all" || a.capital === Number(c)));
  const sized = (detail.data?.accounts ?? []).filter((a) => c === "all" || a.capital === Number(c));
  const allFills = detail.data?.fills;
  const fills = useStable(useMemo(() => (allFills ?? []).filter((f) => f.symbol === symbol && (v === "all" || f.version === v) && (c === "all" || f.capital === Number(c))), [allFills, symbol, v, c]));
  const events = reasoning?.events;
  const skipped = useMemo(() => (events ?? []).filter((e) => e.kind === "discarded" && (v === "all" || e.versions.includes(v))), [events, v]);
  const chartSignals = useStable(useMemo(() => (marks === "on" ? skipped : []).filter((e) => e.symbol === symbol).map((e) => ({
    id: e.id, ts: e.at, title: e.reason === "short_not_supported" ? "Señal de venta, no operó" : "Compra descartada", reason: why(e.reason), versions: plural(e.versions.length, "versión", "versiones"),
  })), [skipped, symbol, marks]));

  const board = reasoning?.board;
  const kinds = Object.fromEntries(FAMILIES.filter(([key]) => board?.some((x) => x.family === key)).map(([key, name]) => [key, name]));
  const kind = family in kinds ? family : Object.keys(kinds)[0] ?? "";
  const bars = feed.data?.bars;
  const scene = useStable(useMemo(() => (draw === "on" && bars ? sceneOf(bars, board?.find((x) => x.family === kind && x.symbol === symbol), events ?? [], fills, v) : null), [draw, bars, board, kind, symbol, events, fills, v]));

  const quote = (s: string) => quotes.data?.prices.find((p) => p.symbol === s);
  const lastBar = feed.data?.bars[feed.data.bars.length - 1];
  const current = symbol ? quote(symbol) : undefined;
  const scope = `en ${accounts.length === 1 ? "esta cuenta" : `${accounts.length} cuentas juntas`}`;
  const complete = reasoning?.state === "ready" && reasoning.events.length === reasoning.events_total;
  const saved: Record<string, number> = {};
  for (const a of accounts) for (const [code, n] of Object.entries(a.rejections ?? {})) saved[code] = (saved[code] ?? 0) + n;
  const age = current ? now - Date.parse(current.received_at) : 0;
  // Only a working test without purchases explains what it waits for. The explained rule is the version under test.
  const empty = test.status === "running" && accounts.length > 0 && accounts.every((a) => a.buys === 0) && reasoning?.state === "ready";
  const hurdle = useLive<Hurdle>(empty && !test.main ? `${base}/hurdle` : null, 60_000);
  const cells = empty && test.main === v ? board ?? [] : [];
  const waiting = empty && waitingFor(cells, v === "all" ? hurdle.data : null);
  const origin = reasoning?.state === "ready" ? (reasoning.verified ? "rebuilt" : "saved") : undefined;
  return (
    <>
      {waiting ? <Waiting test={test} cells={cells} hurdle={hurdle.data} show={show} /> : <Quiet test={test} data={reasoning} version={v} />}
      <Soon test={test} />
      {test.status === "running" && <DailyLimit accounts={accounts} daily={detail.data?.daily} />}
      {(test.versions.length > 1 || test.capitals.length > 1) && <div className="row filters">
        <Select label="Versión del bot" value={v} onChange={setVersion}>{!test.main && <option value="all">Todas ({test.versions.length})</option>}{test.versions.map((id) => <option key={id} value={id}>{versionName(id)}</option>)}</Select>
        {test.capitals.length > 1 && <Select label="Cuenta" value={c} onChange={setCapital}><option value="all">Todos los tamaños</option>{test.capitals.map((n) => <option key={n} value={n}>{money(n, false, 0)}</option>)}</Select>}
      </div>}

      <div className="main">
        {symbol && (
          <Glass id="grafica" title={coinName(symbol)} className="chart-panel" aside={
            current ? <><Figure className="spot">{`$${price(current.mid)}`}</Figure> <span className="soft">{age > 90_000 ? <span className="attention">precio viejo de Robinhood: {whenText(current.received_at)}</span> : `Robinhood, hace ${Math.max(0, Math.round(age / 1000))} s`}</span></>
              : lastBar && <><Figure className="spot">{`$${price(lastBar.close)}`}</Figure> <span className="soft">precio de cierre, {whenText(new Date(lastBar.time + HOUR).toISOString())}</span></>}>
            <div className="coins" role="group" aria-label="Moneda" ref={coins}>
              <span className="thumb" aria-hidden />
              {symbols.map((s) => {
                const p = quote(s);
                return <button key={s} data-coin={s} aria-pressed={s === symbol} onClick={() => setCoin(s)}>{coinName(s)}{p && <small><Figure>{`$${price(p.mid)}`}</Figure></small>}</button>;
              })}
            </div>
            <div className="chart">
              {feed.data ? <VelaChart key={`${test.id} ${symbol} ${tools}`} tools={tools === "on"} bars={feed.data.bars} fills={fills} signals={chartSignals} look={LOOK} scene={scene} take={`${kind} ${v} ${scene?.end?.time} ${replay}`} />
                : <p className="empty" data-busy={test.accounts !== null && !feed.error}>{test.accounts === null ? "Los precios saldrán cuando la prueba guarde sus primeros datos." : feed.error ? "No se pudieron leer los precios. Se vuelve a intentar solo." : "Cargando precios."}</p>}
            </div>
            {kind && (
              <div className="row trace">
                <button className="play" onClick={() => { setDraw("on"); setReplay(replay + 1); }}><svg width="11" height="12" viewBox="0 0 11 12" aria-hidden><path d="M1 1v10l9-5z" fill="currentColor" /></svg>Ver cómo decide</button>
                <Choice label="Estrategia que dibuja" value={kind} options={kinds} onChange={setFamily} />
                {scene?.lines.map((l) => <span key={l.name} className="key" data-tint={l.tint}><i aria-hidden />{l.name}</span>)}
              </div>
            )}
            <Disclosure id="chart" label="Opciones de la gráfica">
              <div className="row chart-foot">
              <Switch checked={draw === "on"} onChange={(on) => setDraw(on ? "on" : "off")}>Mostrar el cursor</Switch>
              <Switch checked={tools === "on"} onChange={(on) => setTools(on ? "on" : "off")}>Herramientas de dibujo</Switch>
              <Switch checked={marks === "on"} onChange={(on) => setMarks(on ? "on" : "off")}>Marcar señales descartadas</Switch>
              <span className="faint">{fills.length ? `${plural(fills.length, "compra o venta marcada", "compras y ventas marcadas")}.` : "Todavía no hay compras ni ventas de esta moneda."} Velas de una hora, marcadas con la hora en que empiezan, en hora de Puerto Rico. Gráficas: <a href="https://velacharts.dev" target="_blank" rel="noreferrer">Vela</a>, de LuxAlgo.</span>
              </div>
            </Disclosure>
          </Glass>
        )}
        <Glass title="Resultado neto" source={accounts.length ? "saved" : undefined} className="results">
          {accounts.length ? <Results decisions={(filter) => { setAsk({ filter }); reveal("decisiones"); }} compare={(column) => { setSort(column); reveal("versiones"); }} accounts={accounts} scope={scope} skipped={complete ? new Set(skipped.map(signalKey)).size : null} />
            : <p className="empty" data-busy={!detail.error && !detail.data}>{detail.error ? "No se pudieron leer los resultados. Se vuelve a intentar solo." : detail.data ? "Saldrá cuando la prueba guarde sus primeros resultados." : "Cargando resultados."}</p>}
        </Glass>
      </div>

      <Glass title={test.ended ? "Qué pensó en su última hora" : "Qué está pensando"} source={origin} aside={reasoning?.as_of && <span className="soft">Evaluado: {reasoning.stale ? <span data-busy="true">{sentenceEnd(whenText(reasoning.as_of))} La hora nueva se está calculando</span> : whenText(reasoning.as_of)}</span>}>
        <Board data={reasoning} error={!!thinking.error} symbols={symbols} family={family} coin={symbol ?? ""} select={(f, s) => { setFamily(f); setCoin(s); }} />
      </Glass>

      <div className="split">
        <Glass title="Calendario"><Calendar key={test.id} testId={test.id} version={v} capital={c} show={show} fills={(allFills ?? []).filter((f) => (v === "all" || f.version === v) && (c === "all" || f.capital === Number(c)))} /></Glass>
        <Glass id="decisiones" title="Decisiones" source={reasoning?.logged ? "saved" : origin}><Decisions ask={ask} show={show} testId={test.id} data={reasoning} fills={allFills ?? []} version={v} saved={saved} /></Glass>
      </div>

      {sized.length > 1 && <Glass id="versiones" title="Versiones del bot" source="saved" aside={<span className="soft">Toca una para ver solo sus datos</span>}><Versions accounts={sized} selected={v} select={setVersion} sort={sort} setSort={setSort} /></Glass>}
    </>
  );
}

/** The published look. "claro" also exists in live.css and VelaChart. */
const LOOK: Look = "negro";

export default function Live({ tools }: { tools: (readonly [string, string])[] }) {
  const { data, error, updated } = useLive<{ tests: Test[] }>("/api/follow/tests", 10_000);
  const [id, setId] = useStored("qa.live.test", "");
  const good = useRef(new Map<string, Test>());
  // One failed read must not close panels or jump to another test: keep what was known and say it failed.
  const tests = (data?.tests ?? []).map((t) => {
    if (t.status !== "error") good.current.set(t.id, t);
    return t.status === "error" ? { ...(good.current.get(t.id) ?? t), status: t.status } : t;
  });
  const missing = !tests.some((t) => t.id === id) && good.current.get(id);
  const test = tests.find((t) => t.id === id) ?? (missing ? { ...missing, status: "error" as const } : tests[0]);
  return (
    <div className="live-root" lang="es" data-look={LOOK} onPointerMove={follow}>
      <Bar tests={tests} id={test?.id ?? ""} select={setId} tools={tools} updated={updated} error={!!error} />
      <main>
        {!test ? <p className="empty">{error ? "No hay conexión con el programa de la Mac. Se vuelve a intentar solo." : data ? "Todavía no hay pruebas." : "Buscando tus pruebas."}</p> : (
          <>
            <TestStatus key={`status ${test.id}`} test={test} />
            {test.kind === "paper" ? <PaperTest key={test.id} test={test} />
              : test.kind === "weekly" ? <Weekly key={test.id} test={test} look={LOOK} />
                : <Study key={test.id} test={test} />}
          </>
        )}
      </main>
    </div>
  );
}
