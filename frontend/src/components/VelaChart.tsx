import { Vela, createTheme, registerLocale, type OHLCV, type TimelineMark } from "@luxalgo/vela";
import es from "@luxalgo/vela/locales/es";
import { registerNativeIndicator, type NativeIndicatorContext } from "@luxalgo/vela/plugin";
import { useEffect, useRef } from "react";
import { money, price } from "../format";
import { play, type Scene } from "../trace";
import { ZONE, reasonName, versionName, type CoinFill } from "../coinCharts";

// Charting by Vela (LuxAlgo) - Apache-2.0, https://velacharts.dev. Its license requires the on-chart mark: keep it.
const HOUR = 3_600_000;
const UP = "#22b07d";
const DOWN = "#e5484d";
const TYPE = "quantai.fills";
const FONT = '"Avenir Next", -apple-system, sans-serif';
const dark = (background: string, grid: string, border: string, text: string) => createTheme({
  colors: { background, text, grid, border, up: "#5fd6a2", down: "#f59089" }, accent: "#d6d8dc", radius: "lg", font: FONT,
});
const LOOKS = {
  claro: createTheme({ colors: { background: "#ffffff", text: "#3d3d42", grid: "#f0f0f2", border: "#dcdce0", up: "#12875a", down: "#c93a36" }, accent: "#5c5c62", radius: "lg", font: FONT }),
  negro: dark("#0b0b0c", "#1c1c1f", "#333337", "#d4d4d8"),
};
export type Look = keyof typeof LOOKS;

export type SignalMark = { id: string; ts: string; title: string; reason: string; versions: string };

registerLocale(es);

/** An exit at the bell belongs to the last candle, not to one that never opens. */
const momentOf = (f: CoinFill) => Date.parse(f.ts) - (f.reason === "noise_cierre" ? 1 : 0);

/** The Nasdaq rule also sells short, so there a sale can open a trade and a purchase can close it. */
const actionOf = (f: CoinFill) => {
  if (f.version !== "noise") return f.side === "buy" ? "Compra" : "Venta";
  return f.net_pnl_usd !== null ? "Salida" : f.side === "buy" ? "Compra" : "Venta en corto";
};
const labelOf = (rows: CoinFill[]) => {
  const actions = [...new Set(rows.map(actionOf))];
  return actions.length > 1 ? actions.join(" y ").replace("y Venta", "y venta") : `${actions[0]}${rows.length > 1 ? ` ×${rows.length}` : ""}`;
};

// Only one of these charts is mounted at a time, so its fills can live in the module.
let fills: CoinFill[] = [];
let step = HOUR;
let repaint = () => {};

registerNativeIndicator({
  type: TYPE,
  title: "Compras y ventas",
  paneHint: "price",
  overlay: true,
  legend: false,
  catalog: false,
  inputsSchema: () => [],
  defaultInputs: () => ({}),
  create: () => {
    let ctx: NativeIndicatorContext | null = null;
    const draw = () => {
      if (!ctx) return;
      const groups = new Map<string, { time: number; side: CoinFill["side"]; rows: CoinFill[] }>();
      for (const f of fills) {
        const time = Math.floor(momentOf(f) / step) * step;
        const key = `${time}|${f.side}`;
        const group = groups.get(key) ?? { time, side: f.side, rows: [] };
        group.rows.push(f);
        groups.set(key, group);
      }
      const known = new Set(ctx.bars().map((bar) => bar.time));
      ctx.emit({
        labels: [...groups].map(([id, { time, side, rows }]) => {
          const buy = side === "buy";
          return {
            id,
            paneId: "",
            xloc: "bar_time",
            x: time,
            y: rows[0].price,
            // A fill in the hour that is still open has no candle yet: place it at its price.
            yloc: !known.has(time) ? "price" : buy ? "belowbar" : "abovebar",
            style: buy ? "label_up" : "label_down",
            text: labelOf(rows),
            color: buy ? UP : DOWN,
            textColor: "#ffffff",
            size: "small",
            textAlign: "center",
            fontFamily: "default",
            tooltip: rows.map((f) => `${versionName(f.version)} · ${money(f.capital, false, 0)} · $${price(f.price)}`).join("\n"),
          };
        }),
      });
    };
    return {
      start: (c) => { ctx = c; repaint = draw; draw(); },
      onBars: draw,
      onViewport: () => {},
      setInputs: () => {},
      suspend: () => {},
      resume: draw,
      stop: () => { ctx = null; },
    };
  },
});

const toMark = (f: CoinFill): TimelineMark => ({
  id: f.id,
  time: momentOf(f),
  title: `${actionOf(f)} · ${versionName(f.version)}`,
  tooltip: `${actionOf(f)} · ${versionName(f.version)}`,
  group: f.side,
  glyph: { shape: "circle", color: f.side === "buy" ? UP : DOWN, letter: actionOf(f)[0] },
  content: {
    panel: {
      items: [
        { type: "field", label: "Cuenta", value: money(f.capital, false, 0) },
        { type: "field", label: "Precio", value: `$${price(f.price)}` },
        { type: "field", label: "Motivo", value: reasonName(f.reason) },
        ...(f.net_pnl_usd == null ? [] : [{ type: "field" as const, label: "Resultado neto", value: money(f.net_pnl_usd, true) }]),
      ],
    },
  },
});

const toSignal = (s: SignalMark): TimelineMark => ({
  id: s.id,
  time: Date.parse(s.ts),
  title: s.title,
  tooltip: s.title,
  group: "signal",
  glyph: { shape: "circle", color: "#8e8e94", letter: "D" },
  content: {
    panel: {
      items: [
        { type: "field", label: "Motivo", value: s.reason },
        { type: "field", label: "Quién la vio", value: s.versions },
      ],
    },
  },
});

/** One coin. Mount with key={symbol}: new hours are swapped in place, so zoom and drawings survive. */
export default function VelaChart({ bars, fills: shown, signals, look, tools, minutes = 60, scene, take }: { bars: OHLCV[]; fills: CoinFill[]; signals?: SignalMark[]; look?: Look; tools?: boolean; minutes?: 30 | 60; scene?: Scene | null; take?: string }) {
  const host = useRef<HTMLDivElement>(null);
  const chart = useRef<Vela | null>(null);
  const loaded = useRef(bars);

  useEffect(() => {
    if (!host.current) return;
    const c = new Vela(host.current, {
      data: loaded.current,
      timeframe: minutes === 30 ? "30m" : "1h",
      ...(look ? { theme: LOOKS[look] } : { theme: "dark" as const, upColor: UP, downColor: DOWN }),
      locale: "es",
      ...(look && { drawings: { toolbar: !!tools } }),
      visibleRange: "1W",
    });
    c.renderer.set("timezone", ZONE);
    c.marks.defineGroup({ id: "buy", label: "Compras" }).defineGroup({ id: "sell", label: "Ventas" });
    if (signals) c.marks.defineGroup({ id: "signal", label: "Señales descartadas" });
    c.addNativeIndicator(TYPE);
    chart.current = c;
    const observer = new ResizeObserver(() => c.resize());
    observer.observe(host.current);
    return () => {
      observer.disconnect();
      c.destroy();
      chart.current = null;
      repaint = () => {};
    };
  }, []);

  useEffect(() => {
    if (loaded.current === bars || !chart.current) return;
    const last = (rows: OHLCV[]) => rows[rows.length - 1]?.time;
    if (last(loaded.current) !== last(bars)) void chart.current.setMarket({ data: bars });
    loaded.current = bars;
  }, [bars]);

  useEffect(() => {
    fills = shown;
    step = minutes * 60_000;
    repaint();
    chart.current?.marks.set([...shown.map(toMark), ...(signals ?? []).map(toSignal)]);
  }, [shown, signals]);

  // A new take plays from the start. The same take with fresh data only updates what is drawn.
  useEffect(() => {
    play(scene ? { id: take ?? "", scene, light: look === "claro" } : null);
    repaint();
    return () => play(null);
  }, [scene, take, look]);

  return <div ref={host} className="absolute inset-0" />;
}
