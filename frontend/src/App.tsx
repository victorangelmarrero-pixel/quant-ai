import { lazy, Suspense, useEffect, useState } from "react";
import { Mode } from "./api";
import { Chip, Dot, Loading } from "./components/ui";
import { ago } from "./format";
import Terminal from "./pages/Terminal";
import { AppProvider, useApp } from "./state";

const StrategyLab = lazy(() => import("./pages/StrategyLab"));
const PaperLab = lazy(() => import("./pages/PaperLab"));
const TradeTracker = lazy(() => import("./pages/TradeTracker"));
const Portfolio = lazy(() => import("./pages/Portfolio"));
const Risk = lazy(() => import("./pages/Risk"));
const System = lazy(() => import("./pages/System"));

const PAGES = [
  ["terminal", "Terminal"],
  ["lab", "Strategy Lab"],
  ["portfolio", "Portfolio"],
  ["paper-lab", "Paper Lab"],
  ["trade-tracker", "Trade Tracker"],
  ["risk", "Risk"],
  ["system", "System"],
] as const;
type Page = (typeof PAGES)[number][0];

function useHashPage(): [Page, (p: Page) => void] {
  const read = (): Page => (PAGES.find((p) => p[0] === location.hash.slice(1).split("?")[0])?.[0] ?? "terminal") as Page;
  const [page, setPage] = useState<Page>(read);
  useEffect(() => {
    const f = () => setPage(read());
    window.addEventListener("hashchange", f);
    return () => window.removeEventListener("hashchange", f);
  }, []);
  return [page, (p) => (location.hash = p)];
}

function TopBar({ page, go }: { page: Page; go: (p: Page) => void }) {
  const { mode, setMode, status } = useApp();
  const jobs = status.data?.processes?.length ?? 0;
  const ks = status.data?.kill_switch?.state;
  const MODE_STYLE: Record<Mode, string> = { Backtest: "text-info", Paper: "text-warn", Live: "text-down" };
  return (
    <header className="h-10 shrink-0 flex items-center border-b border-line bg-panel px-3 gap-5">
      <div className="flex items-center gap-2 select-none">
        <svg width="18" height="18" viewBox="0 0 32 32" aria-hidden>
          <path d="M5 25 13 7l6 12 3-6 5 12" fill="none" stroke="#4c8dff" strokeWidth="3" strokeLinejoin="round" />
        </svg>
        <span className="text-[13px] font-semibold tracking-[0.14em] text-ink">QUANT&nbsp;AI</span>
      </div>
      <nav className="flex h-full">
        {PAGES.map(([id, label]) => (
          <button key={id} onClick={() => go(id)} className={`px-3.5 h-full text-[13px] border-b-2 ${page === id ? "text-ink border-info" : "text-mute border-transparent hover:text-ink"}`}>
            {label}
          </button>
        ))}
      </nav>
      <div className="ml-auto flex items-center gap-4 text-xs">
        <span className="flex items-center gap-1.5 text-mute" title={jobs ? status.data.processes.map((p: any) => p.name).join(", ") : "No background jobs"}>
          <Dot color={jobs ? "blue" : "gray"} /> {jobs ? `${jobs} job${jobs > 1 ? "s" : ""} running` : "idle"}
        </span>
        <span className="flex items-center gap-1.5 text-mute" title="Kill switch blocks all new risk when engaged">
          <Dot color={ks === "clear" ? "green" : ks === "ENGAGED" ? "red" : "gray"} /> kill switch {ks ? ks.toLowerCase() : "n/a"}
        </span>
        <div className="seg" aria-label="Operating mode">
          {(["Backtest", "Paper", "Live"] as Mode[]).map((m) => (
            <button key={m} data-on={m === mode} onClick={() => setMode(m)} className={m === mode ? MODE_STYLE[m] : ""} title={m === "Live" ? "Disabled: no broker connected" : m === "Paper" ? "Simulated account" : "Historical research"}>
              {m === "Live" ? "🔒 Live" : m}
            </button>
          ))}
        </div>
      </div>
    </header>
  );
}

function ModeStrip() {
  const { mode } = useApp();
  const cfg = {
    Backtest: ["bg-info/10 border-info/30 text-info", "BACKTEST — historical simulation on past data. Not a forecast."],
    Paper: ["bg-warn/10 border-warn/30 text-warn", "PAPER — simulated account. No real money moves."],
    Live: ["bg-down/10 border-down/30 text-down", "LIVE — DISABLED. No broker connected; real-money execution is not authorised."],
  }[mode];
  return <div className={`h-5 shrink-0 border-b flex items-center px-3 text-[11px] font-medium tracking-wide ${cfg[0]}`}>{cfg[1]}</div>;
}

function StatusBar() {
  const { status, paper, mode } = useApp();
  const [, tick] = useState(0);
  useEffect(() => {
    const id = setInterval(() => tick((x) => x + 1), 15_000);
    return () => clearInterval(id);
  }, []);
  return (
    <footer className="h-6 shrink-0 border-t border-line bg-panel flex items-center px-3 gap-4 text-[11px] text-mute">
      <span>Data: Yahoo (free, unofficial) + Coinbase public</span>
      <span>Refresh: account 30 s · quotes 60 s</span>
      <span>Updated {paper.updated ? ago(new Date(paper.updated).toISOString()) : "—"}</span>
      <span className="ml-auto flex items-center gap-3">
        {status.error && <Chip color="red">API unreachable</Chip>}
        <span>
          Charts: <a className="text-info hover:underline" href="https://www.tradingview.com/lightweight-charts/" target="_blank" rel="noreferrer">TradingView Lightweight Charts™</a>
        </span>
        <span className={mode === "Live" ? "text-down" : ""}>Live trading: disabled</span>
        <span>Research software · not investment advice</span>
      </span>
    </footer>
  );
}

function Shell() {
  const [page, go] = useHashPage();
  return (
    <div className="h-full flex flex-col">
      <TopBar page={page} go={go} />
      <ModeStrip />
      <main className="flex-1 min-h-0 relative">
        <Suspense fallback={<Loading />}>
          {page === "terminal" && <Terminal />}
          {page === "lab" && <StrategyLab />}
          {page === "portfolio" && <Portfolio />}
          {page === "paper-lab" && <PaperLab />}
          {page === "trade-tracker" && <TradeTracker />}
          {page === "risk" && <Risk />}
          {page === "system" && <System />}
        </Suspense>
      </main>
      <StatusBar />
    </div>
  );
}

export default function App() {
  return (
    <AppProvider>
      <Shell />
    </AppProvider>
  );
}
