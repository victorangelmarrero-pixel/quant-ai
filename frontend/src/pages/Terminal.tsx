import { useEffect, useMemo, useState } from "react";
import { post } from "../api";
import CandleChart, { Bar, Indicators, Level, Marker, Ohlc } from "../components/CandleChart";
import { IconSwap, Pop, SearchField } from "../components/motion";
import { Chip, Details, Empty, ErrorBox, Freshness, Loading, Panel, Seg, Splitter, Stat, useFetch, useInterval, useSize } from "../components/ui";
import { NA, isNum, money, num, pct, price, shortTime, tone, utcTime } from "../format";
import { useApp } from "../state";
import { PHASE7, TradeMarker, TradeMarkers } from "../trades";

const TFS = ["1m", "5m", "1h", "1d"] as const;
const TF_LABEL: Record<string, string> = { "1m": "1m", "5m": "5m", "1h": "1H", "1d": "1D" };
const CLASS_LABEL: Record<string, string> = { equity: "Stocks", etf: "ETFs", crypto: "Crypto", leveraged_etf: "Leveraged" };
const NO_EXECUTIONS: TradeMarker[] = [];
const portfolioKey = (row: Pick<TradeMarker, "source" | "portfolio">) => JSON.stringify([row.source, row.portfolio]);
const QUOTE_MAX_AGE_SECONDS = 60;
const AST_TIME = new Intl.DateTimeFormat("en-PR", {
  timeZone: "America/Puerto_Rico",
  month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false,
});

type RobinhoodQuote = {
  symbol: string; bid: number; ask: number; mid: number;
  received_at: string; spread_bps: number; age_seconds: number; stale: boolean;
};

type CryptoPaperHealth = { available: boolean; status?: string; as_of?: string; heartbeat?: string; reason?: string };

export default function Terminal() {
  const { mode, symbol, paper, research } = useApp();
  const [bottomH, setBottomH] = useSize("qa.bottomH", 230, 90, 520);
  const [rightW, setRightW] = useSize("qa.rightW", 318, 240, 520);
  const [rightOpen, setRightOpen] = useState(true);
  const [bottomOpen, setBottomOpen] = useState(true);
  const acct = mode === "Paper" && paper.data?.exists ? paper.data : null;

  return (
    <div className="h-full flex flex-col min-h-0">
      <StatsStrip />
      <div className="flex-1 flex min-h-0">
        <div className="flex-1 flex flex-col min-w-0 min-h-0">
          {(symbol === "BTC/USD" || symbol === "ETH/USD") && <CryptoMarketStatus symbol={symbol} />}
          <ChartPanel acct={acct} />
          {bottomOpen && <Splitter dir="h" onDrag={(d) => setBottomH((s) => s - d)} />}
          <div style={{ height: bottomOpen ? bottomH : 28 }} className="shrink-0 min-h-0">
            <BottomTabs acct={acct} open={bottomOpen} toggle={() => setBottomOpen(!bottomOpen)} />
          </div>
        </div>
        {rightOpen && <Splitter dir="v" onDrag={(d) => setRightW((s) => s - d)} />}
        <div style={{ width: rightOpen ? rightW : 26 }} className="shrink-0 min-h-0 flex flex-col">
          {rightOpen ? (
            <>
              <Watchlist collapse={() => setRightOpen(false)} />
              {mode !== "Live" && <Ticket acct={acct} />}
            </>
          ) : (
            <button className="h-full w-full bg-panel border border-line text-mute hover:text-ink text-xs [writing-mode:vertical-rl] tracking-widest" onClick={() => setRightOpen(true)}>
              WATCHLIST · TICKET ▸
            </button>
          )}
          {mode === "Live" && rightOpen && <LiveLock />}
        </div>
      </div>
      {research.data && false}
    </div>
  );
}

function CryptoMarketStatus({ symbol }: { symbol: string }) {
  const quotes = useFetch<{ quotes: RobinhoodQuote[] }>(`${PHASE7}/quotes`, 10_000);
  const health = useFetch<CryptoPaperHealth>(`${PHASE7}/health`, 15_000);
  const [now, setNow] = useState(Date.now);
  useInterval(() => setNow(Date.now()), 1000);
  const quote = quotes.data?.quotes.find((row) => row.symbol === symbol);
  const receivedAt = quote ? Date.parse(quote.received_at) : NaN;
  const age = (quote?.age_seconds ?? 0) + Math.max(0, (now - (quotes.updated ?? now)) / 1000);
  const stale = !!quotes.error || quote?.stale || age > QUOTE_MAX_AGE_SECONDS;
  const worker = !health.error && health.data?.available ? health.data : null;
  const checkpoint = worker?.as_of ? Date.parse(worker.as_of) : NaN;
  const heartbeat = worker?.heartbeat ? Date.parse(worker.heartbeat) : NaN;
  const heartbeatStale = Number.isFinite(heartbeat) && now - heartbeat > 120_000;

  return (
    <section aria-label={`${symbol} Robinhood quote and paper engine`} className="shrink-0 border-b border-line bg-panel px-3 py-2 text-xs">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <span className="font-semibold text-ink">{symbol} · Robinhood spot</span>
        {quote && Number.isFinite(receivedAt) ? (
          <>
            <span className="num text-ink">Mid {money(quote.mid)}</span>
            <span className="num text-mute">Bid {money(quote.bid)} · Ask {money(quote.ask)}</span>
            <span className="num text-mute">Spread {pct(quote.spread_bps / 10_000, 2, false)}</span>
            <Chip color={stale ? "amber" : "green"}>{stale ? "Stale" : "Fresh"} · {Math.floor(age)}s</Chip>
            <span className="text-mute">Received {AST_TIME.format(receivedAt)} AST</span>
            {quotes.error && <span className="text-down">Refresh failed</span>}
          </>
        ) : <span className="text-mute">{quotes.loading && !quotes.error ? "Loading quote…" : "Quote unavailable"}</span>}
      </div>
      <div className="mt-1 flex flex-wrap items-baseline gap-x-2 text-mute">
        <span>Crypto paper engine</span>
        <Chip color={worker?.status === "blocked" ? "red" : "gray"}>{worker?.status ?? "Unavailable"}</Chip>
        {heartbeatStale && <Chip color="amber">Heartbeat stale</Chip>}
        {Number.isFinite(checkpoint) && <span>Last committed interval {AST_TIME.format(checkpoint)} AST</span>}
        {worker?.reason && <span>{worker.reason}</span>}
      </div>
    </section>
  );
}

/* ------------------------------------------------------------------ stats strip */
function StatsStrip() {
  const { mode, paper, research } = useApp();
  const m = paper.data?.exists ? paper.data.mark : null;
  const arm = research.data?.available ? research.data.profiles?.balanced?.risk_gated : null;
  let cells: { label: string; value: string; sub?: string; tone?: string; hint?: string }[];
  if (mode === "Live") {
    cells = ["Equity", "Buying power", "Day P&L", "Total P&L", "Exposure", "Cash"].map((l) => ({ label: l, value: NA, sub: "live disabled" }));
  } else if (mode === "Paper") {
    if (!m) cells = ["Equity", "Buying power", "Day P&L", "Total P&L", "Exposure", "Cash"].map((l) => ({ label: l, value: NA, sub: "no paper account" }));
    else
      cells = [
        { label: "Equity", value: money(m.equity), sub: `deposited ${money(m.deposited)}`, hint: "Cash plus open positions at current prices" },
        { label: "Buying power", value: money(m.buying_power), sub: "1x, no leverage", hint: "Cash available for new positions" },
        { label: "Day P&L", value: money(m.day_pnl, true), sub: isNum(m.day_pnl) && m.equity ? pct(m.day_pnl / m.equity) : "needs a prior-day mark", tone: tone(m.day_pnl), hint: "Change since the last mark of the previous day, excluding deposits" },
        { label: "Total P&L", value: money(m.net_trading_pnl, true), sub: `realized ${money(m.realized, true)}`, tone: tone(m.net_trading_pnl), hint: "Trading profit after costs, excluding deposits" },
        { label: "Exposure", value: pct(m.exposure_pct, 1, false), sub: money(m.exposure), hint: "Share of equity invested" },
        { label: "Cash", value: money(m.cash), sub: m.equity ? pct(m.cash / m.equity, 0, false) + " of equity" : undefined },
      ];
  } else {
    cells = arm
      ? [
          { label: "Equity", value: money(arm.ending_equity), sub: `historical · ${research.data.window.replace("_", " ")}` },
          { label: "Buying power", value: NA, sub: "not recorded in backtest" },
          { label: "Day P&L", value: NA, sub: "not applicable" },
          { label: "Total P&L", value: money(arm.ending_equity - 100, true), sub: pct(arm.net_return), tone: tone(arm.ending_equity - 100) },
          { label: "Exposure", value: arm.cash_only ? "0%" : NA, sub: arm.cash_only ? "held cash throughout" : "not recorded" },
          { label: "Max drawdown", value: pct(arm.max_drawdown, 1, false), sub: `${arm.trades ?? NA} trades` },
        ]
      : ["Equity", "Buying power", "Day P&L", "Total P&L", "Exposure", "Max drawdown"].map((l) => ({ label: l, value: NA, sub: "no research run" }));
  }
  if (mode === "Paper" && !m && paper.error)
    return <div className="h-[46px] flex items-center px-4 border-b border-line bg-panel shrink-0 text-sm text-down">Account unavailable: the local API is not responding.</div>;
  if (mode === "Paper" && !m && !paper.loading)
    return (
      <div className="h-[46px] flex items-center gap-3 px-4 border-b border-line bg-panel shrink-0 text-sm text-mute">
        <span>No account yet.</span>
        <button className="btn btn-primary" onClick={async () => (await post("/api/paper/create", { initial: 100 }), paper.reload())}>
          Create $100 paper account
        </button>
        
      </div>
    );
  return (
    <div className="flex border-b border-line bg-panel shrink-0 overflow-x-auto">
      {cells.map((c) => (
        <Stat key={c.label} label={c.label} value={c.value} sub={c.sub} tone={c.tone} hint={c.hint} />
      ))}
      <div className="ml-auto px-4 py-2 flex flex-col justify-center items-end text-xs text-mute">
        {mode === "Paper" && paper.data?.data && (
          <>
            <span className="flex items-center gap-1.5">
              {/DEMO/.test(paper.data.label || "") && <Chip color="amber" title={paper.data.label}>DEMONSTRATION DATA</Chip>}
              <Freshness state={paper.data.data.state} />
            </span>
            <span className="mt-0.5">{paper.data.data.note}</span>
          </>
        )}
        {mode === "Live" && <span className="text-down">Live trading disabled</span>}
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ chart */
function ChartPanel({ acct }: { acct: any }) {
  const { symbol, watchlist, setSymbol } = useApp();
  const [tf, setTf] = useState<(typeof TFS)[number]>("1d");
  const [ind, setInd] = useState<Indicators>({ sma20: true, sma50: false, ema200: false, bb: false, rsi: false, vol: true });
  const [ohlc, setOhlc] = useState<Ohlc>(null);
  const [menu, setMenu] = useState(false);
  const [overlay, setOverlay] = useState<string | null>(null);
  const recorded = useFetch<TradeMarkers>(`${PHASE7}/trades/markers?asset=${encodeURIComponent(symbol)}`, 30_000);
  const activeRecords = !recorded.error && recorded.data?.asset === symbol ? recorded.data : null;
  const firstPortfolio = activeRecords?.portfolios[0];
  const selectedPortfolio = overlay ?? (firstPortfolio ? portfolioKey(firstPortfolio) : "");
  const executions = useMemo(() => selectedPortfolio && activeRecords
    ? activeRecords.markers.filter((marker) => portfolioKey(marker) === selectedPortfolio) : NO_EXECUTIONS,
  [selectedPortfolio, activeRecords]);
  const bars = useFetch<any>(`/api/bars?symbol=${encodeURIComponent(symbol)}&tf=${tf}&limit=${tf === "1d" ? 2500 : 1500}`, tf === "1d" ? 300_000 : 60_000);
  const meta = watchlist.data?.items?.find((i: any) => i.symbol === symbol);
  const isEquity = meta ? meta.asset_class !== "crypto" : !symbol.includes("/");

  // Never hand the chart bars from a different timeframe/symbol (the previous response lingers while the next loads).
  const fresh = !!bars.data && bars.data.tf === tf && bars.data.symbol === symbol;
  const list: Bar[] = fresh ? bars.data.bars || [] : [];
  const last = list.length ? list[list.length - 1] : null;
  const shown = ohlc || (last ? { o: last.o, h: last.h, l: last.l, c: last.c } : null);
  const prev = list.length > 1 ? list[list.length - 2].c : null;
  const chg = shown && prev ? shown.c / prev - 1 : null;

  const pos = acct?.positions?.find((p: any) => p.symbol === symbol);
  const levels: Level[] = useMemo(() => {
    if (!pos) return [];
    const l: Level[] = [{ price: pos.avg_price, title: "Entry", color: "#4c8dff", dashed: true }];
    if (pos.stop) l.push({ price: pos.stop, title: "Stop", color: "#e5484d", dashed: true });
    if (pos.target) l.push({ price: pos.target, title: "Target", color: "#22b07d", dashed: true });
    return l;
  }, [pos]);
  const markers: Marker[] = useMemo(() => {
    if (!acct) return [];
    const m: Marker[] = [];
    for (const t of acct.closed_trades || []) {
      if (t.symbol !== symbol) continue;
      m.push({ t: Date.parse(t.opened_at) / 1000, text: "Buy", color: "#4c8dff", position: "belowBar", shape: "arrowUp" });
      m.push({ t: Date.parse(t.closed_at) / 1000, text: t.close_reason === "stop_loss" ? "Stop" : t.close_reason === "take_profit" ? "TP" : "Sell", color: t.net_pnl_usd >= 0 ? "#22b07d" : "#e5484d", position: "aboveBar", shape: "arrowDown" });
    }
    if (pos) m.push({ t: Date.parse(pos.opened_at) / 1000, text: "Buy", color: "#4c8dff", position: "belowBar", shape: "arrowUp" });
    return m;
  }, [acct, symbol, pos]);

  const toggles: [keyof Indicators, string][] = [["vol", "Volume"], ["sma20", "SMA 20"], ["sma50", "SMA 50"], ["ema200", "EMA 200"], ["bb", "Bollinger"], ["rsi", "RSI 14"]];
  const [q, setQ] = useState("");
  const hits = (watchlist.data?.items || []).filter((i: any) => q && i.symbol.toLowerCase().includes(q.toLowerCase())).slice(0, 8);

  return (
    <Panel
      className="flex-1 border-t-0"
      title={
        <div className="flex items-center gap-3 normal-case tracking-normal">
          <div className="relative">
            <input className="input w-36 uppercase" placeholder="Search symbol" value={q} onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => e.key === "Enter" && hits[0] && (setSymbol(hits[0].symbol), setQ(""))} />
            {hits.length > 0 && (
              <div className="absolute z-30 top-8 left-0 w-56 bg-raise border border-line2 shadow-xl">
                {hits.map((h: any) => (
                  <button key={h.symbol} className="w-full text-left px-2 py-1 hover:bg-line flex justify-between text-sm" onClick={() => (setSymbol(h.symbol), setQ(""))}>
                    <span className="num text-ink">{h.symbol}</span>
                    <span className="text-xs text-mute">{CLASS_LABEL[h.asset_class] || h.asset_class}</span>
                  </button>
                ))}
              </div>
            )}
          </div>
          <span className="num text-[15px] text-ink font-semibold">{symbol}</span>
          <Seg value={tf} options={TFS} labels={TF_LABEL} onChange={setTf} />
          <div className="relative">
            <button className="btn" aria-expanded={menu} onClick={() => setMenu(!menu)}>
              Indicators <IconSwap icons={["menu", "close"]} show={menu ? "close" : "menu"} />
            </button>
            <Pop open={menu} className="absolute z-30 top-8 left-0 w-40 bg-raise border border-line2 shadow-xl py-1" onMouseLeave={() => setMenu(false)}>
                {toggles.map(([k, label]) => (
                  <label key={k} className="flex items-center gap-2 px-2.5 py-1 text-sm hover:bg-line cursor-pointer">
                    <input type="checkbox" checked={ind[k]} onChange={() => setInd({ ...ind, [k]: !ind[k] })} /> {label}
                  </label>
                ))}
            </Pop>
          </div>
        </div>
      }
      right={
        <>
          {bars.data && <Freshness state={bars.data.freshness} />}
          <span title={bars.data?.source}>{bars.data?.as_of ? `last bar ${utcTime(bars.data.as_of)} UTC` : ""}</span>
        </>
      }
    >
      <div className="h-full flex flex-col min-h-0">
        {(activeRecords?.portfolios.length || recorded.error) && (
          <div className="flex flex-wrap gap-2 items-center px-3 py-1 border-b border-line shrink-0 text-xs text-mute">
            {recorded.error ? <span>Phase 7 trade markers unavailable</span> : (
              <>
                <label className="flex items-center gap-2">
                  Phase 7 executions
                  <select className="input max-w-[280px]" value={executions.length ? selectedPortfolio : ""} onChange={(event) => {
                    setOverlay(event.target.value);
                    if (event.target.value && tf === "1d") setTf("1h");
                  }}>
                    <option value="">Off</option>
                    {activeRecords?.portfolios.map((row) => (
                      <option key={portfolioKey(row)} value={portfolioKey(row)}>{row.source_label} · {row.portfolio}</option>
                    ))}
                  </select>
                </label>
                {tf === "1d" && executions.length > 0 && (
                  <button className="btn" onClick={() => setTf("1h")}>Show exact times on 1H</button>
                )}
              </>
            )}
          </div>
        )}
        <div className="flex items-center gap-4 px-3 h-7 border-b border-line text-xs num shrink-0">
          {shown ? (
            <>
              <span className="text-mute">O <span className="text-ink">{price(shown.o)}</span></span>
              <span className="text-mute">H <span className="text-ink">{price(shown.h)}</span></span>
              <span className="text-mute">L <span className="text-ink">{price(shown.l)}</span></span>
              <span className="text-mute">C <span className="text-ink">{price(shown.c)}</span></span>
              <span className={tone(chg)}>{pct(chg)}</span>
            </>
          ) : (
            <span className="text-mute">—</span>
          )}
          <span className="ml-auto text-dim">{isEquity ? "times in US/Eastern" : "times in UTC"} · prices split-adjusted, not dividend-adjusted</span>
        </div>
        <div className="relative flex-1 min-h-[200px]">
          {!fresh && !bars.error ? (
            <Loading label="Loading bars" />
          ) : bars.error ? (
            <ErrorBox message={bars.error} retry={bars.reload} />
          ) : list.length === 0 ? (
            <Empty title={`No ${TF_LABEL[tf]} bars stored for ${symbol}`}>This timeframe has not been acquired for this symbol yet. Try another timeframe.</Empty>
          ) : (
            <CandleChart key={`${symbol}|${tf}|${ind.rsi}`} bars={list} tf={tf} equity={isEquity} ind={ind} levels={levels} markers={markers} executions={executions} onCrosshair={setOhlc} />
          )}
        </div>
      </div>
    </Panel>
  );
}

/* ------------------------------------------------------------------ watchlist */
function Watchlist({ collapse }: { collapse: () => void }) {
  const { symbol, setSymbol, watchlist } = useApp();
  const [filter, setFilter] = useState("all");
  const [q, setQ] = useState("");
  const items: any[] = watchlist.data?.items || [];
  const classes = Array.from(new Set(items.map((i) => i.asset_class)));
  const rows = items.filter((i) => (filter === "all" || i.asset_class === filter) && (!q || i.symbol.toLowerCase().includes(q.toLowerCase())));
  return (
    <Panel
      className="flex-1 border-l-0 border-t-0"
      title="Watchlist"
      right={
        <>
          <a className="text-info hover:underline" href="#trade-tracker">Trade Tracker</a>
          <button className="btn-ghost btn !px-1.5" onClick={collapse} title="Collapse panel">
            ◂
          </button>
        </>
      }
    >
      <div className="h-full flex flex-col min-h-0">
        <div className="p-2 flex gap-2 border-b border-line shrink-0">
          <SearchField label="Filter" width={130} value={q} onChange={setQ} />
          <select className="input ml-auto min-w-0" value={filter} onChange={(e) => setFilter(e.target.value)}>
            <option value="all">All</option>
            {classes.map((c) => (
              <option key={c} value={c}>
                {CLASS_LABEL[c] || c}
              </option>
            ))}
          </select>
        </div>
        <div className="grid grid-cols-[1fr_72px_62px] px-2 h-6 items-center th border-b border-line shrink-0">
          <span>Symbol</span>
          <span className="text-right">Last</span>
          <span className="text-right">Chg</span>
        </div>
        <div className="overflow-y-auto flex-1 min-h-0">
          {watchlist.loading && !items.length ? (
            <Loading />
          ) : watchlist.error ? (
            <ErrorBox message={watchlist.error} retry={watchlist.reload} />
          ) : (
            rows.map((r) => (
              <button key={r.symbol} onClick={() => setSymbol(r.symbol)} className={`grid grid-cols-[1fr_72px_62px] w-full px-2 h-[26px] items-center text-left hover:bg-raise ${r.symbol === symbol ? "bg-raise border-l-2 border-info" : "border-l-2 border-transparent"}`}>
                <span className="num text-ink">{r.symbol}</span>
                <span className="num text-right">{isNum(r.last) ? price(r.last) : NA}</span>
                <span className={`num text-right ${tone(r.change)}`}>{pct(r.change, 2)}</span>
              </button>
            ))
          )}
        </div>
        <div className="px-2 h-6 flex items-center text-[11px] text-dim border-t border-line shrink-0">Daily closes from the stored snapshot ({items.length} symbols)</div>
      </div>
    </Panel>
  );
}

/* ------------------------------------------------------------------ order ticket */
function Ticket({ acct }: { acct: any }) {
  const { mode, symbol, paper } = useApp();
  const [amt, setAmt] = useState("10");
  const [stopPct, setStopPct] = useState("");
  const [tpPct, setTpPct] = useState("");
  const [side, setSide] = useState<"long" | "short">("long");
  const [lev, setLev] = useState(1);
  const [msg, setMsg] = useState<{ ok: boolean; text: string; codes?: any[] } | null>(null);
  const bars = useFetch<any>(`/api/bars?symbol=${encodeURIComponent(symbol)}&tf=1d&limit=5`, 120_000);
  const quote = useFetch<any>(`/api/quotes?symbols=${encodeURIComponent(symbol)}`, 60_000);
  const px = quote.data?.quotes?.[symbol]?.price ?? (bars.data?.bars?.length ? bars.data.bars[bars.data.bars.length - 1].c : null);
  const src = quote.data?.quotes?.[symbol] ? "Yahoo quote, ~15 min delayed" : px ? "last stored daily close (stale)" : "unavailable";
  const n = Number(amt);
  const stop = stopPct && px ? px * (1 - Number(stopPct) / 100) : null;
  const target = tpPct && px ? px * (1 + Number(tpPct) / 100) : null;
  const disabled = mode !== "Paper";

  useEffect(() => setMsg(null), [symbol]);
  if (mode === "Backtest")
    return (
      <Panel className="border-l-0 shrink-0" title="Order ticket">
        <div className="p-3 text-xs text-mute">Backtest mode is read-only. Switch to Paper to place orders.</div>
      </Panel>
    );
  if (!acct)
    return (
      <Panel className="border-l-0 shrink-0" title="Order ticket">
        <div className="p-3 text-xs text-mute">
          Create the account in <b className="text-ink">Portfolio</b> to place paper orders.
        </div>
      </Panel>
    );
  const submit = async () => {
    if (!px) return setMsg({ ok: false, text: "No reference price available" });
    const r = await post("/api/paper/order", { symbol, side, notional_usd: n, price: px, stop, target, leverage: lev, rationale: "manual order from the terminal ticket" });
    if (r.ok) {
      setMsg({ ok: true, text: `Filled: ${symbol} ${money(n)}` });
      paper.reload();
    } else setMsg({ ok: false, text: "Order refused", codes: r.data?.reasons || [] });
  };
  return (
    <Panel className="border-l-0 shrink-0" title="Order ticket">
      <div className="p-3 flex flex-col gap-2 text-sm">
        <div className="flex items-center justify-between">
          <span className="num text-ink font-semibold">{symbol}</span>
          <span className="text-xs text-mute" title={src}>
            ref <span className="num text-ink">{price(px)}</span>
          </span>
        </div>
        <div className="seg w-full">
          <button className="flex-1" data-on={side === "long"} onClick={() => setSide("long")}>
            Long
          </button>
          <button className="flex-1" data-on={side === "short"} onClick={() => setSide("short")} title="Shorts are refused in paper v1">
            Short
          </button>
        </div>
        <label className="flex items-center gap-2 text-xs text-mute">
          <span className="w-16">Amount</span>
          <input className="input flex-1 num" value={amt} onChange={(e) => setAmt(e.target.value)} />
          <span>$</span>
        </label>
        <div className="flex gap-1">
          {[5, 10, 25, 50, 100].map((v) => (
            <button key={v} className="btn flex-1 !px-0 justify-center" onClick={() => setAmt(String(v))}>
              ${v}
            </button>
          ))}
        </div>
        <div className="grid grid-cols-2 gap-2">
          <label className="text-xs text-mute">
            Stop-loss %
            <input className="input w-full num mt-0.5" placeholder="e.g. 3" value={stopPct} onChange={(e) => setStopPct(e.target.value)} />
          </label>
          <label className="text-xs text-mute">
            Take-profit %
            <input className="input w-full num mt-0.5" placeholder="e.g. 6" value={tpPct} onChange={(e) => setTpPct(e.target.value)} />
          </label>
        </div>
        <label className="flex items-center gap-2 text-xs text-mute" title="Leverage multiplies gains and losses. Paper v1 accepts 1x only.">
          <span className="w-16">Leverage</span>
          <Seg value={String(lev) as any} options={["1", "2", "3", "5", "10"] as const} onChange={(v) => setLev(Number(v))} labels={{ "1": "1x", "2": "2x", "3": "3x", "5": "5x", "10": "10x" }} />
        </label>
        <div className="text-xs text-mute num flex justify-between">
          <span>Est. cost {money((n * (acct.cost_bps_per_side || 8)) / 1e4, false, 3)}</span>
          <span>Buying power {money(acct.mark.buying_power)}</span>
        </div>
        <button className="btn btn-primary justify-center h-8" disabled={disabled || !(n > 0)} onClick={submit}>
          {side === "long" ? "Buy" : "Sell short"} {symbol}
        </button>
        {msg && (
          <div className={`text-xs border px-2 py-1.5 ${msg.ok ? "text-up border-up/40 bg-up/10" : "text-down border-down/40 bg-down/10"}`}>
            {msg.text}
            {msg.codes?.map((c: any) => (
              <div key={c.code} className="text-ink/80 mt-0.5">
                • {c.text} <span className="text-dim num">({c.code})</span>
              </div>
            ))}
          </div>
        )}
      </div>
    </Panel>
  );
}

function LiveLock() {
  return (
    <div className="shrink-0 bg-panel border border-down/40 border-l-0 p-3 text-xs">
      <div className="text-down font-medium mb-1">Live trading is disabled</div>
      <div className="text-mute">No broker connected, no credentials stored. Requires verified broker eligibility, negative-balance protection, a paper track record and your written approval.</div>
    </div>
  );
}

/* ------------------------------------------------------------------ bottom tabs */
const TABS = ["Positions", "Orders", "Activity", "History"] as const;
function BottomTabs({ acct, open, toggle }: { acct: any; open: boolean; toggle: () => void }) {
  const [tab, setTab] = useState<(typeof TABS)[number]>("Activity");
  const { paper, mode } = useApp();
  return (
    <Panel
      className="h-full border-t-0"
      bodyClass={open ? "" : "hidden"}
      title={
        <div className="flex items-center gap-1 normal-case tracking-normal">
          {TABS.map((t) => (
            <button key={t} className={`px-2 h-6 text-xs font-medium ${tab === t ? "text-ink border-b-2 border-info" : "text-mute hover:text-ink"}`} onClick={() => (setTab(t), !open && toggle())}>
              {t}
              {t === "Positions" && acct ? ` (${acct.positions.length})` : ""}
            </button>
          ))}
        </div>
      }
      right={
        <button className="btn btn-ghost !px-1.5" onClick={toggle}>
          {open ? "▾" : "▴"}
        </button>
      }
    >
      <div className="h-full overflow-auto">
        {tab === "Activity" && <ActivityFeed acct={acct} />}
        {tab !== "Activity" && mode !== "Paper" ? (
          <Empty title={mode === "Live" ? "Live trading is disabled" : "Backtest runs do not export positions or orders"}>
            {mode === "Live" ? "Nothing to show: no broker is connected." : "Only aggregate results are stored. Switch to Paper to see positions and orders."}
          </Empty>
        ) : (
          <>
            {tab === "Positions" && <PositionsTable acct={acct} reload={paper.reload} mode={mode} />}
            {tab === "Orders" && <OrdersTable acct={acct} />}
            {tab === "History" && <TradesTable acct={acct} />}
          </>
        )}
      </div>
    </Panel>
  );
}

export function PositionsTable({ acct, reload, mode }: { acct: any; reload: () => void; mode: string }) {
  if (!acct) return <Empty title="No account">Create one under Portfolio.</Empty>;
  if (!acct.positions.length) return <Empty title="No open positions">Holding cash is a valid position. Quant AI never forces a trade.</Empty>;
  return (
    <table className="tbl">
      <thead>
        <tr>
          {["Symbol", "Side", "Qty", "Entry", "Last", "P&L", "P&L %", "Value", "Stop", "Target", "Lev", "Liq.", ""].map((h) => (
            <th key={h} className={h && h !== "Symbol" && h !== "Side" ? "text-right" : ""}>
              {h}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {acct.positions.map((p: any) => (
          <tr key={p.symbol}>
            <td className="num text-ink">{p.symbol}</td>
            <td>
              <Chip color={p.side === "long" ? "green" : "red"}>{p.side === "long" ? "▲ LONG" : "▼ SHORT"}</Chip>
            </td>
            <td className="num text-right">{num(p.qty, 4)}</td>
            <td className="num text-right">{price(p.avg_price)}</td>
            <td className="num text-right">{price(p.last_price)}</td>
            <td className={`num text-right ${tone(p.unrealized_usd)}`}>{money(p.unrealized_usd, true)}</td>
            <td className={`num text-right ${tone(p.pnl_pct)}`}>{pct(p.pnl_pct)}</td>
            <td className="num text-right">{money(p.market_value)}</td>
            <td className="num text-right text-down">{p.stop ? price(p.stop) : NA}</td>
            <td className="num text-right text-up">{p.target ? price(p.target) : NA}</td>
            <td className="num text-right">{p.leverage}x</td>
            <td className="num text-right text-mute" title="Unleveraged long: cannot be liquidated">{p.liquidation_price ? price(p.liquidation_price) : "none"}</td>
            <td className="text-right">
              {mode === "Paper" && (
                <button className="btn" onClick={async () => (await post("/api/paper/close", { symbol: p.symbol }), reload())}>
                  Close
                </button>
              )}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function OrdersTable({ acct }: { acct: any }) {
  if (!acct) return <Empty title="No account" />;
  if (!acct.orders.length) return <Empty title="No orders yet">Pending orders appear here. Paper v1 fills market orders immediately.</Empty>;
  return (
    <table className="tbl">
      <thead>
        <tr>
          <th>Time</th>
          <th>Symbol</th>
          <th>Side</th>
          <th className="text-right">Amount</th>
          <th>Status</th>
          <th className="text-right">Fill</th>
          <th>Why</th>
        </tr>
      </thead>
      <tbody>
        {acct.orders.map((o: any, i: number) => (
          <tr key={i}>
            <td className="text-mute num">{shortTime(o.ts)}</td>
            <td className="num text-ink">{o.symbol}</td>
            <td>{o.side}</td>
            <td className="num text-right">{money(o.notional_usd)}</td>
            <td>{o.status === "filled" ? <Chip color="green">Filled</Chip> : <Chip color="red">Refused</Chip>}</td>
            <td className="num text-right">{o.fill_price ? price(o.fill_price) : NA}</td>
            <td className="text-mute">
              {o.reasons?.length ? (
                <Details summary={o.reasons[0].text}>
                  {o.reasons.map((r: any) => (
                    <div key={r.code} className="num">
                      {r.code}
                    </div>
                  ))}
                </Details>
              ) : (
                o.rationale
              )}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function TradesTable({ acct }: { acct: any }) {
  if (!acct || !acct.closed_trades.length) return <Empty title="No closed trades yet">Closed trades, with costs and the recorded reason for each exit, appear here.</Empty>;
  return (
    <table className="tbl">
      <thead>
        <tr>
          <th>Closed</th>
          <th>Symbol</th>
          <th>Strategy</th>
          <th className="text-right">Entry → Exit</th>
          <th className="text-right">Net P&L</th>
          <th>Exit reason</th>
        </tr>
      </thead>
      <tbody>
        {acct.closed_trades.map((t: any, i: number) => (
          <tr key={i}>
            <td className="num text-mute">{shortTime(t.closed_at)}</td>
            <td className="num text-ink">{t.symbol}</td>
            <td>{t.strategy}</td>
            <td className="num text-right">
              {price(t.entry_price)} → {price(t.exit_price)}
            </td>
            <td className={`num text-right ${tone(t.net_pnl_usd)}`}>{money(t.net_pnl_usd, true)}</td>
            <td className="text-mute">{t.close_reason.replace(/_/g, " ")}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/* ------------------------------------------------------------------ activity feed */
function ActivityFeed({ acct }: { acct: any }) {
  const { research } = useApp();
  const dec = useFetch<any>("/api/decisions?limit=12", 120_000);
  const arm = research.data?.available ? research.data.profiles?.balanced?.risk_gated : null;
  const items: { when: string; kind: string; text: string; sub?: React.ReactNode }[] = [];
  for (const a of acct?.activity?.slice(0, 20) || []) items.push({ when: a.ts, kind: a.event.replace(/_/g, " "), text: a.detail });
  for (const d of dec.data?.items?.slice(0, 12) || [])
    items.push({
      when: d.time,
      kind: `risk · ${d.status}`,
      text: `${d.symbol ? d.symbol + " " : ""}${d.status === "rejected" ? "Proposal blocked" : d.status === "reduced" ? "Proposal reduced" : "Proposal approved"}${d.label === "HYPOTHETICAL" ? " (research run)" : ""}`,
      sub: d.reasons?.length ? (
        <Details summary={d.reasons[0].text}>
          {d.reasons.map((r: any) => (
            <div key={r.code}>
              {r.text} <span className="num text-dim">({r.code})</span>
            </div>
          ))}
        </Details>
      ) : undefined,
    });
  items.sort((a, b) => +new Date(b.when) - +new Date(a.when));
  return (
    <div className="p-2">
      {arm?.cash_only && (
        <div className="flex gap-3 items-start border border-info/30 bg-info/5 px-3 py-2 mb-2 text-sm">
          <Chip color="blue">HOLDING CASH</Chip>
          <div>
            <div className="text-ink">Quant AI is staying in cash. {research.data.claim}.</div>
            <div className="text-xs text-mute mt-0.5">
              Top reasons the risk engine blocked trades in the latest research run: {arm.rejections.slice(0, 3).map((r: any) => r.text.replace(/\.$/, "")).join(" · ")}.
            </div>
          </div>
        </div>
      )}
      {items.length === 0 ? (
        <Empty title="No activity yet" />
      ) : (
        <ul className="divide-y divide-line/60">
          {items.map((it, i) => (
            <li key={i} className="grid grid-cols-[92px_130px_1fr] gap-2 py-1.5 text-sm items-baseline">
              <span className="num text-mute text-xs">{shortTime(it.when)}</span>
              <span className="text-xs text-mute capitalize">{it.kind}</span>
              <div>
                <div className="text-ink">{it.text}</div>
                {it.sub}
              </div>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
