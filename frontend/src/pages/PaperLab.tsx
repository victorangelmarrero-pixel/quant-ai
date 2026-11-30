import { useState } from "react";
import Plot, { PALETTE } from "../components/Plot";
import { Chip, Loading, Panel, useFetch } from "../components/ui";
import { money, num, pct, price, utcTime } from "../format";

const API = "/api/phase7";
const REFRESH = 30_000;
const CAPITALS = [100, 250, 500, 1000, 5000];
const BENCHMARKS = [
  ["SPY_total_return", "SPY total return"],
  ["cash", "Cash"],
  ["equal_weight_buy_and_hold", "BTC + ETH buy-and-hold"],
] as const;

type Portfolio = {
  id: string; capital: number; variant: string; classification: string;
  status: string; equity: number; net_return: number; max_drawdown: number; trades: number;
};
type Fill = {
  ts: string; symbol: string; kind: "open" | "close"; qty: number; fill_price: number;
  cost_usd: number; reason: string; quote_source: string; quote_received_at?: string | null;
};
type Detail = Portfolio & { equity_curve: { ts: string; equity: number }[]; ledger: Fill[] };
type Benchmark = {
  available: boolean; start: string; end: string; method: string;
  benchmarks: Record<string, { net_return?: number; status?: string }>;
  portfolios: Record<string, Record<string, number>>;
};
type Quote = {
  symbol: string; bid: number; ask: number; spread_bps: number; age_seconds: number; stale: boolean;
  coinbase: { close: number; timeframe: string; snapshot: boolean; age_seconds: number; stale: boolean; mid_difference_bps: number } | null;
};

function PortfolioDetail({ id, excess }: { id: string; excess?: Record<string, number> }) {
  const { data, error } = useFetch<Detail>(`${API}/portfolios/${encodeURIComponent(id)}`, REFRESH);
  if (error) return <p className="p-3 text-down">Portfolio details unavailable.</p>;
  if (!data) return <Loading />;
  return (
    <div className="p-3 grid gap-3">
      <Plot height={210} data={[{
        type: "scatter", mode: "lines", name: "Equity", line: { color: PALETTE[0] },
        x: data.equity_curve.map((row) => row.ts), y: data.equity_curve.map((row) => row.equity),
        hovertemplate: "$%{y:.2f}<extra></extra>",
      }]} />
      {excess && <div className="flex flex-wrap gap-4 text-xs text-mute">
        {BENCHMARKS.map(([key, label]) => <span key={key}>Excess vs {label} {pct(excess[key])}</span>)}
      </div>}
      <details>
        <summary className="cursor-pointer text-sm">Trade ledger · {data.ledger.length} fills</summary>
        {data.ledger.length === 0 ? <p className="py-2 text-mute">No fills recorded.</p> : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="text-mute"><tr>{["UTC", "Symbol", "Side", "Quantity", "Fill price", "Cost", "Reason", "Quote source"].map(
                (label) => <th key={label} className="p-2 font-medium">{label}</th>,
              )}</tr></thead>
              <tbody>{data.ledger.map((fill, i) => (
                <tr key={i} className="border-t border-line">
                  <td className="p-2 whitespace-nowrap">{utcTime(fill.ts)}</td><td>{fill.symbol}</td>
                  <td>{fill.kind === "open" ? "Buy" : "Sell"}</td><td className="num">{num(fill.qty, 8)}</td>
                  <td className="num">{price(fill.fill_price)}</td><td className="num">{money(fill.cost_usd)}</td>
                  <td>{fill.reason.replaceAll("_", " ")}</td>
                  <td title={fill.quote_received_at ?? undefined}>{fill.quote_source}</td>
                </tr>
              ))}</tbody>
            </table>
          </div>
        )}
      </details>
    </div>
  );
}

export default function PaperLab() {
  const books = useFetch<{ available: boolean; label: string; as_of: string; portfolios: Portfolio[] }>(`${API}/portfolios`, REFRESH);
  const health = useFetch<{ available: boolean; label: string; status: string; heartbeat?: string; reason?: string }>(`${API}/health`, REFRESH);
  const comparison = useFetch<Benchmark>(`${API}/benchmarks`, REFRESH);
  const quotes = useFetch<{ available: boolean; quotes: Quote[] }>(`${API}/quotes`, REFRESH);
  const [selected, setSelected] = useState<string | null>(null);
  const benchmark = !comparison.error && comparison.data?.available && comparison.data.end === books.data?.as_of
    ? comparison.data : null;

  return (
    <div className="h-full overflow-y-auto p-3 text-sm">
      <div className="grid gap-3">
        <Panel title="Paper Lab" right={(books.data?.label || health.data?.label) && <Chip color="blue">{books.data?.label ?? health.data?.label}</Chip>}>
          <div className="p-3 text-mute flex flex-wrap gap-x-5 gap-y-1">
            <span>Worker {health.error || !health.data?.available ? "unavailable" : health.data.status}</span>
            {health.data?.heartbeat && <span>Heartbeat <time dateTime={health.data.heartbeat}>{utcTime(health.data.heartbeat)} UTC</time></span>}
            {books.data?.as_of && <span>Committed through {utcTime(books.data.as_of)} UTC</span>}
            {health.data?.reason && <span>{health.data.reason}</span>}
          </div>
        </Panel>
        <div className="grid gap-3 lg:grid-cols-2">
          <Panel title="Benchmark comparison" bodyClass="p-3">
            {comparison.error ? <span className="text-down">Benchmark comparison unavailable.</span>
              : benchmark ? <>
                <p className="text-xs text-mute" title={benchmark.method}>{utcTime(benchmark.start)} to {utcTime(benchmark.end)} UTC</p>
                <dl className="grid gap-1 mt-2">
                  {BENCHMARKS.map(([key, label]) => <div key={key} className="flex justify-between gap-2">
                    <dt>{label}</dt><dd className="num">{benchmark.benchmarks[key]?.net_return == null
                      ? benchmark.benchmarks[key]?.status ?? "Unavailable" : pct(benchmark.benchmarks[key].net_return)}</dd>
                  </div>)}
                </dl>
              </> : <span className="text-mute">{comparison.loading ? "Loading comparison…" : "No report for the current checkpoint."}</span>}
          </Panel>
          <Panel title="Robinhood vs Coinbase" bodyClass="p-3">
            {quotes.error ? <span className="text-down">Quote comparison unavailable.</span>
              : quotes.data?.available ? <ul className="grid gap-2">
                {quotes.data.quotes.map((quote) => <li key={quote.symbol}>
                  <div className="flex items-center gap-2 flex-wrap">
                    <span>{quote.symbol}</span><span className="num">{price(quote.bid)} / {price(quote.ask)}</span>
                    <span className="text-mute">Spread {num(quote.spread_bps)} bps</span>
                    <Chip color={quote.stale ? "amber" : "green"}>{quote.stale ? "Stale" : "Fresh"} · {num(quote.age_seconds, 0)}s</Chip>
                  </div>
                  <p className="text-xs text-mute mt-1">{quote.coinbase
                    ? `Coinbase ${quote.coinbase.timeframe} ${quote.coinbase.snapshot ? "snapshot" : "candle"} close ${price(quote.coinbase.close)} · Mid difference ${num(quote.coinbase.mid_difference_bps)} bps · ${quote.coinbase.stale ? "Stale at collection" : "Age at collection"} ${num(quote.coinbase.age_seconds, 0)}s`
                    : "No completed Coinbase reference at collection."}</p>
                </li>)}
              </ul> : <span className="text-mute">{quotes.loading ? "Loading quotes…" : "No quote snapshots collected."}</span>}
          </Panel>
        </div>
        {books.error ? <Panel bodyClass="p-3 text-down">Paper portfolios unavailable.</Panel>
          : !books.data && books.loading ? <Loading />
          : !books.data?.available ? <Panel bodyClass="p-3 text-mute">No Phase 7 paper run recorded.</Panel>
          : CAPITALS.map((capital) => {
            const portfolios = books.data!.portfolios.filter((book) => book.capital === capital);
            if (!portfolios.length) return null;
            return <Panel key={capital} title={`${money(capital, false, 0)} starting capital`}>
              {portfolios.map((book) => <div key={book.id} className="border-b border-line last:border-b-0">
                <button type="button" aria-expanded={selected === book.id} onClick={() => setSelected(selected === book.id ? null : book.id)}
                  className="w-full flex items-center flex-wrap gap-x-4 gap-y-1 text-left px-3 py-2 hover:bg-raise">
                  <span className="min-w-52">{book.variant}</span>
                  <Chip color={book.classification === "EXPERIMENTAL" ? "amber" : "blue"}>{book.classification}</Chip>
                  <span className="text-mute">{book.status}</span>
                  <span className="ml-auto num">{money(book.equity)} equity</span>
                  <span className="num">{pct(book.net_return)} return</span>
                  <span className="num">{pct(book.max_drawdown, 2, false)} drawdown</span>
                  <span className="num">{book.trades} trades</span>
                </button>
                {selected === book.id && <PortfolioDetail key={book.id} id={book.id} excess={benchmark?.portfolios[book.id]} />}
              </div>)}
            </Panel>;
          })}
      </div>
    </div>
  );
}
