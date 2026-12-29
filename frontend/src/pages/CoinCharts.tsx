import type { OHLCV } from "@luxalgo/vela";
import { useMemo, useState } from "react";
import { localTime, reasonName, versionName, type CoinFill } from "../coinCharts";
import { Chip, Empty, ErrorBox, Loading, Panel, useFetch } from "../components/ui";
import VelaChart from "../components/VelaChart";
import { money, price, tone } from "../format";

const API = "/api/coin-charts";
const REFRESH = 60_000;
const COINS: Record<string, string> = {
  "BTC/USD": "Bitcoin", "ETH/USD": "Ethereum", "SOL/USD": "Solana", "XRP/USD": "XRP",
  "DOGE/USD": "Dogecoin", "ADA/USD": "Cardano", "LINK/USD": "Chainlink", "LTC/USD": "Litecoin",
};
const ORDER = Object.keys(COINS);
const rank = (s: string) => (ORDER.indexOf(s) + ORDER.length + 1) % (ORDER.length + 1);

type Overview = {
  available: boolean; simulated_clock: boolean; start: string; as_of: string;
  symbols: string[]; versions: string[]; capitals: number[]; fills: CoinFill[];
};

export default function CoinCharts() {
  const run = useFetch<Overview>(API, REFRESH);
  const [coin, setCoin] = useState("BTC/USD");
  const [version, setVersion] = useState("all");
  const [capital, setCapital] = useState("all");
  const barsPath = `${API}/bars?symbol=${encodeURIComponent(coin)}`;
  const feed = useFetch<{ symbol: string; bars: OHLCV[] }>(barsPath, REFRESH);

  const all = run.data?.fills;
  const coinFills = useMemo(() => (all ?? []).filter((f) => f.symbol === coin), [all, coin]);
  const shown = useMemo(
    () => coinFills.filter((f) => (version === "all" || f.version === version) && (capital === "all" || f.capital === Number(capital))),
    [coinFills, version, capital],
  );
  // Fills arrive on every refresh as new objects; hand the chart a new array only when they changed.
  const signature = JSON.stringify(shown);
  const stable = useMemo(() => shown, [signature]); // eslint-disable-line react-hooks/exhaustive-deps

  if (!run.data) return run.error ? <ErrorBox message={run.error} retry={run.reload} /> : <Loading label="Cargando" />;
  if (!run.data.available) return <Empty title="Todavía no hay una prueba de criptomonedas" />;

  const { symbols, versions, capitals, start, as_of } = run.data;
  const ready = feed.data?.symbol === coin ? feed.data : null;
  const total = run.data.fills.length;
  return (
    <div className="h-full flex flex-col p-3 gap-3 text-sm" lang="es">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <div className="seg" aria-label="Moneda">
          {[...symbols].sort((a, b) => rank(a) - rank(b)).map((s) => {
            const n = run.data!.fills.filter((f) => f.symbol === s).length;
            return <button key={s} data-on={s === coin} aria-pressed={s === coin} onClick={() => setCoin(s)}>{COINS[s] ?? s}{n > 0 && ` (${n})`}</button>;
          })}
        </div>
        <label className="flex items-center gap-1.5 text-mute">Versión del bot
          <select className="bg-raise border border-line2 rounded px-2 h-7 text-ink" value={version} onChange={(e) => setVersion(e.target.value)}>
            <option value="all">Todas ({versions.length})</option>
            {versions.map((v) => <option key={v} value={v}>{versionName(v)}</option>)}
          </select>
        </label>
        <label className="flex items-center gap-1.5 text-mute">Cuenta
          <select className="bg-raise border border-line2 rounded px-2 h-7 text-ink" value={capital} onChange={(e) => setCapital(e.target.value)}>
            <option value="all">Todas</option>
            {capitals.map((c) => <option key={c} value={c}>{money(c, false, 0)}</option>)}
          </select>
        </label>
        {run.data.simulated_clock && <Chip color="amber">Ensayo simulado</Chip>}
        <span className="ml-auto text-xs text-mute">
          {run.error || feed.error ? <span className="text-down">Sin conexión; se muestran los últimos datos. </span> : null}
          Prueba desde {localTime(start)} · datos hasta {localTime(as_of)} (hora de Puerto Rico)
        </span>
      </div>

      <div className="relative flex-1 min-h-[280px] border border-line bg-panel">
        {ready ? <VelaChart key={coin} bars={ready.bars} fills={stable} />
          : feed.error ? <ErrorBox message={feed.error} retry={feed.reload} /> : <Loading label="Cargando precios" />}
      </div>

      <Panel title={`Compras y ventas · ${COINS[coin] ?? coin}`} className="shrink-0 max-h-[32%]" bodyClass="overflow-y-auto"
        right={<span>Gráficas: <a className="text-info hover:underline" href="https://velacharts.dev" target="_blank" rel="noreferrer">Vela</a>, de LuxAlgo</span>}>
        {shown.length === 0 ? (
          <p className="p-3 text-mute">
            {total === 0
              ? "El bot todavía no ha comprado ni vendido nada en esta prueba. Cuando lo haga, aparecerá aquí y encima de la gráfica."
              : coinFills.length > 0
                ? `Ninguna con este filtro. Esta moneda tiene ${coinFills.length} en total.`
                : "El bot todavía no ha comprado ni vendido esta moneda."}
          </p>
        ) : (
          <table className="w-full text-left text-xs">
            <thead className="text-mute"><tr>{["Hora", "Operación", "Versión del bot", "Cuenta", "Precio", "Costo", "Motivo", "Resultado neto"].map(
              (h) => <th key={h} className="px-3 py-1.5 font-medium">{h}</th>)}</tr></thead>
            <tbody>{[...shown].reverse().map((f) => (
              <tr key={f.id} className="border-t border-line">
                <td className="px-3 py-1.5 whitespace-nowrap">{localTime(f.ts)}</td>
                <td className={`px-3 ${f.side === "buy" ? "text-up" : "text-down"}`}>{f.side === "buy" ? "Compra" : "Venta"}</td>
                <td className="px-3">{versionName(f.version)}</td>
                <td className="px-3 num">{money(f.capital, false, 0)}</td>
                <td className="px-3 num">${price(f.price)}</td>
                <td className="px-3 num">{money(f.cost_usd)}</td>
                <td className="px-3">{reasonName(f.reason)}</td>
                <td className={`px-3 num ${tone(f.net_pnl_usd)}`}>{money(f.net_pnl_usd, true)}</td>
              </tr>))}</tbody>
          </table>
        )}
      </Panel>
    </div>
  );
}
