export const NA = "—";
export const isNum = (x: unknown): x is number => typeof x === "number" && Number.isFinite(x);

export const money = (x: unknown, signed = false, digits = 2) => {
  if (!isNum(x)) return NA;
  const s = Math.abs(x).toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits });
  return `${x < 0 ? "-" : signed && x > 0 ? "+" : ""}$${s}`;
};
export const pct = (x: unknown, digits = 2, signed = true) => {
  if (!isNum(x)) return NA;
  const v = x * 100;
  return `${v < 0 ? "-" : signed && v > 0 ? "+" : ""}${Math.abs(v).toFixed(digits)}%`;
};
export const num = (x: unknown, digits = 2) =>
  isNum(x) ? x.toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits }) : NA;
export const price = (x: unknown) => {
  if (!isNum(x)) return NA;
  const d = x < 1 ? 5 : x < 100 ? 3 : 2;
  return x.toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d });
};
export const tone = (x: unknown) => (!isNum(x) || x === 0 ? "flat" : x > 0 ? "up" : "down");
export const ago = (iso?: string | null) => {
  if (!iso) return NA;
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  if (s < 90) return `${Math.max(0, Math.round(s))}s ago`;
  if (s < 5400) return `${Math.round(s / 60)}m ago`;
  if (s < 172800) return `${Math.round(s / 3600)}h ago`;
  return `${Math.round(s / 86400)}d ago`;
};
export const shortTime = (iso?: string | null) =>
  iso ? new Date(iso).toLocaleString("en-US", { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", hour12: false }) : NA;
export const bytes = (b: number) => (b > 1e9 ? `${(b / 1e9).toFixed(2)} GB` : `${(b / 1e6).toFixed(0)} MB`);
export const utcTime = (iso?: string | null) =>
  iso ? new Date(iso).toLocaleString("en-US", { timeZone: "UTC", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", hour12: false }) : NA;
