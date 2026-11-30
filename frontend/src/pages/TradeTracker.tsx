import { Fragment, ReactNode, useEffect, useState } from "react";
import { Chip, Empty, ErrorBox, Loading, Panel, Stat, useFetch } from "../components/ui";
import { money, NA, num, pct, price, tone } from "../format";
import { PHASE7, Source, TRADE_SOURCES, Trade, TradeDetail, TradeLeg, tradeTime, Zone } from "../trades";

const REFRESH = 30_000;
const PAGE_SIZE = 50;
const linkedTrade = () => new URLSearchParams(location.hash.split("?")[1]).get("trade");

const columns = [
  ["entry_ts", "Entry"], ["exit_ts", "Exit"], ["portfolio", "Portfolio"], ["capital", "Capital"],
  ["strategy", "Strategy"], ["asset", "Asset"], ["direction", "Direction"], ["source", "Source"],
  ["outcome", "Outcome"], ["net_pnl_usd", "Net P&L"], ["cost_usd", "Costs"],
] as const;
type Sort = (typeof columns)[number][0];
type Summary = {
  count: number; closed: number; open: number; wins: number; losses: number; breakeven: number;
  win_rate: number | null; net_pnl_usd: number; cost_usd: number;
};
type Trades = {
  available: boolean;
  journal: { head: string; count: number } | null;
  items: Trade[];
  total: number;
  options: Record<"portfolio" | "capital" | "strategy" | "asset", (string | number)[]>;
  summaries: Record<Source, Summary>;
};
type Verification = {
  chain: { status: "verified" | "failed" | "unavailable"; count: number | null; head: string | null; anchors_checked: number | null };
  reconciliation: { status: "passed" | "failed" | "unavailable"; portfolios: number | null; error_count: number | null; errors: string[] };
};

function Integrity({ journal }: { journal: Trades["journal"] }) {
  const { data, error, loading } = useFetch<Verification>(`${PHASE7}/verify`, REFRESH);
  const chain = data?.chain;
  const reconciliation = data?.reconciliation;
  if (error || !chain || !reconciliation) return <Chip>{loading && !error ? "Checking integrity" : "Integrity unavailable"}</Chip>;
  if (chain.status === "failed") return <Chip color="red">Journal verification failed</Chip>;
  if (chain.status === "unavailable") return <Chip>Journal unavailable</Chip>;
  if (journal && chain.head !== journal.head) return <Chip color="amber">Journal changed · awaiting refresh</Chip>;
  const label = reconciliation.status === "passed" ? "Reconciled"
    : reconciliation.status === "failed" ? "Reconciliation failed" : "Reconciliation unavailable";
  return (
    <details className="relative">
      <summary className="cursor-pointer list-none">
        <Chip color={reconciliation.status === "failed" ? "red" : reconciliation.status === "passed" ? "green" : "amber"}>
          Chain verified · {label} ▾
        </Chip>
      </summary>
      <div className="absolute right-0 z-20 w-96 max-w-[85vw] bg-raise border border-line2 p-3 shadow-xl">
        <p>{chain.count} records · {chain.anchors_checked} anchors checked</p>
        <p className="num break-all">Head {chain.head}</p>
        <p>{reconciliation.portfolios ?? NA} portfolios reconciled · {reconciliation.error_count ?? NA} discrepancies</p>
        {reconciliation.errors.length > 0 && (
          <ul className="mt-1 max-h-40 overflow-y-auto space-y-1">
            {reconciliation.errors.map((message, index) => <li key={index} className="break-words">{message}</li>)}
          </ul>
        )}
      </div>
    </details>
  );
}

function SourceSummary({ source, totals }: { source: Source; totals: Summary }) {
  return (
    <Panel title={source === "forward" ? "Forward paper totals" : TRADE_SOURCES[source]}>
      <div className="flex flex-wrap">
        <Stat label="Trades" value={totals.count} sub={`${totals.closed} closed · ${totals.open} open`} />
        <Stat label="Net realized P&L" value={money(totals.net_pnl_usd, true)} tone={tone(totals.net_pnl_usd)} />
        <Stat label="Wins / Losses" value={`${totals.wins} / ${totals.losses}`} sub={`${totals.breakeven} breakeven`} />
        <Stat label="Win rate" value={pct(totals.win_rate, 1, false)} />
        <Stat label="Recorded costs" value={money(totals.cost_usd, false, 4)} />
      </div>
    </Panel>
  );
}

function Field({ name, children }: { name: string; children: ReactNode }) {
  return <label className="grid gap-1 text-xs text-mute">{name}{children}</label>;
}

function Select({ name, value, onChange, options }: {
  name: string; value: string; onChange: (value: string) => void; options: [string, string][];
}) {
  return (
    <Field name={name}>
      <select className="input min-w-0" value={value} onChange={(event) => onChange(event.target.value)}>
        <option value="">All</option>
        {options.map(([id, label]) => <option key={id} value={id}>{label}</option>)}
      </select>
    </Field>
  );
}

function TradeLegDetail({ title, leg, zone }: { title: string; leg: TradeLeg; zone: Zone }) {
  const fill = leg.fill.payload;
  return (
    <div className="min-w-0 border border-line p-2">
      <h3 className="font-semibold mb-2">{title}</h3>
      <dl className="grid grid-cols-2 xl:grid-cols-3 gap-2">
        {([
          ["Simulated time", tradeTime(fill.fill_ts, zone)], ["Execution price", price(fill.simulated_price)],
          ["Observed price", price(fill.observed_price)], ["Signal time", tradeTime(fill.signal_ts, zone)],
          ["Submitted time", tradeTime(fill.submit_ts, zone)], ["Reason", fill.reason.replaceAll("_", " ")],
          ["Quantity", num(fill.quantity, 8)], ["Allocated capital", money(fill.capital_allocated_usd)],
          ["Stop loss", price(fill.stop)], ["Take profit", price(fill.take_profit)],
          ["Price basis", fill.price_basis], ["Quote source", fill.quote_source],
          ["Raw bid", price(fill.original_bid)], ["Raw ask", price(fill.original_ask)],
          ["Quote received", tradeTime(fill.quote_ts, zone)],
          ["Balance before", money(fill.balance_before, false, 4)], ["Balance after", money(fill.balance_after, false, 4)],
          ["Config version", fill.config_version], ["Cost version", fill.cost_version ?? NA],
          ["Flags", fill.flags?.join(", ") || NA],
        ] as const).map(([name, value]) => (
          <div key={name}><dt className="text-mute">{name}</dt><dd className="num break-words">{value}</dd></div>
        ))}
      </dl>
      <p className="mt-2 break-all text-mute">Config digest <span className="num">{fill.config_digest}</span></p>
      <div className="mt-2">
        {([
          ["Signal observation", leg.signal_observation], ["Execution observation", leg.observation],
          ["Signal", leg.signal], ["Order", leg.order], ["Fill", leg.fill], ["Accounting snapshot", leg.accounting],
        ] as const).map(([name, record]) => (
          <RecordDetail key={name} name={name} record={record} />
        ))}
      </div>
    </div>
  );
}

function RecordDetail({ name, record }: { name: string; record: object | null }) {
  if (!record) return <p className="text-mute">{name} · no linked record</p>;
  return (
    <details>
      <summary className="cursor-pointer text-info">{name} · payload and hashes</summary>
      <pre className="mt-1 max-h-64 overflow-auto bg-bg p-2 text-xs">{JSON.stringify(record, null, 2)}</pre>
    </details>
  );
}

function Details({ id, zone }: { id: string; zone: Zone }) {
  const { data, error, reload } = useFetch<TradeDetail>(`${PHASE7}/trades/${encodeURIComponent(id)}`, REFRESH);
  if (error) return <ErrorBox message={error} retry={reload} />;
  if (!data) return <Loading label="Loading trade records" />;
  return (
    <div className="grid gap-2 text-xs">
      <div className="flex flex-wrap gap-x-5 gap-y-1">
        <strong>{data.asset} · {data.portfolio} · {data.source_label}</strong>
        <span>Gross {money(data.gross_pnl_usd, true, 4)}</span>
        <span>Net {money(data.net_pnl_usd, true, 4)}</span>
        {Object.entries(data.costs).map(([key, value]) => (
          <span key={key} className="capitalize">{key.replace("_usd", "")} {money(value, false, 4)}</span>
        ))}
      </div>
      <RecordDetail name="Opening balance" record={data.opening} />
      <div className="grid gap-2 lg:grid-cols-2">
        <TradeLegDetail title="Entry" leg={data.entry} zone={zone} />
        {data.exit ? <TradeLegDetail title="Exit" leg={data.exit} zone={zone} /> : <p className="text-mute">Position open.</p>}
      </div>
      {data.bracket_updates.map(({ signal, observation }, index) => (
        <div key={signal.event_id}>
          <RecordDetail name={`Bracket update ${index + 1}`} record={signal} />
          <RecordDetail name="Bracket observation" record={observation} />
        </div>
      ))}
    </div>
  );
}

export default function TradeTracker() {
  const [filters, setFilters] = useState<Record<string, string>>({});
  const [sort, setSort] = useState<Sort>("entry_ts");
  const [order, setOrder] = useState<"asc" | "desc">("desc");
  const [page, setPage] = useState(1);
  const [expanded, setExpanded] = useState<string | null>(null);
  const [linked, setLinked] = useState(linkedTrade);
  const [zone, setZone] = useState<Zone>(() => localStorage.getItem("qa.tradeZone") === "America/Puerto_Rico" ? "America/Puerto_Rico" : "UTC");
  const [exportError, setExportError] = useState("");
  const [exporting, setExporting] = useState(false);
  useEffect(() => {
    const read = () => setLinked(linkedTrade());
    window.addEventListener("hashchange", read);
    return () => window.removeEventListener("hashchange", read);
  }, []);
  const params = new URLSearchParams(Object.entries(filters).filter(([, value]) => value));
  params.set("sort", sort);
  params.set("order", order);
  const path = `${PHASE7}/trades?${params}&page=${page}&limit=${PAGE_SIZE}`;
  const trades = useFetch<Trades>(path, REFRESH);
  const data = trades.dataPath === path && !trades.error ? trades.data : null;
  const maxPage = Math.max(1, Math.ceil((data?.total ?? 0) / PAGE_SIZE));
  const setFilter = (name: string, value: string) => {
    setFilters({ ...filters, [name]: value });
    setPage(1);
  };
  const setSorting = (key: Sort) => {
    setOrder(sort === key && order === "desc" ? "asc" : "desc");
    setSort(key);
    setPage(1);
  };
  const dismissLink = () => {
    setLinked(null);
    history.replaceState(null, "", "#trade-tracker");
  };

  async function download(format: "csv" | "json") {
    setExportError("");
    setExporting(true);
    try {
      const response = await fetch(`${PHASE7}/trades/export?${params}&format=${format}`);
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const url = URL.createObjectURL(await response.blob());
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = `phase7-trades.${format}`;
      anchor.click();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (error) {
      setExportError(`Export failed (${error instanceof Error ? error.message : "unavailable"})`);
    } finally {
      setExporting(false);
    }
  }

  const contexts = Object.keys(TRADE_SOURCES) as Source[];
  return (
    <div className="flex h-full min-h-0">
      <div className="flex-1 min-w-0 overflow-auto p-3 space-y-3">
        <Panel title="Trade Tracker" right={<Integrity journal={data?.journal ?? null} />}>
          <div className="p-3 flex flex-wrap items-end gap-3">
            <Field name="Search trades">
              <input className="input" type="search" value={filters.q ?? ""} maxLength={200} placeholder="Asset, reason, trade ID…" onChange={(event) => setFilter("q", event.target.value)} />
            </Field>
            {(["portfolio", "capital", "strategy", "asset"] as const).map((key) => (
              <Select key={key} name={key[0].toUpperCase() + key.slice(1)} value={filters[key] ?? ""}
                onChange={(value) => setFilter(key, value)}
                options={(trades.data?.options[key] ?? []).map((value) => [String(value), key === "capital" ? money(value) : String(value)])} />
            ))}
            <Select name="Direction" value={filters.direction ?? ""} onChange={(v) => setFilter("direction", v)} options={[["long", "Long"], ["short", "Short"]]} />
            <Select name="Outcome" value={filters.outcome ?? ""} onChange={(v) => setFilter("outcome", v)}
              options={[["win", "Win"], ["loss", "Loss"], ["breakeven", "Breakeven"], ["open", "Open"]]} />
            <Select name="Source" value={filters.source ?? ""} onChange={(v) => setFilter("source", v)}
              options={contexts.map((source) => [source, TRADE_SOURCES[source]])} />
            {(["start", "end"] as const).map((key) => (
              <Field key={key} name={key === "start" ? "Entry from (UTC)" : "Entry through (UTC)"}>
                <input type="date" className="input" value={filters[key] ?? ""} onChange={(event) => setFilter(key, event.target.value)} />
              </Field>
            ))}
            <Field name="Display time">
              <select className="input" value={zone} onChange={(event) => {
                const next = event.target.value as Zone;
                setZone(next);
                localStorage.setItem("qa.tradeZone", next);
              }}>
                <option value="UTC">UTC</option>
                <option value="America/Puerto_Rico">Puerto Rico</option>
              </select>
            </Field>
            <button className="btn" onClick={() => { setFilters({}); setPage(1); }}>Clear filters</button>
            <div className="flex gap-2 ml-auto">
              <button className="btn" disabled={exporting || !data?.available} onClick={() => download("csv")}>Export CSV</button>
              <button className="btn" disabled={exporting || !data?.available} onClick={() => download("json")}>Export JSON</button>
            </div>
          </div>
          {exportError && <p role="alert" className="px-3 pb-2 text-down">{exportError}</p>}
        </Panel>

        {linked && <Panel title="Selected trade" right={<button className="btn" onClick={dismissLink}>Close</button>}>
          <div className="p-3"><Details key={linked} id={linked} zone={zone} /></div>
        </Panel>}

        {trades.error ? <ErrorBox message={trades.error} retry={trades.reload} /> : !data ? <Loading label="Loading trades" /> : (
          <>
            {data.available && contexts.filter((source) => filters.source ? source === filters.source : source === "forward" || data.summaries[source].count > 0)
              .map((source) => <SourceSummary key={source} source={source} totals={data.summaries[source]} />)}
            <Panel title="Simulated trades" right={<span>{data.total} matching · {zone === "UTC" ? "UTC" : "Puerto Rico"}</span>}>
              {!data.items.length ? (
                <Empty title={!data.available ? "Phase 7 journal unavailable" : "No trades match"}>
                  {data.available ? "Adjust the filters to see more trades." : "Records appear after a journal is available."}
                </Empty>
              ) : (
                <div className="overflow-auto">
                  <table className="tbl whitespace-nowrap">
                    <thead><tr><th aria-label="Trade details" />{columns.map(([key, label]) => (
                      <th key={key} aria-sort={key === sort ? order === "asc" ? "ascending" : "descending" : "none"}>
                        <button className="hover:text-ink" onClick={() => setSorting(key)}>{label}{key === sort ? order === "asc" ? " ↑" : " ↓" : ""}</button>
                      </th>
                    ))}</tr></thead>
                    <tbody>
                      {data.items.map((trade) => (
                        <Fragment key={trade.trade_id}>
                          <tr>
                            <td><button className="btn !px-1.5" aria-label={`Details for ${trade.asset}, ${trade.portfolio}, ${tradeTime(trade.entry_ts, zone)}`} aria-expanded={expanded === trade.trade_id} onClick={() => setExpanded(expanded === trade.trade_id ? null : trade.trade_id)}>
                              {expanded === trade.trade_id ? "▾" : "▸"}
                            </button></td>
                            <td className="num">{tradeTime(trade.entry_ts, zone)}</td><td className="num">{tradeTime(trade.exit_ts, zone)}</td>
                            <td>{trade.portfolio}</td><td className="num">{money(trade.capital)}</td>
                            <td>{trade.strategy}</td><td>{trade.asset}</td><td className="capitalize">{trade.direction}</td>
                            <td>{trade.source_label}</td><td className="capitalize">{trade.outcome}</td>
                            <td className={`num font-medium ${tone(trade.net_pnl_usd)}`}>{money(trade.net_pnl_usd, true, 4)}</td>
                            <td className="num">{money(trade.cost_usd, false, 4)}</td>
                          </tr>
                          {expanded === trade.trade_id && (
                            <tr><td colSpan={columns.length + 1} className="whitespace-normal"><Details id={trade.trade_id} zone={zone} /></td></tr>
                          )}
                        </Fragment>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
              <div className="flex gap-2 items-center justify-end p-2 border-t border-line text-xs">
                <button className="btn" disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous</button>
                <span>Page {page} of {maxPage}</span>
                <button className="btn" disabled={page >= maxPage} onClick={() => setPage(page + 1)}>Next</button>
              </div>
            </Panel>
          </>
        )}
      </div>
    </div>
  );
}
