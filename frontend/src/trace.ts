import type { OHLCV } from "@luxalgo/vela";
import { registerRendererLayer, type RendererLayerArgs } from "@luxalgo/vela/plugin";
import { reasonName, type CoinFill } from "./coinCharts";
import { isNum, price } from "./format";
import { VERDICT, plural, whenText, why, type Cell, type Decision, type Verdict } from "./live";
import { calm } from "./motion";

/**
 * A cursor that redraws, on the chart, what the bot already calculated and decided. It invents nothing:
 * a line appears only if its last value matches the one the bot's own rules gave for that hour.
 */
const HOUR = 3_600_000;
const TRACE = "quantai.trace";

/** Some tests keep months of candles. Only the last week and a half is on screen. */
const RECENT = 240;

type Tone = "buy" | "sell" | "skip" | "wait";
type Point = { time: number; price: number };
type Line = { name: string; tint: "first" | "second"; points: Point[] };
type Level = Point & { name: string; tone: Tone };
type Stop = Point & { title: string; text: string; tone: Tone };
export type Scene = { lines: Line[]; levels: Level[]; stops: Stop[]; end: Stop | null };

/** Same formula as quant_ai.indicators.ema: seeded by the first close, shown after n closes. */
function ema(closes: number[], n: number) {
  let value = closes[0];
  return closes.map((close, i) => { if (i) value += (close - value) * (2 / (n + 1)); return i >= n - 1 ? value : NaN; });
}
/** Same as quant_ai.indicators.bollinger: rolling mean and population deviation. */
function band(closes: number[], n: number, k: number) {
  return closes.map((_, i) => {
    if (i < n - 1) return NaN;
    const part = closes.slice(i - n + 1, i + 1), mean = part.reduce((a, b) => a + b, 0) / n;
    return mean - k * Math.sqrt(part.reduce((a, b) => a + (b - mean) ** 2, 0) / n);
  });
}
const same = (a: number, b: number | null | undefined, scale: number) => isNum(b) && Math.abs(a - b) <= scale * 1e-5;

function linesOf(bars: OHLCV[], cell: Cell): Line[] {
  const closes = bars.map((b) => b.close), at = closes.length - 1;
  const check = (id: string) => cell.checks.find((c) => c.id === id);
  const line = (name: string, tint: Line["tint"], values: number[]): Line => ({ name, tint, points: bars.flatMap((b, i) => (i >= bars.length - RECENT && isNum(values[i]) ? [{ time: b.time, price: values[i] }] : [])) });
  if (at < 0) return [];
  if (cell.family === "trend_following" || cell.family === "T4") {
    const fast = ema(closes, 20), slow = ema(closes, 50), c = check("ema");
    return same(fast[at], c?.value, closes[at]) && same(slow[at], c?.target, closes[at]) ? [line("Promedio de 20 horas", "first", fast), line("Promedio de 50 horas", "second", slow)] : [];
  }
  if (cell.family === "CALMA") {
    const shown = (i: number, n: number) => i >= Math.max(n, bars.length - RECENT);
    // The highest price of the 72 hours before each hour, and the average of 1,200 hours that includes it.
    const high = bars.map((_, i) => (shown(i, 72) ? Math.max(...bars.slice(i - 72, i).map((b) => b.high)) : NaN));
    const mean = closes.map((_, i) => (shown(i, 1199) ? closes.slice(i - 1199, i + 1).reduce((a, b) => a + b, 0) / 1200 : NaN));
    if (!same(high[at], check("high72")?.target, closes[at]) || !same(mean[at], check("sma50")?.target, closes[at])) return [];
    // An average far from the price falls outside the chart, so it is not drawn.
    const recent = bars.slice(-120), near = mean[at] >= Math.min(...recent.map((b) => b.low)) && mean[at] <= Math.max(...recent.map((b) => b.high));
    return [line("Máximo de 3 días", "first", high), ...(near ? [line("Promedio de 50 días", "second", mean)] : [])];
  }
  if (cell.family === "momentum") {
    const fast = ema(closes, 12), slow = ema(closes, 26);
    return same(fast[at] - slow[at], check("macd")?.value, closes[at]) ? [line("Promedio de 12 horas", "first", fast), line("Promedio de 26 horas", "second", slow)] : [];
  }
  if (cell.family === "mean_reversion") {
    const low = band(closes, 20, 2);
    return same(low[at], check("band")?.target, closes[at]) ? [line("Banda baja, donde busca comprar", "second", low)] : [];
  }
  return [];
}

const toneOf = (v: Verdict): Tone => (v === "buy" || v === "hold" ? "buy" : v === "sell" ? "sell" : "wait");

export function sceneOf(all: OHLCV[], cell: Cell | undefined, events: Decision[], fills: CoinFill[], version: string): Scene | null {
  if (!cell || !all.length) return null;
  const mine = (id: string) => (version !== "all" && version.startsWith(cell.family) ? id === version : id.startsWith(cell.family));
  const daily = cell.family.startsWith("trend200");
  // The bar that closed at the decision, never a later one.
  const closed = Date.parse(cell.at) - HOUR;
  const bars = all.filter((b) => b.time <= closed);
  const bar = bars[bars.length - 1];
  if (!bar || bar.time !== closed) return null;
  const known = new Map(all.map((b) => [b.time, b]));

  const trades = new Map<string, CoinFill[]>();
  for (const f of fills) if (mine(f.version)) {
    const key = `${Math.floor(Date.parse(f.ts) / HOUR) * HOUR}|${f.side}`;
    trades.set(key, [...(trades.get(key) ?? []), f]);
  }
  const done: Stop[] = [...trades].map(([key, rows]) => {
    const buy = rows[0].side === "buy";
    return { time: Number(key.split("|")[0]), price: rows[0].price, tone: buy ? "buy" as const : "sell" as const, title: `${buy ? "Compró" : "Vendió"} a $${price(rows[0].price)}`, text: buy ? plural(new Set(rows.map((f) => f.version)).size, "versión del bot", "versiones del bot") : reasonName(rows[0].reason) };
  }).sort((a, b) => a.time - b.time).slice(-4);

  const passed = new Map<string, Decision>();
  for (const e of events) if (e.symbol === cell.symbol && e.kind === "discarded" && e.versions.some(mine)) {
    const best = passed.get(e.at);
    if (!best || e.versions.filter(mine).length > best.versions.filter(mine).length) passed.set(e.at, e);
  }
  const skipped: Stop[] = [...passed.values()].flatMap((e) => {
    const b = known.get(Date.parse(e.at) - HOUR);
    return b ? [{ time: b.time, price: b.close, tone: "skip" as const, title: e.reason === "short_not_supported" ? "Señal de venta, no operó" : "Descartó comprar", text: why(e.reason) }] : [];
  }).sort((a, b) => a.time - b.time).slice(-2);

  const signal = events.find((e) => e.symbol === cell.symbol && e.kind === "signal" && e.at === cell.at && isNum(e.stop) && e.versions.some(mine));
  const levels: Level[] = signal ? [
    ...(isNum(signal.target) ? [{ time: bar.time, price: signal.target, name: "Meta", tone: "buy" as const }] : []),
    { time: bar.time, price: signal.stop!, name: "Límite de pérdida", tone: "sell" },
  ] : [];
  const ok = cell.checks.filter((c) => c.pass).length, need = cell.checks[0];
  return {
    lines: linesOf(bars, cell), levels, stops: [...done, ...skipped].sort((a, b) => a.time - b.time),
    end: {
      time: bar.time, price: bar.close, tone: toneOf(cell.verdict), title: `${whenText(cell.at)}: ${VERDICT[cell.verdict].toLowerCase()}`,
      text: daily && need && isNum(need.target) ? `Su promedio de 200 días está en $${price(need.target)}.` : `Cumple ${ok} de ${cell.checks.length} condiciones.`,
    },
  };
}

/* ---------- the drawing ---------- */
type XY = { x: number; y: number };
type Act = { kind: "line"; line: Line } | { kind: "level"; level: Level } | { kind: "stop"; stop: Stop; end: boolean };
type Take = { id: string; scene: Scene; light: boolean };

const TRAVEL = 560;
const LAST = { line: 2300, level: 650, stop: 850 };
/** Starts and stops with no jolt: speed and acceleration are zero at both ends. */
const ease = (t: number) => t * t * t * (t * (6 * t - 15) + 10);
const drift = (t: number) => (1 - Math.cos(Math.PI * t)) / 2;
const clamp = (v: number, a: number, b: number) => Math.min(b, Math.max(a, v));

// Only one chart is mounted at a time, so what it draws can live in the module. A repaint of the chart shows it.
let current: Take | null = null;
export const play = (next: Take | null) => { current = next; };

function create() {
  let canvas: HTMLCanvasElement | null = null;
  let id = "", began = 0, moving = false, frame = 0;
  let held: { key: string; x: number; y: number; ms: number } | null = null;
  let last: RendererLayerArgs | null = null;

  const draw = ({ coords, scale, bounds, nowMs, cursor }: RendererLayerArgs) => {
    if (!canvas) return;
    const g = canvas.getContext("2d"), take = current;
    if (!g) return;
    const { width, height, dpr } = coords;
    // The canvas also covers the axes, so its own size sets the scale, not the plot's.
    const wide = Math.round((canvas.clientWidth || width) * dpr), high = Math.round((canvas.clientHeight || height) * dpr);
    if (canvas.width !== wide || canvas.height !== high) { canvas.width = wide; canvas.height = high; }
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.clearRect(0, 0, wide / dpr, high / dpr);
    moving = false;
    if (!take) return;
    if (take.id !== id) { id = take.id; began = nowMs; held = null; }

    const { scene, light } = take;
    const top = bounds.top, bottom = bounds.top + bounds.height;
    const at = (p: Point): XY => ({ x: coords.timeToX(p.time), y: coords.priceToY(p.price, scale, bounds) });
    const ink: Record<Tone, string> = light ? { buy: "#12875a", sell: "#c93a36", skip: "#6d6d74", wait: "#6d6d74" } : { buy: "#5fd6a2", sell: "#f59089", skip: "#b4b4ba", wait: "#e4e4e8" };
    const tint = light ? { first: "#3a3b40", second: "#a8701a" } : { first: "#f1f1f4", second: "#e3b567" };
    const acts: Act[] = [
      ...scene.lines.map((line) => ({ kind: "line" as const, line })), ...scene.stops.map((stop) => ({ kind: "stop" as const, stop, end: false })),
      ...scene.levels.map((level) => ({ kind: "level" as const, level })), ...(scene.end ? [{ kind: "stop" as const, stop: scene.end, end: true }] : []),
    ];
    if (!acts.length) return;
    const right = width - 10;
    const spot = (a: Act, p: number): XY => {
      if (a.kind === "stop") return at(a.stop);
      if (a.kind === "level") { const from = at(a.level); return { x: from.x + (right - from.x) * p, y: from.y }; }
      if (!a.line.points.length) return { x: 0, y: bottom };
      const f = p * (a.line.points.length - 1), i = Math.min(a.line.points.length - 2, Math.floor(f));
      if (i < 0) return at(a.line.points[0]);
      const m = at(a.line.points[i]), n = at(a.line.points[i + 1]);
      return { x: m.x + (n.x - m.x) * (f - i), y: m.y + (n.y - m.y) * (f - i) };
    };

    const total = acts.reduce((sum, a) => sum + TRAVEL + LAST[a.kind], 0);
    const elapsed = calm() ? total : nowMs - began;
    moving = elapsed < total;
    const fade = (p: number, edge: number) => ease(clamp(Math.min(p, 1 - p) / edge, 0, 1));
    let clock = 0, hand: XY = { x: width * 0.5, y: bottom - 30 }, press = 0, shown: { stop: Stop; at: XY; alpha: number } | null = null, note: { text: string; at: XY; alpha: number } | null = null;
    g.save();
    g.beginPath(); g.rect(0, top, width, bounds.height); g.clip();
    g.lineJoin = g.lineCap = "round";
    for (const a of acts) {
      const travel = clamp((elapsed - clock) / TRAVEL, 0, 1), p = clamp((elapsed - clock - TRAVEL) / LAST[a.kind], 0, 1);
      if (elapsed <= clock) break;
      const start = spot(a, 0);
      if (travel < 1) {
        const t = ease(travel), bend = Math.sin(Math.PI * t) * Math.min(38, Math.hypot(start.x - hand.x, start.y - hand.y) / 7);
        hand = { x: hand.x + (start.x - hand.x) * t, y: hand.y + (start.y - hand.y) * t - bend };
        break;
      }
      clock += TRAVEL + LAST[a.kind];
      const far = a.kind === "line" ? drift(p) : ease(p), tip = spot(a, far);
      if (a.kind === "line") {
        g.beginPath();
        const until = far * (a.line.points.length - 1);
        a.line.points.forEach((point, i) => { if (i <= until) { const q = at(point); i ? g.lineTo(q.x, q.y) : g.moveTo(q.x, q.y); } });
        g.lineTo(tip.x, tip.y);
        g.strokeStyle = tint[a.line.tint]; g.lineWidth = 2.2; g.stroke();
        if (p < 1) note = { text: a.line.name, at: tip, alpha: fade(p, 0.1) };
      } else if (a.kind === "level") {
        g.beginPath(); g.setLineDash([5, 5]); g.moveTo(start.x, start.y); g.lineTo(tip.x, tip.y);
        g.strokeStyle = ink[a.level.tone]; g.lineWidth = 1.6; g.stroke(); g.setLineDash([]);
        if (p < 1) note = { text: `${a.level.name} $${price(a.level.price)}`, at: tip, alpha: fade(p, 0.22) };
      } else {
        const color = ink[a.stop.tone], grow = ease(clamp(p * 4, 0, 1));
        press = p < 0.22 ? Math.sin((p / 0.22) * Math.PI) : 0;
        if (p < 0.6) { g.beginPath(); g.arc(tip.x, tip.y, 6 + 24 * (p / 0.6), 0, 7); g.globalAlpha = 1 - p / 0.6; g.strokeStyle = color; g.lineWidth = 2; g.stroke(); g.globalAlpha = 1; }
        g.beginPath(); g.arc(tip.x, tip.y, 5.5 * grow, 0, 7); g.fillStyle = color; g.fill();
        g.lineWidth = 2; g.strokeStyle = light ? "#ffffff" : "#0b0b0c"; g.stroke();
        if (p < 1 || a.end) shown = { stop: a.stop, at: tip, alpha: a.end ? grow : fade(p, 0.22) };
      }
      hand = tip;
      if (p < 1) break;
    }
    // Once it is done, pointing at a dot brings its reason back.
    if (!moving && cursor) {
      let near = 14;
      for (const a of acts) if (a.kind === "stop") { const q = at(a.stop), d = Math.hypot(q.x - cursor.x, q.y - cursor.y); if (d < near) { near = d; shown = { stop: a.stop, at: q, alpha: 1 }; } }
    }

    const FONT = "'Avenir Next', -apple-system, sans-serif";
    const card = (key: string, anchor: XY, title: string, text: string, color: string, alpha: number) => {
      const small = `12px ${FONT}`, bold = `600 13px ${FONT}`, room = Math.min(230, width - 40);
      g.font = small;
      const rows: string[] = [];
      for (const word of text.split(" ").filter(Boolean)) { const row = rows[rows.length - 1]; if (row !== undefined && g.measureText(`${row} ${word}`).width <= room) rows[rows.length - 1] = `${row} ${word}`; else rows.push(word); }
      let w = Math.max(0, ...rows.map((r) => g.measureText(r).width));
      g.font = bold; w = Math.max(w, g.measureText(title).width) + 24;
      const h = 28 + rows.length * 16 + (rows.length ? 4 : 0);
      let x = clamp(anchor.x - w - 16 > 4 ? anchor.x - w - 16 : anchor.x + 26, 4, width - w - 4), y = clamp(anchor.y - h - 12, top + (x < 130 ? 32 : 4), bottom - h - 4); // the chart's own legend sits top left
      // The card glides after the cursor instead of copying every bump of the line.
      if (held?.key === key && moving) { const k = 1 - Math.exp(-Math.max(0, nowMs - held.ms) / 110); x = held.x + (x - held.x) * k; y = held.y + (y - held.y) * k; }
      held = { key, x, y, ms: nowMs };
      g.globalAlpha = alpha;
      g.beginPath(); g.roundRect(x, y, w, h, 11); g.fillStyle = light ? "rgb(255 255 255 / 0.95)" : "rgb(40 40 44 / 0.95)"; g.fill();
      g.lineWidth = 1; g.strokeStyle = light ? "rgb(0 0 0 / 0.14)" : "rgb(255 255 255 / 0.2)"; g.stroke();
      g.textBaseline = "alphabetic"; g.fillStyle = color; g.fillText(title, x + 12, y + 19);
      g.font = small; g.fillStyle = light ? "#3c3c40" : "#d8d8dc"; rows.forEach((r, i) => g.fillText(r, x + 12, y + 37 + i * 16));
      g.globalAlpha = 1;
    };
    if (note) card(note.text, note.at, note.text, "", light ? "#1d1d1f" : "#f4f4f6", note.alpha);
    else if (shown) card(`${shown.stop.time} ${shown.stop.title}`, shown.at, shown.stop.title, shown.stop.text, ink[shown.stop.tone], shown.alpha);

    const s = 1 - press * 0.18;
    g.translate(clamp(hand.x, 0, width - 14), clamp(hand.y, top, bottom - 20)); g.scale(s * 1.15, s * 1.15);
    g.shadowColor = "rgb(0 0 0 / 0.45)"; g.shadowBlur = 6; g.shadowOffsetY = 2;
    g.beginPath(); for (const [x, y] of [[0, 0], [0, 16.5], [3.9, 12.9], [6.5, 18.9], [9.2, 17.7], [6.7, 11.9], [12, 11.9]]) g.lineTo(x, y); g.closePath();
    g.fillStyle = "#ffffff"; g.fill(); g.shadowColor = "transparent"; g.lineWidth = 1.2; g.strokeStyle = "#1b1b1d"; g.stroke();
    g.restore();
  };
  // Its own frames: only this canvas is redrawn while the cursor moves, not the whole chart.
  const step = () => {
    frame = 0;
    if (last) draw({ ...last, nowMs: performance.now(), cursor: null });
    if (canvas && moving) frame = requestAnimationFrame(step);
  };
  return {
    mount: (c: HTMLCanvasElement) => { canvas = c; },
    render: (args: RendererLayerArgs) => { last = args; draw(args); if (moving && !frame) frame = requestAnimationFrame(step); },
    destroy: () => { cancelAnimationFrame(frame); canvas = last = null; },
  };
}

registerRendererLayer({ id: TRACE, placement: "top", repaintOnCursor: true, create });
