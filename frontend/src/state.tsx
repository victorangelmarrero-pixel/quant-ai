import { ReactNode, createContext, useContext, useState } from "react";
import { Mode } from "./api";
import { Fetched, useFetch } from "./components/ui";

type Ctx = {
  mode: Mode;
  setMode: (m: Mode) => void;
  symbol: string;
  setSymbol: (s: string) => void;
  paper: Fetched<any>;
  status: Fetched<any>;
  watchlist: Fetched<any>;
  research: Fetched<any>;
};

const C = createContext<Ctx>(null as unknown as Ctx);
export const useApp = () => useContext(C);

export function AppProvider({ children }: { children: ReactNode }) {
  const [mode, setModeState] = useState<Mode>(() => (new URLSearchParams(location.search).get("mode") as Mode) || (localStorage.getItem("qa.mode") === "Backtest" ? "Backtest" : "Paper"));
  const [symbol, setSymbol] = useState(() => new URLSearchParams(location.search).get("symbol") || localStorage.getItem("qa.symbol") || "SPY");
  const paper = useFetch("/api/paper", 30_000);
  const status = useFetch("/api/status", 30_000);
  const watchlist = useFetch("/api/watchlist", 300_000);
  const research = useFetch("/api/research/account", 120_000);
  const setMode = (m: Mode) => {
    setModeState(m);
    localStorage.setItem("qa.mode", m);
  };
  const setSym = (s: string) => {
    setSymbol(s);
    localStorage.setItem("qa.symbol", s);
  };
  return <C.Provider value={{ mode, setMode, symbol, setSymbol: setSym, paper, status, watchlist, research }}>{children}</C.Provider>;
}
