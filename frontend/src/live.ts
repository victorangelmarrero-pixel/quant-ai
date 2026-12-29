import { useCallback, useEffect, useRef, useState } from "react";
import { useFetch } from "./components/ui";
import { ZONE, type CoinFill } from "./coinCharts";
import { NA, isNum, num, pct, price } from "./format";

export type Test = {
  id: string; kind: "paper" | "study" | "weekly"; name: string; summary: string; description: string;
  status: "running" | "starting" | "scheduled" | "blocked" | "silent" | "complete" | "stopped" | "pending" | "ready" | "error";
  status_detail: string | null; missing_closes?: string[]; ended: boolean;
  start: string | null; end: string | null; first_data_at?: string | null; as_of: string | null; heartbeat: string | null; next_decision_at: string | null;
  /** Only for a test whose result arrives once a week. */
  updated_at?: string | null; next_update_at?: string | null;
  late_hours: number | null; has_quotes: boolean; accounts: number | null;
  /** The version under test, when other books only run beside it to compare. */
  main?: string | null;
  versions: string[]; capitals: number[]; symbols: string[]; cost_bps_per_side: number | null;
  net_usd: number | null; net_pct: number | null; facts: { label: string; value: string }[];
};
export type Account = {
  id: string; version: string; capital: number; net_usd: number; gross_usd: number; costs_usd: number;
  buys: number; closed: number; wins: number; won_usd: number; losses: number; lost_usd: number;
  max_drawdown: number; rejections?: Record<string, number>; halted: boolean;
  open: { symbol: string; opened_at: string; qty: number; avg_price: number; last_price: number }[];
};
export type Detail = { accounts: Account[]; fills: CoinFill[]; daily?: { limit: number; resets_at: string; used: Record<string, number> } | null };
export type Verdict = "buy" | "sell" | "hold" | "avoid" | "wait" | "no_data";
export type Check = { id: string; label: string; value: number | null; target: number | null; op: string; pass: boolean };
export type Cell = {
  family: string; symbol: string; at: string; verdict: Verdict; checks: Check[];
  history: { at: string; passed: number; verdict: Verdict }[];
};
export type Decision = {
  id: string; at: string; symbol: string; kind: "signal" | "buy" | "sell" | "discarded" | "exit_order" | "bracket" | "stay";
  versions: string[]; reason: string; stop: number | null; target: number | null;
};
export type Reasoning = {
  state: "ready" | "computing" | "unavailable"; detail: string | null; as_of: string | null; stale: boolean;
  verified: { rules: boolean; counts: boolean; fills: boolean } | null;
  /** The run saves each signal with its hour and coin, so only the conditions are recalculated. */
  logged?: boolean;
  board: Cell[]; events: Decision[]; events_total: number;
};
export type Period = { period: string; pct: number; usd: number; closed: number };
export type CalendarData = {
  available: boolean; days: Period[]; months: Period[]; hidden_from?: string; version?: string; versions?: string[];
};
export type StudyGroup = { signals: number; counted: number; net_pct: number | null; won: number | null };
export type StudyData = {
  available: boolean; families: string[]; symbols: string[]; first: string | null; last: string | null;
  groups: { executed: StudyGroup; rejected: StudyGroup }; reasons: (StudyGroup & { code: string })[]; total: number;
  rows: {
    at: string; symbol: string; family: string; status: "executed" | "rejected"; reasons: string[];
    price: number; exit: string | null; net_pct: number | null;
  }[];
};
export type Hurdle = {
  available: boolean; cost?: number; need?: number; since?: string | null;
  signals: { symbol: string; at: string; gain: number; best: number }[];
};
export type Price = { symbol: string; mid: number; received_at: string; age_seconds: number };

const COINS: Record<string, string> = {
  "BTC/USD": "Bitcoin", "ETH/USD": "Ethereum", "SOL/USD": "Solana", "XRP/USD": "XRP",
  "DOGE/USD": "Dogecoin", "ADA/USD": "Cardano", "LINK/USD": "Chainlink", "LTC/USD": "Litecoin",
};
const ORDER = Object.keys(COINS);
const rank = (s: string) => (ORDER.includes(s) ? ORDER.indexOf(s) : ORDER.length);
export const coinName = (symbol: string) => COINS[symbol] ?? symbol.replace("/USD", "");
export const byCoin = (a: string, b: string) => rank(a) - rank(b) || a.localeCompare(b);

/** Each strategy rule: id, name and what it looks for. */
export const FAMILIES: [string, string, string][] = [
  ["trend_following", "Tendencia", "Compra cuando el precio ya viene subiendo con fuerza."],
  ["mean_reversion", "Reversión a la media", "Compra cuando el precio cayó demasiado rápido y suele rebotar."],
  ["momentum", "Momentum", "Compra cuando el impulso de subida es más fuerte de lo normal."],
  ["CALMA", "Calma y ruptura", "Compra cuando el precio estuvo quieto y rompe hacia arriba, por encima de su promedio de 50 días."],
  ["T4", "Promedio de 200 días", "Compra cuando el precio viene subiendo con fuerza y además está por encima de su promedio de 200 días."],
  ["trend200", "Sin stop", "Compra Bitcoin mientras está por encima de su promedio de 200 días."],
  ["trend200_stop15", "Con stop de 15%", "Igual, pero vende si pierde 15% y espera la próxima subida."],
];

export const VERDICT: Record<Verdict, string> = {
  buy: "Señal de compra", sell: "Señal de venta", hold: "Sigue comprado", avoid: "Mejor evitar", wait: "Espera", no_data: "Sin datos",
};
export const VERDICT_TEXT: Record<Verdict, string> = {
  buy: "Se cumplen todas las condiciones para comprar. El filtro de costos y riesgo decide si entra.",
  sell: "La señal es de bajada. El bot solo compra, así que no hace nada.",
  hold: "Ya compró y la condición se sigue cumpliendo.",
  avoid: "El precio se está moviendo, pero la tendencia no tiene la fuerza que esta estrategia necesita.",
  wait: "No se cumplen todas las condiciones, así que no compra.",
  no_data: "Faltan horas de precios para poder decidir.",
};

const REASONS: Record<string, string> = {
  short_not_supported: "El bot solo compra, así que no hizo nada.",
  edge_consumed_by_costs: "Las comisiones se comerían la ganancia esperada.",
  cost_exceeds_edge: "Las comisiones serían mayores que la ganancia esperada.",
  cost_or_stop_budget: "El costo o la pérdida posible pasaba del límite por operación.",
  gap_invalidated: "El precio saltó más allá del límite de pérdida o de la meta.",
  quote_outside_entry_bracket: "El precio real ya estaba fuera del rango planeado.",
  execution_price_unavailable: "No había un precio con el que ejecutar la orden.",
  net_loss_exceeds_net_gain: "Después de costos, podía perder más de lo que podía ganar.",
  invalid_bracket: "El límite de pérdida o la meta no eran válidos.",
  invalid_atr_stop: "No se pudo calcular un límite de pérdida razonable.",
  adaptive_stop_widening: "No se permite alejar el límite de pérdida.",
  abnormal_spread_proxy: "La diferencia entre compra y venta parecía demasiado grande.",
  spread_proxy_unavailable: "No había datos para calcular el costo con confianza.",
  max_open_positions: "Ya tenía el máximo de posiciones abiertas.",
  participation: "La orden era grande para lo poco que se movía la moneda.",
  missing_next_bar: "Faltaba el precio de la hora siguiente.",
  max_trades_per_day: "Ya había hecho el máximo de operaciones del día.",
  position_or_trade_limit: "Se llegó al límite de tamaño o de operaciones.",
  daily_loss_limit: "Se llegó al límite de pérdida del día.",
  total_loss_limit: "Se llegó al límite de pérdida total.",
  drawdown_halt: "La cuenta cayó hasta su límite y dejó de operar.",
  exposure_cap: "Tendría demasiado dinero invertido a la vez.",
  asset_exposure: "Tendría demasiado dinero en una sola moneda.",
  cluster_exposure: "Tendría demasiado dinero en monedas que se mueven juntas.",
  insufficient_cash: "No había suficiente dinero en la cuenta.",
  insufficient_liquidity: "La moneda se movía muy poco para ese tamaño.",
  min_order: "La orden era más pequeña que el mínimo.",
  min_order_usd: "La orden era más pequeña que el mínimo.",
  below_min_order: "La orden era más pequeña que el mínimo.",
  no_positive_shrunk_edge: "Contando la incertidumbre, no esperaba ganar.",
  uncertainty_consumes_edge: "La incertidumbre era mayor que la ganancia esperada.",
  opposite_higher_timeframe: "La tendencia de más largo plazo iba en contra.",
  stale_data: "Los precios eran muy viejos para decidir.",
  stale_or_incomplete_data: "Los precios eran viejos o estaban incompletos.",
  quality_gate_failed: "Los precios no pasaron la revisión de calidad.",
  duplicate_order: "Esa orden ya se había enviado en la misma hora.",
  kill_switch: "El freno de emergencia estaba puesto.",
  kill_switch_engaged: "El freno de emergencia estaba puesto.",
  risk_check_error: "Falló la revisión de riesgo y, por seguridad, no operó.",
  above_sma200: "Bitcoin cerró el día por encima de su promedio de 200 días.",
  at_or_below_sma200: "Bitcoin cerró el día en su promedio de 200 días o por debajo.",
  trend: "Bitcoin bajó de su promedio de 200 días.",
  below_200_day_average: "El precio estaba por debajo de su promedio de 200 días.",
  no_price_at_next_open: "No había un precio con el que ejecutar la orden.",
  waiting_after_stop: "Tocó el stop y espera a que empiece otra subida.",
  insufficient_history: "Faltaba algún cierre para calcular el promedio.",
  time_exit: "Llegó al tiempo máximo.", strategy_exit: "La señal de compra se acabó.",
  stop: "Tocó el límite de pérdida.", stop_gap: "El precio saltó por debajo del límite de pérdida.",
  target: "Llegó a la meta de ganancia.", target_gap: "El precio saltó por encima de la meta.",
};
/** An unknown code is shown as it is instead of being guessed. */
export const why = (code: string) => REASONS[code] ?? `Motivo guardado: ${code.replaceAll("_", " ")}.`;

const intl = (options: Intl.DateTimeFormatOptions) => new Intl.DateTimeFormat("es-PR", { timeZone: ZONE, ...options });
const HOUR = intl({ hour: "numeric", minute: "2-digit", hour12: true });
const DAY_HOUR = intl({ weekday: "long", day: "numeric", month: "long", hour: "numeric", minute: "2-digit", hour12: true });
const DAY = intl({ day: "numeric", month: "long" });
const ISO_DAY = new Intl.DateTimeFormat("en-CA", { timeZone: ZONE });
export const hourText = (iso: string) => HOUR.format(new Date(iso));
export const dayHourText = (iso: string) => DAY_HOUR.format(new Date(iso));
const SHORT = intl({ day: "numeric", month: "short", year: "numeric", hour: "numeric", minute: "2-digit", hour12: true });
/** "hoy, 3:00 p. m." or the full date, so an old figure never reads as today's. */
export const whenText = (iso: string) => (ISO_DAY.format(new Date(iso)) === today() ? `hoy, ${hourText(iso)}` : SHORT.format(new Date(iso)));
export const dayText = (iso: string) => DAY.format(new Date(iso));
const LONG = intl({ weekday: "long", day: "numeric", month: "long" });
/** "sábado 2 de enero" */
export const longDate = (iso: string) => LONG.format(new Date(iso)).replace(",", "");
export const today = () => ISO_DAY.format(new Date());

export const list = (items: string[]) => new Intl.ListFormat("es", { type: "conjunction" }).format(items);
/** Spanish times end in "p. m.", which already closes a sentence. */
export const sentenceEnd = (text: string) => (text.endsWith(".") ? text : `${text}.`);
export const plural = (n: number, one: string, many: string) => `${n.toLocaleString("en-US")} ${n === 1 ? one : many}`;

export function duration(ms: number) {
  const minutes = Math.max(1, Math.round(ms / 60_000));
  if (minutes < 60) return `${minutes} min`;
  const hours = Math.round(minutes / 60);
  return hours < 48 ? plural(hours, "hora", "horas") : plural(Math.round(hours / 24), "día", "días");
}

const PRICE_CHECKS = new Set(["ema", "price", "band", "sma200", "sma50", "high72"]);
export function checkValue(id: string, value: number | null) {
  if (!isNum(value)) return NA;
  if (PRICE_CHECKS.has(id)) return `$${price(value)}`;
  if (id === "calm") return pct(value, 2, false);
  return id === "macd" && value !== 0 ? String(Number(value.toPrecision(2))) : num(value, id === "impulse" ? 2 : 1);
}
const NEED: Record<string, string> = { ">": "más de", "<": "menos de", ">=": "al menos", "<=": "como mucho" };
export const needText = (check: Check) => `${NEED[check.op]} ${checkValue(check.id, check.target)}`;

/* ---------- hooks ---------- */
export function useNow(ms: number) {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), ms);
    return () => clearInterval(id);
  }, [ms]);
  return now;
}

function useVisible() {
  const [visible, setVisible] = useState(!document.hidden);
  useEffect(() => {
    const update = () => setVisible(!document.hidden);
    document.addEventListener("visibilitychange", update);
    return () => document.removeEventListener("visibilitychange", update);
  }, []);
  return visible;
}

/** Poll while the tab is visible. Data of another path is never returned, so tests cannot mix. */
export function useLive<T>(path: string | null, ms: number) {
  const visible = useVisible();
  const result = useFetch<T>(path, visible && path ? ms : null);
  const { reload } = result;
  const wasVisible = useRef(visible);
  useEffect(() => {
    if (visible && !wasVisible.current) reload();
    wasVisible.current = visible;
  }, [visible, reload]);
  return { ...result, data: result.dataPath === path ? result.data : null };
}

/** After the program restarts it recalculates for minutes. Until then the last good answer stays, marked as old. */
export function useLastReady(next: Reasoning | null): Reasoning | null {
  const kept = useRef<Reasoning | null>(null);
  if (next?.state === "ready") kept.current = next;
  return next?.state !== "ready" && next?.state !== "unavailable" && kept.current ? { ...kept.current, stale: true } : next;
}

/** The same object until its content changes, so a refresh does not redraw the chart. */
export function useStable<T>(value: T): T {
  const kept = useRef(value);
  if (kept.current !== value && JSON.stringify(kept.current) !== JSON.stringify(value)) kept.current = value;
  return kept.current;
}

export function useStored(key: string, initial: string) {
  const [value, setValue] = useState(() => localStorage.getItem(key) ?? initial);
  const set = useCallback((next: string) => {
    localStorage.setItem(key, next);
    setValue(next);
  }, [key]);
  return [value, set] as const;
}

/** Like useState, but it survives leaving the test and reloading the page. It lasts until the tab closes. */
export function useKept<T>(key: string, initial: T) {
  const [value, setValue] = useState<T>(() => {
    const saved = sessionStorage.getItem(key);
    return saved === null ? initial : JSON.parse(saved);
  });
  const set = useCallback((next: T) => {
    sessionStorage.setItem(key, JSON.stringify(next));
    setValue(next);
  }, [key]);
  return [value, set] as const;
}
