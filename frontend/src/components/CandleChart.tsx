import {
  CandlestickSeries,
  ColorType,
  CrosshairMode,
  HistogramSeries,
  IChartApi,
  IPriceLine,
  ISeriesApi,
  ISeriesMarkersPluginApi,
  LineSeries,
  LineStyle,
  createChart,
  createSeriesMarkers,
} from "lightweight-charts";
import { useEffect, useRef, useState } from "react";
import { money } from "../format";
import { TradeMarker, trackerLink } from "../trades";
import { markerLabel, tradeOverlay } from "./TradeOverlay";

// Charting by TradingView Lightweight Charts(TM) - Apache-2.0, https://www.tradingview.com/lightweight-charts/
export type Bar = { t: number; o: number; h: number; l: number; c: number; v: number };
export type Ohlc = { o: number; h: number; l: number; c: number; v?: number; t?: string } | null;
export type Level = { price: number; title: string; color: string; dashed?: boolean };
export type Marker = { t: number; text: string; color: string; position: "aboveBar" | "belowBar"; shape: "arrowUp" | "arrowDown" | "circle" };
export type Indicators = { sma20: boolean; sma50: boolean; ema200: boolean; bb: boolean; rsi: boolean; vol: boolean };

const etFmt = new Intl.DateTimeFormat("en-US", { timeZone: "America/New_York", hourCycle: "h23", year: "numeric", month: "numeric", day: "numeric", hour: "numeric", minute: "numeric", second: "numeric" });
function etSeconds(t: number): number {
  const p: Record<string, number> = {};
  for (const x of etFmt.formatToParts(new Date(t * 1000))) if (x.type !== "literal") p[x.type] = Number(x.value);
  return Date.UTC(p.year, p.month - 1, p.day, p.hour, p.minute, p.second) / 1000;
}
const dayString = (t: number) => new Date(t * 1000).toISOString().slice(0, 10);

export function timeOf(t: number, daily: boolean, equity: boolean): any {
  if (daily) return dayString(t);
  return equity ? etSeconds(t) : t;
}

const sma = (v: number[], n: number) => v.map((_, i) => (i + 1 < n ? NaN : v.slice(i + 1 - n, i + 1).reduce((a, b) => a + b, 0) / n));
function ema(v: number[], n: number) {
  const k = 2 / (n + 1);
  const out: number[] = [];
  v.forEach((x, i) => out.push(i === 0 ? x : x * k + out[i - 1] * (1 - k)));
  return out.map((x, i) => (i + 1 < n ? NaN : x));
}
function bollinger(v: number[], n = 20, k = 2) {
  const m = sma(v, n);
  const sd = v.map((_, i) => {
    if (i + 1 < n) return NaN;
    const w = v.slice(i + 1 - n, i + 1);
    const mu = m[i];
    return Math.sqrt(w.reduce((a, b) => a + (b - mu) ** 2, 0) / n);
  });
  return { up: m.map((x, i) => x + k * sd[i]), lo: m.map((x, i) => x - k * sd[i]) };
}
function rsi(v: number[], n = 14) {
  const out: number[] = v.map(() => NaN);
  let g = 0;
  let l = 0;
  for (let i = 1; i < v.length; i++) {
    const d = v[i] - v[i - 1];
    const up = Math.max(d, 0);
    const dn = Math.max(-d, 0);
    if (i <= n) {
      g += up / n;
      l += dn / n;
      if (i === n) out[i] = l === 0 ? 100 : 100 - 100 / (1 + g / l);
    } else {
      g = (g * (n - 1) + up) / n;
      l = (l * (n - 1) + dn) / n;
      out[i] = l === 0 ? 100 : 100 - 100 / (1 + g / l);
    }
  }
  return out;
}

const UP = "#22b07d";
const DOWN = "#e5484d";

export default function CandleChart({
  bars,
  tf,
  equity,
  ind,
  levels,
  markers,
  executions,
  onCrosshair,
}: {
  bars: Bar[];
  tf: string;
  equity: boolean;
  ind: Indicators;
  levels: Level[];
  markers: Marker[];
  executions: TradeMarker[];
  onCrosshair: (o: Ohlc) => void;
}) {
  const host = useRef<HTMLDivElement>(null);
  const chart = useRef<IChartApi | null>(null);
  const candle = useRef<ISeriesApi<"Candlestick"> | null>(null);
  const extras = useRef<ISeriesApi<any>[]>([]);
  const lines = useRef<IPriceLine[]>([]);
  const markerApi = useRef<ISeriesMarkersPluginApi<any> | null>(null);
  const overlay = useRef<ReturnType<typeof tradeOverlay> | null>(null);
  const [hovered, setHovered] = useState<TradeMarker[]>([]);
  const [pinned, setPinned] = useState<TradeMarker[]>([]);
  const cb = useRef(onCrosshair);
  cb.current = onCrosshair;
  const fitted = useRef<string>("");

  useEffect(() => {
    if (!host.current) return;
    const c = createChart(host.current, {
      autoSize: true,
      layout: { background: { type: ColorType.Solid, color: "#0b0d12" }, textColor: "#8590a3", fontFamily: "Inter, -apple-system, system-ui, sans-serif", fontSize: 11 },
      grid: { vertLines: { color: "#141923" }, horzLines: { color: "#141923" } },
      crosshair: { mode: CrosshairMode.Normal, vertLine: { color: "#3b4458", labelBackgroundColor: "#2a3140" }, horzLine: { color: "#3b4458", labelBackgroundColor: "#2a3140" } },
      rightPriceScale: { borderColor: "#1f2531", scaleMargins: { top: 0.06, bottom: 0.2 } },
      timeScale: { borderColor: "#1f2531", timeVisible: true, secondsVisible: false, rightOffset: 6 },
    });
    chart.current = c;
    candle.current = c.addSeries(CandlestickSeries, { upColor: UP, downColor: DOWN, borderUpColor: UP, borderDownColor: DOWN, wickUpColor: UP, wickDownColor: DOWN, priceLineColor: "#4c8dff" });
    markerApi.current = createSeriesMarkers(candle.current, []);
    overlay.current = tradeOverlay(c, candle.current);
    c.subscribeCrosshairMove((p) => {
      const d: any = p.seriesData.get(candle.current as any);
      cb.current(d ? { o: d.open, h: d.high, l: d.low, c: d.close } : null);
      const hits = overlay.current?.hit(p.paneIndex === 0 ? p.point : undefined) ?? [];
      setHovered((previous) => previous.length === hits.length && previous.every((marker, i) => marker === hits[i]) ? previous : hits);
    });
    c.subscribeClick((p) => setPinned(overlay.current?.hit(p.paneIndex === 0 ? p.point : undefined) ?? []));
    return () => {
      c.remove();
      chart.current = null;
    };
  }, []);

  // data + indicators
  useEffect(() => {
    const c = chart.current;
    const s = candle.current;
    if (!c || !s) return;
    for (const x of extras.current) c.removeSeries(x);
    extras.current = [];
    // Markers and the crosshair reference the previous data's time type/index; clear both before swapping data.
    c.clearCrosshairPosition();
    markerApi.current?.setMarkers([]);
    const daily = tf === "1d";
    const T = bars.map((b) => timeOf(b.t, daily, equity));
    const data = bars.map((b, i) => ({ time: T[i], open: b.o, high: b.h, low: b.l, close: b.c }));
    s.setData(data);
    const closes = bars.map((b) => b.c);
    const line = (vals: number[], color: string, width = 1, style: LineStyle = LineStyle.Solid, pane = 0) => {
      const ls = c.addSeries(LineSeries, { color, lineWidth: width as any, lineStyle: style, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false }, pane);
      ls.setData(vals.map((v, i) => ({ time: T[i], value: v })).filter((p) => Number.isFinite(p.value)));
      extras.current.push(ls);
      return ls;
    };
    if (ind.vol) {
      const h = c.addSeries(HistogramSeries, { priceFormat: { type: "volume" }, priceScaleId: "vol", priceLineVisible: false, lastValueVisible: false });
      c.priceScale("vol").applyOptions({ scaleMargins: { top: 0.84, bottom: 0 } });
      h.setData(bars.map((b, i) => ({ time: T[i], value: b.v, color: b.c >= b.o ? "rgba(34,176,125,0.35)" : "rgba(229,72,77,0.35)" })));
      extras.current.push(h);
    }
    if (ind.sma20) line(sma(closes, 20), "#d9a21b");
    if (ind.sma50) line(sma(closes, 50), "#4c8dff");
    if (ind.ema200) line(ema(closes, 200), "#b07cff");
    if (ind.bb) {
      const b = bollinger(closes);
      line(b.up, "#5c667a", 1, LineStyle.Dotted);
      line(b.lo, "#5c667a", 1, LineStyle.Dotted);
    }
    if (ind.rsi) {
      const r = line(rsi(closes), "#4cc9d9", 1, LineStyle.Solid, 1);
      r.createPriceLine({ price: 70, color: "#5c667a", lineWidth: 1, lineStyle: LineStyle.Dotted, axisLabelVisible: false, title: "" });
      r.createPriceLine({ price: 30, color: "#5c667a", lineWidth: 1, lineStyle: LineStyle.Dotted, axisLabelVisible: false, title: "" });
      const pane = c.panes()[1];
      if (pane) pane.setHeight(110);
    }
    const key = `${tf}:${bars.length ? bars[0].t : 0}`;
    if (fitted.current !== key && bars.length) {
      const n = Math.min(bars.length, daily ? 160 : 140);
      c.timeScale().setVisibleLogicalRange({ from: bars.length - n, to: bars.length + 6 });
      fitted.current = key;
    }
  }, [bars, tf, equity, ind]);

  // position levels and markers
  useEffect(() => {
    const s = candle.current;
    if (!s) return;
    for (const l of lines.current) s.removePriceLine(l);
    lines.current = levels.map((l) => s.createPriceLine({ price: l.price, color: l.color, lineWidth: 1, lineStyle: l.dashed ? LineStyle.Dashed : LineStyle.Solid, axisLabelVisible: true, title: l.title }));
    const daily = tf === "1d";
    const ms = markers
      .filter((m) => bars.length && m.t >= bars[0].t)
      .map((m) => ({ time: timeOf(m.t, daily, equity), position: m.position, color: m.color, shape: m.shape, text: m.text }))
      .sort((a: any, b: any) => (a.time < b.time ? -1 : a.time > b.time ? 1 : 0));
    markerApi.current?.setMarkers(ms as any);
  }, [levels, markers, bars, tf, equity]);

  useEffect(() => {
    const barSeconds = tf === "1h" ? 3600 : tf === "5m" ? 300 : 60;
    const first = bars[0]?.t;
    const end = (bars[bars.length - 1]?.t ?? 0) + barSeconds;
    const points = tf === "1d" || first === undefined ? [] : executions.flatMap((marker) => {
      const stamp = Date.parse(marker.timestamp) / 1000;
      return stamp >= first && stamp <= end ? [{ marker, time: timeOf(stamp, false, equity) }] : [];
    });
    overlay.current?.setData(points);
    setHovered([]);
  }, [bars, executions, tf, equity]);

  const current = pinned.length ? pinned.flatMap((marker) => {
    const updated = executions.find((execution) => execution.trade_id === marker.trade_id && execution.leg === marker.leg);
    return updated ? [updated] : [];
  }) : hovered;

  return (
    <>
      <div ref={host} className="absolute inset-0" />
      {tf !== "1d" && current.length > 0 && (
        <div className={`absolute top-2 left-2 z-20 max-h-[85%] max-w-[80%] overflow-auto bg-raise border border-line2 p-2 text-xs shadow-xl ${pinned.length ? "" : "pointer-events-none"}`}>
          {pinned.length > 0 && <button className="btn float-right ml-2" onClick={() => setPinned([])}>Close</button>}
          {current.map((marker) => (
            <div key={`${marker.trade_id}:${marker.leg}`} className="mb-1">
              <div className="font-semibold">{markerLabel(marker)} · {marker.asset} · ${marker.price}</div>
              <div className="text-mute num">{marker.timestamp.replace("T", " ").replace("+00:00", " UTC")}</div>
              <div>{marker.source_label} · {marker.portfolio} · {marker.price_basis}</div>
              <div>{marker.reason.replaceAll("_", " ")} · net {money(marker.net_pnl_usd, true, 4)}</div>
              <a href={trackerLink(marker.trade_id)} tabIndex={pinned.length ? 0 : -1} className="text-info hover:underline">Open in Trade Tracker</a>
            </div>
          ))}
          {!pinned.length && <div className="text-mute">Click marker to open trade details</div>}
        </div>
      )}
    </>
  );
}
