import { lazy, Suspense, useEffect, useState } from "react";
import { Mode } from "./api";
import { Chip, Dot, Loading } from "./components/ui";
import { ago } from "./format";
import Terminal from "./pages/Terminal";
import { AppProvider, useApp } from "./state";

const Live = lazy(() => import("./pages/Live"));
const Lab = lazy(() => import("./pages/lab/Lab"));
const Breakout = lazy(() => import("./pages/lab/Breakout"));
const OrderFlow = lazy(() => import("./pages/lab/OrderFlow"));
const ResearchLab = lazy(() => import("./pages/lab/ResearchLab"));
const PaperLab = lazy(() => import("./pages/PaperLab"));
const TradeTracker = lazy(() => import("./pages/TradeTracker"));
const Portfolio = lazy(() => import("./pages/Portfolio"));
const Risk = lazy(() => import("./pages/Risk"));
const CoinCharts = lazy(() => import("./pages/CoinCharts"));
const System = lazy(() => import("./pages/System"));

const PAGES = [
  ["live", "En vivo"],
  ["terminal", "Terminal"],
  ["lab", "Strategy Lab"],
  ["rupturas", "Rupturas en cripto"],
  ["flujo", "Order flow"],
  ["portfolio", "Portfolio"],
  ["paper-lab", "Paper Lab"],
  ["trade-tracker", "Trade Tracker"],
  ["coin-charts", "Gráficas (prueba)"],
  ["risk", "Risk"],
  ["system", "System"],
  ["lab-completo", "Strategy Lab completo"],
] as const;
type Page = (typeof PAGES)[number][0];
// The full lab keeps its address but stays out of every menu.
const MENU = PAGES.filter(([id]) => id !== "lab-completo");

function useHashPage(): [Page, (p: Page) => void] {
  const read = (): Page => (PAGES.find((p) => p[0] === location.hash.slice(1).split("?")[0])?.[0] ?? "live") as Page;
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
    <header className="h-10 shrink-0 flex items-center border-b border-line bg-panel px-3 gap-5 max-md:gap-3">
      <div className="flex items-center gap-2 select-none">
        <svg width="18" height="18" viewBox="0 0 32 32" aria-hidden>
          <path d="M5 25 13 7l6 12 3-6 5 12" fill="none" stroke="#4c8dff" strokeWidth="3" strokeLinejoin="round" />
        </svg>
        <span className="text-[13px] font-semibold tracking-[0.14em] text-ink">QUANT&nbsp;AI</span>
      </div>
      <nav className="flex h-full max-md:flex-1 max-md:min-w-0 max-md:overflow-x-auto">
        {MENU.map(([id, label]) => (
          <button key={id} onClick={() => go(id)} className={`px-3.5 h-full max-md:whitespace-nowrap text-[13px] border-b-2 ${page === id ? "text-ink border-info" : "text-mute border-transparent hover:text-ink"}`}>
            {label}
          </button>
        ))}
      </nav>
      <div className="ml-auto flex items-center gap-4 text-xs max-md:hidden">
        <span className="flex items-center gap-1.5 text-mute" title={jobs ? status.data.processes.map((p: any) => p.name).join(", ") : "No background jobs"}>
          <Dot color={jobs ? "blue" : "gray"} /> {jobs ? `${jobs} job${jobs > 1 ? "s" : ""} running` : "idle"}
        </span>
        <span className="flex items-center gap-1.5 text-mute" title="Kill switch blocks all new risk when engaged">
          <Dot color={ks === "clear" ? "green" : ks === "ENGAGED" ? "red" : "gray"} /> kill switch {ks ? ks.toLowerCase() : "n/a"}
        </span>
        <div className="seg" aria-label="Operating mode">
          {(["Backtest", "Paper"] as Mode[]).map((m) => (
            <button key={m} data-on={m === mode} onClick={() => setMode(m)} className={m === mode ? MODE_STYLE[m] : ""}>
              {m}
            </button>
          ))}
        </div>
      </div>
    </header>
  );
}

function StatusBar() {
  const { status, paper } = useApp();
  const [, tick] = useState(0);
  useEffect(() => {
    const id = setInterval(() => tick((x) => x + 1), 15_000);
    return () => clearInterval(id);
  }, []);
  return (
    <footer className="h-6 shrink-0 border-t border-line bg-panel flex max-md:hidden items-center px-3 gap-4 text-[11px] text-mute">
      <span>Data: Yahoo (free, unofficial) + Coinbase public</span>
      <span>Refresh: account 30 s · quotes 60 s</span>
      <span>Updated {paper.updated ? ago(new Date(paper.updated).toISOString()) : "—"}</span>
      <span className="ml-auto flex items-center gap-3">
        {status.error && <Chip color="red">API unreachable</Chip>}
        <span>
          Charts: <a className="text-info hover:underline" href="https://www.tradingview.com/lightweight-charts/" target="_blank" rel="noreferrer">TradingView Lightweight Charts™</a>
        </span>
      </span>
    </footer>
  );
}

function Shell({ page, go }: { page: Page; go: (p: Page) => void }) {
  return (
    <div className="h-full flex flex-col">
      <TopBar page={page} go={go} />
      <main className="flex-1 min-h-0 relative">
        <Suspense fallback={<Loading />}>
          {page === "terminal" && <Terminal />}
          {page === "lab-completo" && <ResearchLab />}
          {page === "portfolio" && <Portfolio />}
          {page === "paper-lab" && <PaperLab />}
          {page === "trade-tracker" && <TradeTracker />}
          {page === "coin-charts" && <CoinCharts />}
          {page === "risk" && <Risk />}
          {page === "system" && <System />}
        </Suspense>
      </main>
      <StatusBar />
    </div>
  );
}

const TOOLS = MENU.filter(([id]) => id !== "live");

export default function App() {
  const [page, go] = useHashPage();
  // The live dashboard fills the window and does not need the terminal's own polling.
  if (page === "live") return <Suspense fallback={<Loading />}><Live tools={TOOLS} /></Suspense>;
  if (page === "lab") return <Suspense fallback={<Loading />}><Lab /></Suspense>;
  if (page === "rupturas") return <Suspense fallback={<Loading />}><Breakout /></Suspense>;
  if (page === "flujo") return <Suspense fallback={<Loading />}><OrderFlow /></Suspense>;
  return (
    <AppProvider>
      <Shell page={page} go={go} />
    </AppProvider>
  );
}
