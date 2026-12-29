import { useState } from "react";
import { FAMILIES, VERDICT, VERDICT_TEXT, byCoin, checkValue, coinName, needText, whenText, type Cell, type Reasoning } from "../../live";
import { IconSwap } from "../motion";
import { Disclosure, Figure } from "./parts";

type Props = {
  data: Reasoning | null; error: boolean; symbols: string[];
  family: string; coin: string; select: (family: string, coin: string) => void;
};

const passed = (cell: Cell) => cell.checks.filter((c) => c.pass).length;

function Lens({ cell, on, onSelect, name }: { cell?: Cell; on: boolean; onSelect: () => void; name: string }) {
  if (!cell) return <span className="lens lens-empty" aria-label={`${name}: sin datos`}>—</span>;
  const n = passed(cell);
  return (
    <button className="lens" data-verdict={cell.verdict} aria-pressed={on} onClick={onSelect}
      aria-label={`${name}: ${VERDICT[cell.verdict]}, se cumplen ${n} de ${cell.checks.length} condiciones`}>
      <span className="lens-fill" style={{ height: `${(n / cell.checks.length) * 100}%` }} />
      <span className="lens-count"><Figure>{String(n)}</Figure><small> de {cell.checks.length}</small></span>
      <span className="lens-verdict">{VERDICT[cell.verdict]}</span>
    </button>
  );
}

function Explain({ cell }: { cell: Cell }) {
  const family = FAMILIES.find(([id]) => id === cell.family)!;
  const total = cell.checks.length;
  const [at, setAt] = useState<string | null>(null);
  const hour = cell.history.find((h) => h.at === at);
  return (
    <div className="explain" aria-live="polite">
      <h3>{coinName(cell.symbol)} con {family[1]}</h3>
      <p className="soft">{family[2]}</p>
      <p className="verdict" data-verdict={cell.verdict}><b>{VERDICT[cell.verdict]}.</b> {cell.verdict === "sell" && cell.family.startsWith("trend200") ? "Se perdió la condición, así que vende si tenía Bitcoin." : VERDICT_TEXT[cell.verdict]}</p>
      <ul className="checks">
        {cell.checks.map((c) => (
          <li key={c.id} data-pass={c.pass}>
            <span className="check-mark" aria-hidden><IconSwap icons={["yes", "no"]} show={c.pass ? "yes" : "no"} /></span>
            <span>
              {c.label}
              <small>{c.pass ? "Se cumple" : "No se cumple"}. Ahora <b className="fig">{checkValue(c.id, c.value)}</b>, necesita {needText(c)}.</small>
            </span>
          </li>
        ))}
      </ul>
      <div className="hours" role="img" aria-label={`Condiciones cumplidas en las últimas ${cell.history.length} decisiones`}>
        {cell.history.map((h) => (
          <span key={h.at} data-verdict={h.verdict} data-on={h.at === at} onPointerEnter={() => setAt(h.at)} onClick={() => setAt(h.at)}>
            <i style={{ height: `${Math.max(6, (h.passed / total) * 100)}%` }} />
          </span>
        ))}
      </div>
      <p className="faint">{hour ? <><b>{whenText(hour.at)}:</b> {hour.passed} de {total}, {VERDICT[hour.verdict].toLowerCase()}.</> : <>Condiciones cumplidas en cada {cell.family.startsWith("trend200") ? "día" : "hora"}. Pasa el cursor por las barras.</>}</p>
    </div>
  );
}

function Provenance({ data }: { data: Reasoning }) {
  const v = data.verified;
  if (!v) return <p>Esta prueba guarda cada decisión con sus números. Aquí salen tal como los guardó.</p>;
  if (data.logged) return <p>Las señales, compras y ventas salen como las guardó la prueba. Las condiciones se recalculan con sus mismos precios y coinciden con esas señales.</p>;
  const wrong = [!v.counts && "la cantidad de señales descartadas", !v.fills && "las compras y ventas"].filter(Boolean).join(" ni ");
  return (
    <p className={wrong ? "note attention" : undefined}>
      {wrong
        ? `Atención: este recálculo no coincide con ${wrong} que guardó el bot. Tómalo solo como referencia.`
        : "Recalculado con las mismas reglas y precios que usó el bot, y coincide con lo que él guardó."}{" "}
      La prueba guarda cuántas señales descarta, pero no la hora ni la moneda. Por eso se recalculan aquí.
    </p>
  );
}

export default function Board({ data, error, symbols, family, coin, select }: Props) {
  if (!data || data.state !== "ready") {
    return (
      <p className="empty" data-busy={!error && data?.state !== "unavailable"}>
        {error ? "Sin conexión con el programa. Se vuelve a intentar solo."
          : data?.state === "unavailable" ? data.detail
            : "Calculando el razonamiento de la última hora. Puede tardar unos minutos."}
      </p>
    );
  }
  const coins = [...symbols].sort(byCoin);
  const find = (f: string, s: string) => data.board.find((c) => c.family === f && c.symbol === s);
  if (!data.board.length) return <p className="empty">{data.detail ?? "Todavía no ha tomado su primera decisión."}</p>;
  const selected = find(family, coin) ?? data.board[0];
  return (
    <>
      <div className="board-wrap">
        <div className="board-scroll">
          <table className="board">
            <thead><tr><td />{coins.map((s) => <th key={s} scope="col">{coinName(s)}</th>)}</tr></thead>
            <tbody>
              {FAMILIES.filter(([id]) => data.board.some((c) => c.family === id)).map(([id, label]) => (
                <tr key={id}>
                  <th scope="row">{label}</th>
                  {coins.map((s) => (
                    <td key={s}><Lens cell={find(id, s)} name={`${coinName(s)}, ${label}`} on={selected?.family === id && selected.symbol === s} onSelect={() => select(id, s)} /></td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {selected && <Explain key={`${selected.family} ${selected.symbol}`} cell={selected} />}
      </div>
      {data.verified && !(data.verified.counts && data.verified.fills) ? <Provenance data={data} />
        : <Disclosure id="how" label="Cómo se calcula"><Provenance data={data} /></Disclosure>}
    </>
  );
}
