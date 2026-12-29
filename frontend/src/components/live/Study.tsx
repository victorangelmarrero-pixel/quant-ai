import { useRef } from "react";
import { pct, price, tone } from "../../format";
import { FAMILIES, byCoin, coinName, plural, useKept, useLive, whenText, why, type StudyData, type StudyGroup, type Test } from "../../live";
import { Figure, Glass, Select } from "./parts";

const familyName = (id: string) => FAMILIES.find(([key]) => key === id)?.[1] ?? id;

function Outcome({ title, group }: { title: string; group: StudyGroup }) {
  return (
    <div>
      <dt>{title}</dt>
      <dd className="fig">{group.signals.toLocaleString("en-US")}</dd>
      {group.net_pct !== null && <small>Promedio neto <Figure className={tone(group.net_pct)}>{pct(group.net_pct)}</Figure>, ganan {pct(group.won, 0, false)}. Sale de {plural(group.counted, "señal", "señales")} sin repetir.</small>}
    </div>
  );
}

/** A finished study: what it wrote down about every signal, and why each one was discarded. */
export default function Study({ test }: { test: Test }) {
  const [family, setFamily] = useKept(`qa.live.study.family.${test.id}`, "");
  const [symbol, setSymbol] = useKept(`qa.live.study.symbol.${test.id}`, "");
  const [status, setStatus] = useKept(`qa.live.study.status.${test.id}`, "rejected");
  const [reason, setReason] = useKept(`qa.live.study.reason.${test.id}`, "");
  const query = new URLSearchParams({ family, symbol, status, reason });
  const ready = test.status !== "pending";
  const { data: fresh, error } = useLive<StudyData>(ready ? `/api/follow/studies/${test.id}?${query}` : null, 300_000);
  // The panels stay in place while another filter loads.
  const kept = useRef(fresh);
  if (fresh) kept.current = fresh;
  const data = kept.current;
  if (!ready) return null;
  return (
    <>
      <div className="row filters">
        <Select label="Estrategia" value={family} onChange={setFamily}><option value="">Todas</option>{FAMILIES.slice(0, 3).map(([id, name]) => <option key={id} value={id}>{name}</option>)}</Select>
        <Select label="Moneda" value={symbol} onChange={setSymbol}><option value="">Todas</option>{["BTC", "ETH", "SOL", "XRP", "DOGE", "ADA", "LINK", "LTC"].map((c) => `${c}/USD`).sort(byCoin).map((s) => <option key={s} value={s}>{coinName(s)}</option>)}</Select>
      </div>
      {!data ? <p className="empty">{error ? "No se pudo leer el registro. Se vuelve a intentar solo." : "Leyendo el registro."}</p>
        : !data.available ? <p className="empty">El registro detallado no está en la Mac.</p> : (
          <>
            <Glass title="Operadas contra descartadas" source="simulated">
              <dl className="facts outcomes">
                <Outcome title="Señales que operó" group={data.groups.executed} />
                <Outcome title="Señales que descartó" group={data.groups.rejected} />
              </dl>
              <p className="faint">Las descartadas no se compraron. Su promedio es lo que habría pasado con la misma entrada, stop, meta y costos. Muchas repiten una señal que seguía viva, y esas no entran en el promedio.</p>
            </Glass>
            <div className="split">
              <Glass title="Por qué las descartó" source="simulated">
                <div className="reasons">
                  {data.reasons.map((r) => (
                    <button key={r.code} aria-pressed={reason === r.code} onClick={() => { setReason(reason === r.code ? "" : r.code); setStatus("rejected"); }}>
                      <span>{why(r.code)}</span>
                      <small><b className="fig">{plural(r.signals, "señal", "señales")}</b>{r.net_pct !== null && <>habrían dado <Figure className={tone(r.net_pct)}>{pct(r.net_pct)}</Figure> neto en promedio ({r.counted.toLocaleString("en-US")} sin repetir)</>}</small>
                      <i aria-hidden style={{ width: `${(100 * r.signals) / data.groups.rejected.signals}%` }} />
                    </button>
                  ))}
                  <p className="faint">Una señal puede tener varios motivos, así que la suma pasa del total. Toca uno para ver sus señales.</p>
                </div>
              </Glass>
              <Glass title="Señales" source="simulated" aside={<span className="soft">{data.rows.length} más recientes de {data.total.toLocaleString("en-US")}</span>}>
                <Select label="Ver" value={status} onChange={(s) => { setStatus(s); setReason(""); }}><option value="rejected">Descartadas</option><option value="executed">Operadas</option><option value="">Todas</option></Select>
                {data.rows.length === 0 && <p className="empty">Ninguna señal con estos filtros.</p>}
                <ol className="signals">
                  {data.rows.map((r) => (
                    <li key={`${r.at}${r.symbol}${r.family}`}>
                      <b>{coinName(r.symbol)}, {familyName(r.family)}</b> <span className="faint">{whenText(r.at)}, a ${price(r.price)}</span>
                      <p>{r.status === "executed" ? "La operó." : `La descartó. ${r.reasons.map(why).join(" ")}`}</p>
                      {r.net_pct !== null && <p className="faint">{r.status === "executed" ? "Dio" : "Habría dado"} <Figure className={tone(r.net_pct)}>{pct(r.net_pct)}</Figure> neto.{r.exit && ` ${why(r.exit)}`}</p>}
                    </li>
                  ))}
                </ol>
              </Glass>
            </div>
          </>
        )}
    </>
  );
}
