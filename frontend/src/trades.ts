import { NA } from "./format";

export const PHASE7 = "/api/phase7";
export const TRADE_SOURCES = {
  forward: "Forward paper",
  rehearsal: "Simulated rehearsal",
  backtest: "Historical backtest",
};
export type Source = keyof typeof TRADE_SOURCES;
export type Zone = "UTC" | "America/Puerto_Rico";

export type Trade = {
  trade_id: string;
  portfolio: string;
  capital: number | null;
  strategy: string;
  asset: string;
  direction: string;
  source: Source;
  source_label: string;
  outcome: "win" | "loss" | "breakeven" | "open";
  entry_ts: string;
  exit_ts: string | null;
  entry_price: number;
  exit_price: number | null;
  entry_reason: string;
  exit_reason: string | null;
  gross_pnl_usd: number | null;
  net_pnl_usd: number | null;
  cost_usd: number;
  entry_price_basis: string;
  exit_price_basis: string | null;
};

type JournalRecord<T = Record<string, unknown>> = {
  kind: string;
  event_id: string;
  hash: string;
  prev_hash: string;
  payload: T;
};

type Fill = {
  fill_ts: string;
  signal_ts: string;
  submit_ts: string;
  quote_ts: string | null;
  simulated_price: number;
  observed_price: number;
  original_bid: number | null;
  original_ask: number | null;
  quote_source: string;
  price_basis: string;
  reason: string;
  quantity: number;
  capital_allocated_usd: number;
  balance_before: number;
  balance_after: number;
  config_version: number;
  config_digest: string;
  cost_version?: string;
  flags?: string[];
  stop: number | null;
  take_profit: number | null;
};

export type TradeLeg = {
  observation: JournalRecord | null;
  signal_observation: JournalRecord | null;
  signal: JournalRecord | null;
  order: JournalRecord;
  fill: JournalRecord<Fill>;
  accounting: JournalRecord | null;
};

export type TradeDetail = Trade & {
  opening: JournalRecord | null;
  entry: TradeLeg;
  exit: TradeLeg | null;
  bracket_updates: { signal: JournalRecord; observation: JournalRecord | null }[];
  costs: Record<string, number>;
};

export type TradeMarker = {
  trade_id: string;
  asset: string;
  portfolio: string;
  source: Source;
  source_label: string;
  leg: "entry" | "exit";
  kind: "BUY" | "SELL" | "stop" | "take-profit";
  side: "BUY" | "SELL";
  timestamp: string;
  price: number;
  reason: string;
  net_pnl_usd: number | null;
  price_basis: string;
};

export type TradeMarkers = {
  asset: string;
  portfolios: Pick<TradeMarker, "portfolio" | "source" | "source_label">[];
  markers: TradeMarker[];
};

const timeFormatters = {
  UTC: formatter("UTC"),
  "America/Puerto_Rico": formatter("America/Puerto_Rico"),
};

function formatter(timeZone: Zone) {
  return new Intl.DateTimeFormat("en-CA", {
    timeZone, year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit",
    minute: "2-digit", second: "2-digit", hourCycle: "h23",
  });
}

export function tradeTime(timestamp: string | null, zone: Zone) {
  if (!timestamp) return NA;
  const parts = Object.fromEntries(timeFormatters[zone].formatToParts(new Date(timestamp)).map(({ type, value }) => [type, value]));
  return `${parts.year}-${parts.month}-${parts.day} ${parts.hour}:${parts.minute}:${parts.second}`;
}

export const trackerLink = (id: string) => `#trade-tracker?trade=${encodeURIComponent(id)}`;
