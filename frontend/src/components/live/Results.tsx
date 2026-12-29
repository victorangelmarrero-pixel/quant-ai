import { versionName } from "../../coinCharts";
import { NA, isNum, money, pct, tone } from "../../format";
import type { Account } from "../../live";
import { useGlide } from "../../motion";
import { Figure } from "./parts";

/** Averages stay empty until there is something to average. */
function summarize(accounts: Account[]) {
  const sum = (key: "net_usd" | "gross_usd" | "costs_usd" | "capital" | "buys" | "closed" | "wins" | "won_usd" | "losses" | "lost_usd") =>
    accounts.reduce((total, a) => total + a[key], 0);
  const net = sum("net_usd"), closed = sum("closed"), wins = sum("wins"), losses = sum("losses");
  return {
    net, pct: net / sum("capital"), gross: sum("gross_usd"), costs: sum("costs_usd"), buys: sum("buys"), closed,
    open: accounts.reduce((total, a) => total + a.open.length, 0),
    winRate: closed ? wins / closed : null,
    avgWin: wins ? sum("won_usd") / wins : null,
    avgLoss: losses ? sum("lost_usd") / losses : null,
    drawdown: Math.max(...accounts.map((a) => a.max_drawdown)),
  };
}

function Fact({ label, value, hint, onClick }: { label: string; value: string; hint: string; onClick: () => void }) {
  return <button onClick={onClick} title={hint}><span>{label}</span><Figure>{value}</Figure></button>;
}

type ResultsProps = { accounts: Account[]; skipped: number | null; scope: string; decisions: (filter: "trades" | "skipped") => void; compare: (column: Column) => void };

export function Results({ accounts, skipped, scope, decisions, compare }: ResultsProps) {
  const s = summarize(accounts);
  return (
    <>
      <p className="net"><Figure className={tone(s.net)}>{money(s.net, true)}</Figure></p>
      <p className="net-pct"><Figure className={tone(s.net)}>{pct(s.pct)}</Figure> <span className="soft">{scope}</span></p>
      <dl className="sum">
        <div><dt>Antes de comisiones</dt><dd><Figure>{money(s.gross, true)}</Figure></dd></div>
        <div><dt>Comisiones y deslizamiento</dt><dd><Figure>{money(s.costs ? -s.costs : 0)}</Figure></dd></div>
        <div className="total"><dt>Neto, lo que cuenta</dt><dd><Figure>{money(s.net, true)}</Figure></dd></div>
      </dl>
      <div className="facts">
        <Fact label="Compras" value={String(s.buys)} hint="Ver las compras y ventas" onClick={() => decisions("trades")} />
        <Fact label="Abiertas ahora" value={String(s.open)} hint="Ver las compras y ventas" onClick={() => decisions("trades")} />
        <Fact label="Cerradas" value={String(s.closed)} hint="Comparar versiones por operaciones cerradas" onClick={() => compare("closed")} />
        <Fact label="Aciertos" value={isNum(s.winRate) ? pct(s.winRate, 0, false) : NA} hint="Comparar versiones por aciertos" onClick={() => compare("winRate")} />
        <Fact label="Ganancia promedio" value={money(s.avgWin, true)} hint="Comparar versiones por ganancia promedio" onClick={() => compare("avgWin")} />
        <Fact label="Pérdida promedio" value={money(s.avgLoss)} hint="Comparar versiones por pérdida promedio" onClick={() => compare("avgLoss")} />
      </div>
      {skipped !== null && <button className="line" onClick={() => decisions("skipped")}>Señales descartadas, sin contar repetidas <b><Figure>{skipped.toLocaleString("en-US")}</Figure></b></button>}
    </>
  );
}

const COLUMNS = [
  ["pct", "Neto %"], ["net", "Neto $"], ["closed", "Cerradas"], ["winRate", "Aciertos"],
  ["avgWin", "Ganancia promedio"], ["avgLoss", "Pérdida promedio"], ["drawdown", "Caída máxima"],
] as const;
export type Column = (typeof COLUMNS)[number][0];

export function Versions({ accounts, selected, select, sort, setSort }: { accounts: Account[]; selected: string; select: (version: string) => void; sort: Column; setSort: (column: Column) => void }) {
  const rows = [...new Set(accounts.map((a) => a.version))]
    .map((version) => ({ version, ...summarize(accounts.filter((a) => a.version === version)) }))
    .sort((a, b) => (b[sort] ?? -Infinity) - (a[sort] ?? -Infinity) || versionName(a.version).localeCompare(versionName(b.version), "es"));
  const cell = (row: (typeof rows)[number], key: Column) =>
    key === "pct" ? pct(row.pct) : key === "closed" ? row.closed
      : key === "winRate" ? (row.winRate === null ? NA : pct(row.winRate, 0, false))
        : key === "drawdown" ? pct(row.drawdown, 2, false) : money(row[key], key !== "avgLoss");
  const body = useGlide<HTMLTableSectionElement>(rows.map((r) => r.version).join());
  return (
    <div className="table-scroll">
      <table className="versions">
        <thead><tr><th scope="col">Versión</th>{COLUMNS.map(([key, name]) => (
          <th key={key} scope="col" aria-sort={sort === key ? "descending" : undefined}><button onClick={() => setSort(key)}>{name}</button></th>))}</tr></thead>
        <tbody ref={body}>{rows.map((row) => (
          <tr key={row.version} data-row={row.version} data-on={row.version === selected} onClick={() => select(row.version === selected ? "all" : row.version)}>
            <th scope="row">
              <button aria-pressed={row.version === selected}>{versionName(row.version)}</button>
              {row.version === "validated" && <small>No opera hasta que una estrategia demuestre que gana.</small>}
            </th>
            {COLUMNS.map(([key]) => <td key={key} className={`fig ${key === "pct" || key === "net" ? tone(row[key]) : ""}`}>{cell(row, key)}</td>)}
          </tr>))}</tbody>
      </table>
    </div>
  );
}
