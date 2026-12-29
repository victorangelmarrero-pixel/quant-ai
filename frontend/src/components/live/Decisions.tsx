import { useEffect, useMemo } from "react";
import { versionName, type CoinFill } from "../../coinCharts";
import { money, price } from "../../format";
import { byCoin, coinName, dayHourText, list, plural, useKept, why, type Decision, type Reasoning } from "../../live";
import { Choice, Disclosure } from "./parts";

const FILTERS = { all: "Todo", trades: "Operaciones", skipped: "Descartadas" };
type Filter = keyof typeof FILTERS;
const TRADES = new Set(["buy", "sell"]);
const PAGE = 12;

type Row = Decision & { coins: string[] };

/** The same decision on several coins in the same hour reads as one line. */
function group(events: Decision[]) {
  const hours = new Map<string, Map<string, Row>>();
  for (const e of events) {
    const rows = hours.get(e.at) ?? new Map<string, Row>();
    hours.set(e.at, rows);
    // Versions place different stops for the same signal, so entry signals merge by coin and lose the exact range.
    const key = e.kind === "signal" ? `signal|${e.symbol}` : [e.kind, e.reason, e.versions, e.kind === "discarded" || e.id].join("|");
    const row = rows.get(key);
    if (!row) rows.set(key, { ...e, coins: [e.symbol] });
    else if (e.kind === "signal") Object.assign(row, { versions: [...new Set([...row.versions, ...e.versions])], stop: null, target: null });
    else row.coins.push(e.symbol);
  }
  return [...hours].map(([at, rows]) => ({ at, rows: [...rows.values()] }));
}

function sentence(row: Row, fills: CoinFill[]) {
  const coins = list([...row.coins].sort(byCoin).map(coinName));
  const fill = fills.find((f) => f.ts === row.at && f.symbol === row.symbol && f.side === row.kind && row.versions.includes(f.version));
  const at = fill ? ` a $${price(fill.price)}` : "";
  const range = row.stop != null && row.target != null ? ` Límite de pérdida $${price(row.stop)}, meta $${price(row.target)}.` : "";
  switch (row.kind) {
    case "buy": return [`Compró ${coins}${at}.`, "Se cumplieron todas las condiciones."];
    case "sell": return [`Vendió ${coins}${at}.`, why(row.reason) + (fill?.net_pnl_usd != null ? ` Una de sus cuentas, la de ${money(fill.capital, false, 0)}, cerró con ${money(fill.net_pnl_usd, true)} netos.` : "")];
    case "signal": return [`Señal de compra en ${coins}.`, `Pasa al filtro de costos y riesgo.${range}`];
    case "exit_order": return [`Decidió vender ${coins}.`, why(row.reason)];
    case "stay": return ["Siguió igual.", why(row.reason)];
    case "bracket": return [`Ajustó los límites de ${coins}.`, range.trim()];
    default: return [`${row.reason === "short_not_supported" ? "Señal de venta" : "Descartó comprar"} en ${coins}.`, why(row.reason)];
  }
}

/** Versions of one strategy see the same signal, so a signal counts once per strategy, coin and hour. */
export const signalKey = (e: Decision) => `${e.at}|${e.symbol}|${e.versions[0].split("-")[0]}`;

/** The bot also writes "min_order" for a purchase that another rule already stopped. That echo is not a reason. */
function withoutEchoes(events: Decision[]) {
  const stopped = new Set(events.flatMap((e) => (e.kind === "discarded" && e.reason !== "min_order" ? e.versions.map((v) => `${e.at}|${e.symbol}|${v}`) : [])));
  return events.filter((e) => e.kind !== "discarded" || e.reason !== "min_order" || !e.versions.every((v) => stopped.has(`${e.at}|${e.symbol}|${v}`)));
}

/** Why signals were discarded: distinct ones, rebuilt, next to the counts that the bot saved. */
function Reasons({ events, saved, picked, pick, complete }: { events: Decision[]; saved: Record<string, number>; picked: string; pick: (code: string) => void; complete: boolean }) {
  const distinct = new Map<string, Set<string>>();
  for (const e of events) if (e.kind === "discarded") distinct.set(e.reason, (distinct.get(e.reason) ?? new Set()).add(signalKey(e)));
  const codes = [...new Set([...Object.keys(saved), ...distinct.keys()])].sort((a, b) => (saved[b] ?? 0) - (saved[a] ?? 0));
  if (!codes.length) return null;
  return (
    <div className="reasons">
      <h3>Por qué descartó</h3>
      {codes.map((code) => (
        <button key={code} aria-pressed={picked === code} onClick={() => pick(picked === code ? "" : code)}>
          <span>{code === "short_not_supported" ? "Era señal de venta. El bot solo compra." : why(code)}</span>
          <small>
            {complete && <><b className="fig">{plural(distinct.get(code)?.size ?? 0, "señal distinta", "señales distintas")}</b></>}
            <b className="fig">{plural(saved[code] ?? 0, "rechazo", "rechazos")} sumando cuentas</b>
          </small>
        </button>
      ))}
      <p className="faint">Cada cuenta anota su propio rechazo, por eso una sola señal suma varios. Toca un motivo para ver sus señales.</p>
    </div>
  );
}

export type Ask = { filter: "trades" | "skipped" };

export default function Decisions({ testId, data, fills, version, saved, ask, show }: { ask: Ask | null; show: (symbol: string, from?: Element) => void; testId: string; data: Reasoning | null; fills: CoinFill[]; version: string; saved: Record<string, number> }) {
  const [filter, setFilter] = useKept<Filter>(`qa.live.filter.${testId}`, "all");
  const [shown, setShown] = useKept(`qa.live.shown.${testId}`, PAGE);
  const [reason, setReason] = useKept(`qa.live.reason.${testId}`, "");
  useEffect(() => {
    if (!ask) return;
    setFilter(ask.filter);
    setReason("");
    setShown(PAGE);
  }, [ask]);
  const all = data?.events;
  const events = useMemo(() => withoutEchoes(all ?? []), [all]);
  const echoes = (all?.length ?? 0) - events.length;
  // Hidden only while every one of them is an echo.
  const counts = echoes && !events.some((e) => e.reason === "min_order") ? Object.fromEntries(Object.entries(saved).filter(([code]) => code !== "min_order")) : saved;
  const hours = useMemo(() => group(events.filter((e) =>
    (version === "all" || e.versions.includes(version))
    && (!reason || (e.kind === "discarded" && e.reason === reason))
    && (filter === "all" || (filter === "trades" ? TRADES.has(e.kind) : e.kind === "discarded")))), [events, filter, version, reason]);
  if (data?.state !== "ready") {
    return <p className="empty">{data?.state === "unavailable" ? data.detail : "Las decisiones aparecerán cuando termine el cálculo de esta hora."}</p>;
  }
  const traded = fills.length > 0;
  return (
    <>
      <Choice label="Qué decisiones ver" value={filter} options={FILTERS} onChange={(f) => { setFilter(f); setReason(""); setShown(PAGE); }} />
      {filter !== "trades" && <Reasons events={events.filter((e) => version === "all" || e.versions.includes(version))} saved={counts} picked={reason} pick={(code) => { setReason(code); setFilter("skipped"); setShown(PAGE); }} complete={data.events.length === data.events_total} />}
      {!traded && filter !== "skipped" && <p className="note">El bot todavía no ha comprado ni vendido. Cuando lo haga, saldrá aquí y sobre la gráfica.</p>}
      {hours.length === 0 && filter !== "trades" && <p className="empty">Todavía no hay decisiones con este filtro.</p>}
      <ol className="timeline">
        {hours.slice(0, shown).map(({ at, rows }) => (
          <li key={at}>
            <h3><time dateTime={at}>{dayHourText(at)}</time></h3>
            <ul>
              {rows.map((row) => {
                const [what, because] = sentence(row, fills);
                return (
                  <li key={row.id} data-kind={row.kind}>
                    <span className="kind" aria-hidden />
                    <div>
                      <button className="go" title={`Ver ${coinName(row.symbol)} en la gráfica`} onClick={(e) => show(row.symbol, e.currentTarget)}>{what}</button> {because}
                      <Disclosure id={`${testId}.${row.id}`} label={plural(row.versions.length, "versión del bot", "versiones del bot")}>{row.versions.map(versionName).join(", ")}</Disclosure>
                    </div>
                  </li>
                );
              })}
            </ul>
          </li>
        ))}
      </ol>
      {hours.length > shown && <button className="pill" onClick={() => setShown(shown + PAGE)}>Ver horas anteriores</button>}
      {hours.length <= shown && data.events_total > data.events.length && <p className="faint">Se muestran las {data.events.length} más recientes de {data.events_total.toLocaleString("en-US")}.</p>}
    </>
  );
}
