import { useEffect, useRef, useState } from "react";

// Plotly is large; load it lazily so the terminal (Lightweight Charts only) starts fast.
let plotlyPromise: Promise<any> | null = null;
const loadPlotly = () => (plotlyPromise ??= import("plotly.js-dist-min").then((m: any) => m.default ?? m));

export const PALETTE = ["#4c8dff", "#22b07d", "#d9a21b", "#b07cff", "#4cc9d9", "#ff8a65", "#9aa5b8", "#e5484d"];

export const baseLayout = (extra: Record<string, unknown> = {}) => ({
  paper_bgcolor: "rgba(0,0,0,0)",
  plot_bgcolor: "rgba(0,0,0,0)",
  font: { family: "Inter, -apple-system, system-ui, sans-serif", size: 11, color: "#8590a3" },
  margin: { l: 44, r: 12, t: 44, b: 30 },
  xaxis: { gridcolor: "#1a1f2a", zerolinecolor: "#2a3140", linecolor: "#1f2531", tickfont: { size: 10 } },
  yaxis: { gridcolor: "#1a1f2a", zerolinecolor: "#2a3140", linecolor: "#1f2531", tickfont: { size: 10 } },
  legend: { orientation: "h", y: 1.02, yanchor: "bottom", x: 0, font: { size: 10.5 }, bgcolor: "rgba(0,0,0,0)" },
  hoverlabel: { bgcolor: "#161a23", bordercolor: "#2a3140", font: { family: "ui-monospace, Menlo, monospace", size: 11, color: "#d5d9e2" } },
  hovermode: "x unified",
  ...extra,
});

export default function Plot({ data, layout, height = 260, onClick, tools = false }: { data: any[]; layout?: Record<string, unknown>; height?: number; onClick?: (point: any) => void; tools?: boolean }) {
  const ref = useRef<HTMLDivElement>(null);
  const [ready, setReady] = useState(false);
  const click = useRef(onClick);
  click.current = onClick;
  useEffect(() => {
    let alive = true;
    loadPlotly().then((P) => {
      if (!alive || !ref.current) return;
      P.react(ref.current, data, { ...baseLayout(), height, autosize: true, ...layout }, { displayModeBar: tools, displaylogo: false, responsive: true });
      const el = ref.current as any;
      el.removeAllListeners?.("plotly_click");
      if (click.current) el.on("plotly_click", (e: any) => e.points?.[0] && click.current?.(e.points[0]));
      setReady(true);
    });
    return () => {
      alive = false;
    };
  }, [data, layout, height, tools]);
  useEffect(() => {
    const el = ref.current;
    return () => {
      if (el) loadPlotly().then((P) => P.purge(el));
    };
  }, []);
  return (
    <div className="relative w-full" style={{ height }}>
      {!ready && <div className="absolute inset-0 flex items-center justify-center text-xs text-dim">Rendering chart…</div>}
      <div ref={ref} className="w-full" style={{ height }} />
    </div>
  );
}
