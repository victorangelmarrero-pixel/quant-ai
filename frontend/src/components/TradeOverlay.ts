import { IChartApi, IPrimitivePaneRenderer, ISeriesApi, ISeriesPrimitive, LineSeries, Time } from "lightweight-charts";
import { TradeMarker } from "../trades";

type Execution = { marker: TradeMarker; time: Time };
type Point = { x: number; y: number };
const colors = { BUY: "#4c8dff", SELL: "#cbb7ff", stop: "#e5484d", "take-profit": "#22b07d" };

export function markerLabel({ side, kind }: TradeMarker) {
  if (kind === "stop") return `${side} · Stop loss`;
  if (kind === "take-profit") return `${side} · Take profit`;
  return side;
}

export function tradeOverlay(chart: IChartApi, candles: ISeriesApi<"Candlestick">) {
  const scale = chart.timeScale();
  // Whitespace reserves exact intraday times even if a candle is missing at an execution.
  const timeline = chart.addSeries(LineSeries, { visible: false, lastValueVisible: false, priceLineVisible: false });
  let executions: Execution[] = [];
  let pairs: Execution[][] = [];
  let redraw = () => {};
  const point = ({ time, marker }: Execution): Point | null => {
    const x = scale.timeToCoordinate(time);
    const y = candles.priceToCoordinate(marker.price);
    return x === null || y === null ? null : { x, y };
  };

  const renderer: IPrimitivePaneRenderer = {
    draw(target) {
      target.useMediaCoordinateSpace(({ context: ctx, mediaSize }) => {
        ctx.save();
        ctx.strokeStyle = "#809ac3";
        ctx.lineWidth = 1.5;
        ctx.setLineDash([4, 3]);
        for (const [entry, exit] of pairs) {
          const a = point(entry), b = point(exit);
          if (!a || !b) continue;
          ctx.beginPath();
          ctx.moveTo(a.x, a.y);
          ctx.lineTo(b.x, b.y);
          ctx.stroke();
        }
        ctx.setLineDash([]);
        ctx.font = "10px system-ui, sans-serif";
        for (const execution of executions) {
          const p = point(execution);
          if (!p || p.x < -12 || p.x > mediaSize.width + 12 || p.y < -12 || p.y > mediaSize.height + 12) continue;
          const { kind } = execution.marker;
          ctx.fillStyle = colors[kind];
          ctx.strokeStyle = "#0b0d12";
          ctx.beginPath();
          if (kind === "stop" || kind === "take-profit") {
            ctx.moveTo(p.x, p.y - 5);
            ctx.lineTo(p.x + 5, p.y);
            ctx.lineTo(p.x, p.y + 5);
            ctx.lineTo(p.x - 5, p.y);
          } else {
            const direction = kind === "BUY" ? -1 : 1;
            ctx.moveTo(p.x, p.y + 5 * direction);
            ctx.lineTo(p.x + 5, p.y - 4 * direction);
            ctx.lineTo(p.x - 5, p.y - 4 * direction);
          }
          ctx.closePath();
          ctx.fill();
          ctx.stroke();
          const text = kind === "stop" ? "STOP" : kind === "take-profit" ? "TP" : kind;
          ctx.strokeText(text, p.x + 8, p.y - 4);
          ctx.fillText(text, p.x + 8, p.y - 4);
        }
        ctx.restore();
      });
    },
  };
  const views = [{ zOrder: () => "top" as const, renderer: () => renderer }];
  const primitive: ISeriesPrimitive = {
    attached: ({ requestUpdate }) => { redraw = requestUpdate; },
    paneViews: () => views,
    autoscaleInfo(from, to) {
      const visible = executions.filter(({ time }) => {
        const index = scale.timeToIndex(time);
        return index !== null && index >= from && index <= to;
      });
      if (!visible.length) return null;
      const prices = visible.map(({ marker }) => marker.price);
      return { priceRange: { minValue: Math.min(...prices), maxValue: Math.max(...prices) } };
    },
  };
  candles.attachPrimitive(primitive);

  return {
    setData(data: Execution[]) {
      executions = data;
      const trades = new Map<string, Execution[]>();
      for (const execution of data) {
        const legs = trades.get(execution.marker.trade_id) ?? [];
        legs.push(execution);
        trades.set(execution.marker.trade_id, legs);
      }
      pairs = [...trades.values()].filter((legs) => legs.length === 2);
      timeline.setData([...new Set(data.map(({ time }) => time))].sort((a, b) => Number(a) - Number(b)).map((time) => ({ time })));
      redraw();
    },
    hit(p?: Point) {
      if (!p) return [];
      return executions.filter((execution) => {
        const position = point(execution);
        return position && Math.hypot(p.x - position.x, p.y - position.y) <= 9;
      }).map(({ marker }) => marker);
    },
  };
}
