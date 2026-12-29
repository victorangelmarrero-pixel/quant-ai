import { ReactNode, useCallback, useEffect, useRef, useState } from "react";
import { get } from "../api";
import { Figure } from "./motion";

/* ---------- data hooks ---------- */
export function useInterval(fn: () => void, ms: number | null) {
  const ref = useRef(fn);
  ref.current = fn;
  useEffect(() => {
    if (ms == null) return;
    const id = setInterval(() => ref.current(), ms);
    return () => clearInterval(id);
  }, [ms]);
}

export type Fetched<T> = { data: T | null; dataPath: string | null; error: string | null; loading: boolean; reload: () => void; updated: number | null };

export function useFetch<T = any>(path: string | null, refreshMs: number | null = null): Fetched<T> {
  const [data, setData] = useState<T | null>(null);
  const [dataPath, setDataPath] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [updated, setUpdated] = useState<number | null>(null);
  const seq = useRef(0);
  const load = useCallback(() => {
    if (!path) return;
    const my = ++seq.current;
    get<T>(path)
      .then((d) => {
        if (my !== seq.current) return;
        setData(d);
        setDataPath(path);
        setError(null);
        setUpdated(Date.now());
      })
      .catch((e) => my === seq.current && setError(String(e.message || e)))
      .finally(() => my === seq.current && setLoading(false));
  }, [path]);
  useEffect(() => {
    setLoading(true);
    load();
  }, [load]);
  useInterval(load, refreshMs);
  return { data, dataPath, error, loading, reload: load, updated };
}

/* ---------- layout primitives ---------- */
export function Panel({ title, right, children, className = "", bodyClass = "" }: { title?: ReactNode; right?: ReactNode; children: ReactNode; className?: string; bodyClass?: string }) {
  return (
    <section className={`bg-panel border border-line flex flex-col min-h-0 min-w-0 ${className}`}>
      {title !== undefined && (
        <header className="flex items-center justify-between h-8 px-3 border-b border-line shrink-0">
          <h2 className="th">{title}</h2>
          <div className="flex items-center gap-2 text-xs text-mute">{right}</div>
        </header>
      )}
      <div className={`min-h-0 flex-1 ${bodyClass}`}>{children}</div>
    </section>
  );
}

export function Stat({ label, value, sub, tone = "", hint }: { label: string; value: ReactNode; sub?: ReactNode; tone?: string; hint?: string }) {
  return (
    <div className="px-4 py-2 border-r border-line min-w-[128px]" title={hint}>
      <div className="th leading-4">{label}</div>
      <div className={`num text-[17px] leading-6 font-medium ${tone}`}>{typeof value === "string" && /^[-+$\d.,%]+$/.test(value) ? <Figure>{value}</Figure> : value}</div>
      {sub !== undefined && <div className="text-xs text-mute num leading-4">{sub}</div>}
    </div>
  );
}

const CHIP: Record<string, string> = {
  green: "text-up border-up/40 bg-up/10",
  red: "text-down border-down/40 bg-down/10",
  amber: "text-warn border-warn/40 bg-warn/10",
  blue: "text-info border-info/40 bg-info/10",
  gray: "text-mute border-line2 bg-raise",
};
export function Chip({ color = "gray", children, title }: { color?: keyof typeof CHIP; children: ReactNode; title?: string }) {
  return (
    <span title={title} className={`inline-flex items-center gap-1 px-1.5 h-[18px] whitespace-nowrap text-[11px] font-medium border rounded ${CHIP[color]}`}>
      {children}
    </span>
  );
}

export function Dot({ color }: { color: "green" | "red" | "amber" | "gray" | "blue" }) {
  const c = { green: "bg-up", red: "bg-down", amber: "bg-warn", gray: "bg-dim", blue: "bg-info" }[color];
  return <span className={`inline-block w-1.5 h-1.5 rounded-full ${c}`} />;
}

export function Freshness({ state }: { state?: string | null }) {
  const map: Record<string, [keyof typeof CHIP, string, string]> = {
    "real-time": ["green", "Real-time", "Live feed, current bar"],
    delayed: ["amber", "Delayed", "Free data source: newest bar is recent but not a real-time feed"],
    stale: ["red", "Stale", "Newest price is old; orders are blocked"],
    unavailable: ["gray", "No data", "No usable price available"],
  };
  const [c, label, hint] = map[state || "unavailable"] || map.unavailable;
  return (
    <Chip color={c} title={hint}>
      <Dot color={c === "green" ? "green" : c === "amber" ? "amber" : c === "red" ? "red" : "gray"} /> {label}
    </Chip>
  );
}

export function Empty({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="h-full min-h-[96px] flex flex-col items-center justify-center text-center px-6 py-6 gap-1">
      <div className="text-sm text-ink">{title}</div>
      {children && <div className="text-xs text-mute max-w-md">{children}</div>}
    </div>
  );
}

export function Loading({ label = "Loading" }: { label?: string }) {
  return (
    <div className="h-full min-h-[80px] flex items-center justify-center gap-2 text-xs text-mute">
      <span className="inline-block w-3 h-3 border-2 border-line2 border-t-info rounded-full animate-spin" /> {label}…
    </div>
  );
}

export function ErrorBox({ message, retry }: { message: string; retry?: () => void }) {
  return (
    <div className="h-full min-h-[80px] flex flex-col items-center justify-center gap-1.5 text-center px-4">
      <div className="text-sm text-down">Could not load this data</div>
      <div className="text-xs text-mute max-w-sm">The local API may be stopped or restarting. Start it with <span className="num text-ink">scripts/run_terminal.sh</span>, then retry.</div>
      <div className="text-[11px] text-dim num">{message}</div>
      {retry && (
        <button className="btn mt-1" onClick={retry}>
          Retry
        </button>
      )}
    </div>
  );
}

export function Seg<T extends string>({ value, options, onChange, labels }: { value: T; options: readonly T[]; onChange: (v: T) => void; labels?: Record<string, string> }) {
  return (
    <div className="seg">
      {options.map((o) => (
        <button key={o} data-on={o === value} onClick={() => onChange(o)}>
          {labels?.[o] ?? o}
        </button>
      ))}
    </div>
  );
}

export function Meter({ value, max = 1, color = "info", label }: { value: number; max?: number; color?: "info" | "up" | "warn" | "down"; label?: string }) {
  const w = Math.max(0, Math.min(100, (value / max) * 100));
  const c = { info: "bg-info", up: "bg-up", warn: "bg-warn", down: "bg-down" }[color];
  return (
    <div className="h-1.5 bg-line rounded-full overflow-hidden" title={label}>
      <div className={`h-full ${c}`} style={{ width: `${w}%` }} />
    </div>
  );
}

export function Details({ summary, children }: { summary: ReactNode; children: ReactNode }) {
  return (
    <details className="group text-xs">
      <summary className="cursor-pointer text-mute hover:text-ink select-none list-none flex items-center gap-1">
        <span className="inline-block transition-transform group-open:rotate-90">▸</span> {summary}
      </summary>
      <div className="mt-1.5 pl-3 border-l border-line2 text-mute">{children}</div>
    </details>
  );
}

/* ---------- resizable splitter (pointer driven, persisted) ---------- */
export function useSize(key: string, initial: number, min: number, max: number) {
  const [size, setSize] = useState(() => {
    try {
      const v = Number(localStorage.getItem(key));
      return v >= min && v <= max ? v : initial;
    } catch {
      return initial;
    }
  });
  useEffect(() => {
    try {
      localStorage.setItem(key, String(size));
    } catch {
      /* private mode */
    }
  }, [key, size]);
  return [size, (v: number | ((s: number) => number)) => setSize((s) => Math.max(min, Math.min(max, typeof v === "function" ? v(s) : v)))] as const;
}

export function Splitter({ dir, onDrag }: { dir: "h" | "v"; onDrag: (delta: number) => void }) {
  const start = (e: React.PointerEvent) => {
    e.preventDefault();
    let last = dir === "h" ? e.clientY : e.clientX;
    const move = (ev: PointerEvent) => {
      const cur = dir === "h" ? ev.clientY : ev.clientX;
      onDrag(cur - last);
      last = cur;
    };
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      document.body.style.cursor = "";
    };
    document.body.style.cursor = dir === "h" ? "row-resize" : "col-resize";
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  };
  return (
    <div
      onPointerDown={start}
      className={`shrink-0 bg-line hover:bg-info/60 transition-colors ${dir === "h" ? "h-[3px] cursor-row-resize" : "w-[3px] cursor-col-resize"}`}
      role="separator"
    />
  );
}
