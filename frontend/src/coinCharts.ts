export const ZONE = "America/Puerto_Rico";

export type CoinFill = {
  id: string; symbol: string; ts: string; side: "buy" | "sell"; price: number; qty: number;
  cost_usd: number; reason: string; version: string; capital: number; net_pnl_usd: number | null;
};

const FAMILY: Record<string, string> = { mean_reversion: "Reversión a la media", momentum: "Momentum", trend_following: "Tendencia" };
const EXIT: Record<string, string> = { fixed: "stop fijo", "trailing-atr": "stop móvil" };
const REASON: Record<string, string> = {
  above_sma200: "Por encima del promedio de 200 días", trend: "Bajó del promedio de 200 días",
  entry: "Señal de entrada", exit_long: "Señal de salida",
  time_exit: "Límite de tiempo", time_exit_session_forced: "Límite de tiempo",
  stop: "Stop de pérdida", stop_gap: "Stop de pérdida", stop_loss: "Stop de pérdida",
  noise_long: "Subió más de lo normal", noise_short: "Bajó más de lo normal: venta en corto",
  "noise_señal": "El movimiento perdió fuerza", noise_stop: "Stop de 1%", noise_cierre: "Cierre del día",
  target: "Objetivo de ganancia", target_gap: "Objetivo de ganancia", take_profit: "Objetivo de ganancia",
};

/** "momentum-2-trailing-atr" → "Momentum 2 · stop móvil". An unknown id is shown as it is. */
export function versionName(id: string) {
  if (id === "validated") return "Filtro de validación";
  if (id === "trend200") return "Sin stop";
  if (id === "trend200_stop15") return "Con stop de 15%";
  if (id === "noise") return "Zona de ruido";
  if (id === "T4") return "Promedio de 200 días";
  if (id === "CALMA") return "Calma y ruptura";
  if (id.startsWith("current-") && FAMILY[id.slice(8)]) return `${FAMILY[id.slice(8)]}, regla actual`;
  const m = /^(\w+?)-(\d+)-(.+)$/.exec(id);
  return m && FAMILY[m[1]] && EXIT[m[3]] ? `${FAMILY[m[1]]} ${m[2]} · ${EXIT[m[3]]}` : id;
}

export const reasonName = (reason: string) => REASON[reason] ?? reason.replaceAll("_", " ");

const stamp = new Intl.DateTimeFormat("es-PR", { timeZone: ZONE, day: "numeric", month: "short", hour: "numeric", minute: "2-digit", hour12: true });
export const localTime = (iso: string) => stamp.format(new Date(iso));
