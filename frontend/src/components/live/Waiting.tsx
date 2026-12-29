import { pct, price } from "../../format";
import { coinName, dayHourText, duration, hourText, sentenceEnd, useNow, whenText, type Cell, type Hurdle, type Test } from "../../live";
import { Figure, Glass } from "./parts";

type Row = { symbol: string; now: string; goal: string; gap: string; share: number; met: boolean };

function Rows({ rows, show, columns }: { rows: Row[]; show: (symbol: string, from?: Element) => void; columns: [string, string] }) {
  return (
    <ul className="waiting">
      {rows.map((r) => (
        <li key={r.symbol}>
          <button onClick={(e) => show(r.symbol, e.currentTarget)} title={`Ver ${coinName(r.symbol)} en la gráfica`}>
            <b>{coinName(r.symbol)}</b>
            <span><small>{columns[0]}</small><Figure>{r.now}</Figure></span>
            <span><small>{columns[1]}</small><Figure>{r.goal}</Figure></span>
            <span className="gap" data-met={r.met}>{r.gap}</span>
            <i aria-hidden><i style={{ width: `${Math.max(2, Math.min(100, r.share * 100))}%` }} /></i>
          </button>
        </li>
      ))}
    </ul>
  );
}

function Looked({ test }: { test: Test }) {
  const now = useNow(10_000);
  const next = test.next_decision_at ? Date.parse(test.next_decision_at) - now : null;
  return <span className="soft">{test.as_of && `Miró por última vez: ${sentenceEnd(whenText(test.as_of))}`}{next !== null && next > 0 && ` Vuelve a mirar en ${duration(next)}.`}</span>;
}

/** What a working test without purchases is waiting for, from its own prices. Null when there is nothing exact to say. */
export function waitingFor(cells: Cell[], hurdle: Hurdle | null) {
  if (cells.some((c) => c.family === "CALMA" && c.verdict !== "no_data")) return "breakout" as const;
  const trend = cells.filter((c) => c.checks.some((x) => x.id === "sma200" && x.value && x.target));
  if (trend.length) return "average" as const;
  // Only when no signal could pay for its cost. Any other reason belongs in Decisiones.
  return hurdle?.available && hurdle.signals.length && hurdle.signals.every((s) => s.best < hurdle.need!) ? "cost" as const : null;
}

export default function Waiting({ test, cells, hurdle, show }: { test: Test; cells: Cell[]; hurdle: Hurdle | null; show: (symbol: string, from?: Element) => void }) {
  const kind = waitingFor(cells, hurdle);
  if (!kind) return null;
  if (kind === "average") {
    const rows = cells.flatMap((c) => {
      const check = c.checks.find((x) => x.id === "sma200");
      if (!check?.value || !check.target) return [];
      const others = c.checks.filter((x) => x.id !== "sma200"), n = others.filter((x) => x.pass).length;
      return [{
        symbol: c.symbol, now: `$${price(check.value)}`, goal: `$${price(check.target)}`, share: check.value / check.target, met: check.pass,
        gap: `${check.pass ? "Ya está por encima" : `Le falta subir ${pct(check.target / check.value - 1, 1, false)}`}. Cumple ${n} de las otras ${others.length} condiciones.`,
      }];
    }).sort((a, b) => b.share - a.share);
    const above = rows.filter((r) => r.met).length;
    return (
      <Glass title="Qué está esperando" aside={<Looked test={test} />}>
        <p>{above ? `${above} de ${rows.length} monedas están por encima de su promedio de 200 días. Compra cuando una de ellas cumpla también las otras condiciones.`
          : "Todavía no compra. Ninguna moneda está por encima de su promedio de 200 días, y esta regla solo compra cuando lo está."}</p>
        <Rows rows={rows} show={show} columns={["Precio", "Promedio de 200 días"]} />
      </Glass>
    );
  }
  if (kind === "breakout") {
    const rows = cells.flatMap((c) => {
      const [calm, high, average] = ["calm", "high72", "sma50"].map((id) => c.checks.find((x) => x.id === id));
      if (!calm || !high?.value || !high.target || !average?.target) return [];
      // It must pass both prices, so the higher one is the goal.
      const goal = Math.max(high.target, average.target), above = high.pass && average.pass;
      return [{
        symbol: c.symbol, now: `$${price(high.value)}`, goal: `$${price(goal)}`, share: high.value / goal, met: above && calm.pass, calm: calm.pass,
        gap: `${above ? "Ya pasó ese precio" : `Le falta subir ${pct(goal / high.value - 1, 1, false)}`}. ${calm.pass ? "Ya tuvo su calma." : "Todavía no ha estado en calma."}`,
      }];
    }).sort((a, b) => Number(b.calm) - Number(a.calm) || b.share - a.share);
    const ready = rows.filter((r) => r.calm).length;
    return (
      <Glass title="Qué está esperando" aside={<Looked test={test} />}>
        <p>Espera a que una moneda esté en calma y después suba por encima de su máximo de 3 días y de su promedio de 50 días. {ready ? `${ready} de ${rows.length} ya ${ready === 1 ? "tuvo" : "tuvieron"} su calma.` : "Ninguna ha estado en calma en las últimas 24 horas."}</p>
        <Rows rows={rows} show={show} columns={["Precio", "Precio que debe pasar"]} />
      </Glass>
    );
  }
  const { cost, need, since, signals } = hurdle!;
  return (
    <Glass title="Qué está esperando" aside={<Looked test={test} />}>
      <p>Todavía no compra porque operar le sale muy caro. Comprar y vender cuesta {pct(cost, 1, false)}, y su regla pide que el costo sea menos de una cuarta parte de la meta. Por eso necesita una meta de más de {pct(need, 1, false)}.</p>
      <Rows show={show} columns={["Meta de su última señal", "Meta que necesita"]} rows={signals.map((s) => ({
        symbol: s.symbol, now: pct(s.gain, 1, false), goal: pct(need, 1, false), share: s.gain / need!, met: false,
        gap: `Su meta más alta fue ${pct(s.best, 1, false)}. Última señal: ${whenText(s.at)}`,
      }))} />
      {since && <p className="faint">Cuenta las señales de compra guardadas desde el {sentenceEnd(dayHourText(since))} La meta es lo que el bot espera que suba el precio.</p>}
    </Glass>
  );
}

/** Before a weekly test starts: its three dates, so an empty tab says what comes next. */
export function Dates({ test, long }: { test: Test; long: (iso: string) => string }) {
  const now = useNow(60_000);
  const opens = Date.parse(test.start!) + 10.5 * 3_600_000;
  return (
    <Glass title="Qué está esperando">
      <p>{now < opens ? `Que abra la bolsa el ${long(test.start!)} a las ${hourText(new Date(opens).toISOString())} Faltan ${duration(opens - now)}.` : "Ya está midiendo los precios de esta semana. No enseña nada hasta tener el resultado completo."}</p>
      <ol className="dates">
        <li><b>{long(test.start!)}</b><span>Empieza a medir precios nuevos.</span></li>
        {test.next_update_at && <li><b>{long(test.next_update_at)}</b><span>Sale el primer resultado. Después, uno cada sábado.</span></li>}
        <li><b>{long(test.end!)}</b><span>Termina y se decide si pasó.</span></li>
      </ol>
    </Glass>
  );
}
