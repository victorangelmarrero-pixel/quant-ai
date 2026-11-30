import { useMemo, useState } from "react";
import Plot, { PALETTE, baseLayout } from "../components/Plot";
import { Chip, Details, Empty, ErrorBox, Loading, Panel, Seg, useFetch } from "../components/ui";
import { NA, isNum, money, num, pct } from "../format";
import { useApp } from "../state";

type Pt = [string, number];
type Curve = { id: string; label: string; group: "gated" | "hypothetical" | "benchmark"; pts: Pt[]; dashed?: boolean };

const WINDOWS = ["final_test", "walk_forward_oos"] as const;
const WLABEL = { final_test: "Final test (untouched)", walk_forward_oos: "Walk-forward OOS" };
const PROFILE_ORDER = ["conservative", "balanced", "aggressive"];
const ARM_LABEL: Record<string, string> = { risk_gated: "Quant AI", forced_participation_floor: "forced trading · floor", forced_participation_ceiling: "forced trading · ceiling" };

function returnsOf(pts: Pt[]) {
  const out: [string, number][] = [];
  for (let i = 1; i < pts.length; i++) if (pts[i - 1][1] > 0) out.push([pts[i][0], pts[i][1] / pts[i - 1][1] - 1]);
  return out;
}
function compound(r: [string, number][], key: (d: string) => string) {
  const m = new Map<string, number>();
  for (const [d, x] of r) m.set(key(d), (m.get(key(d)) ?? 1) * (1 + x));
  return [...m.values()].map((v) => v - 1);
}
function isoWeek(d: string) {
  const dt = new Date(d + "T00:00:00Z");
  const day = (dt.getUTCDay() + 6) % 7;
  dt.setUTCDate(dt.getUTCDate() - day + 3);
  const first = new Date(Date.UTC(dt.getUTCFullYear(), 0, 4));
  return `${dt.getUTCFullYear()}-${Math.round((+dt - +first) / 6048e5)}`;
}
const periodReturns = (pts: Pt[], p: "Daily" | "Weekly" | "Monthly") => {
  const r = returnsOf(pts);
  return p === "Daily" ? r.map((x) => x[1]) : compound(r, p === "Weekly" ? isoWeek : (d) => d.slice(0, 7));
};
const drawdown = (pts: Pt[]) => {
  let peak = -Infinity;
  return pts.map(([d, v]) => ((peak = Math.max(peak, v)), [d, v / peak - 1] as Pt));
};
const maxDD = (pts: Pt[]) => Math.min(0, ...drawdown(pts).map((p) => p[1]));

export default function StrategyLab() {
  const [win, setWin] = useState<(typeof WINDOWS)[number]>("final_test");
  const acct = useFetch<any>(`/api/research/account?window=${win}`);
  const grid = useFetch<any>("/api/research/grid");
  const strat = useFetch<any>("/api/research/strategies", 60_000);
  const [sel, setSel] = useState<Set<string> | null>(null);
  const [period, setPeriod] = useState<"Daily" | "Weekly" | "Monthly">("Monthly");
  const [metric, setMetric] = useState("net_return");
  const [inst, setInst] = useState("spot:1");
  const [heat, setHeat] = useState<"net_return" | "max_drawdown" | "trades">("net_return");
  const [style, setStyle] = useState("all");

  const curves: Curve[] = useMemo(() => {
    const a = acct.data;
    if (!a?.available) return [];
    const list: Curve[] = [];
    for (const p of PROFILE_ORDER) {
      const arms = a.profiles[p];
      if (!arms) continue;
      for (const [arm, r] of Object.entries<any>(arms))
        list.push({ id: `${p}:${arm}`, label: `${p[0].toUpperCase() + p.slice(1)} · ${ARM_LABEL[arm] ?? arm}`, group: arm === "risk_gated" ? "gated" : "hypothetical", pts: r.curve, dashed: arm !== "risk_gated" });
    }
    const b = a.benchmarks;
    if (b.SPY_buy_and_hold) list.push({ id: "spy", label: "S&P 500 (SPY) · price only", group: "benchmark", pts: b.SPY_buy_and_hold.curve });
    if (a.spy_total_return) list.push({ id: "spytr", label: "S&P 500 (SPY) · dividends reinvested*", group: "benchmark", pts: Object.entries<number>(a.spy_total_return.curve).map(([d, v]) => [d, v] as Pt) });
    if (b.equal_weight_universe_buy_and_hold) list.push({ id: "ew", label: "Equal-weight universe", group: "benchmark", pts: b.equal_weight_universe_buy_and_hold.curve });
    if (b.cash) list.push({ id: "cash", label: "Cash (0%)", group: "benchmark", pts: b.cash.curve });
    return list;
  }, [acct.data]);

  const chosen = sel ?? new Set(["balanced:risk_gated", "spy", "spytr", "cash"]);
  const shown = curves.filter((c) => chosen.has(c.id));
  const colorOf = (id: string) => PALETTE[curves.findIndex((c) => c.id === id) % PALETTE.length];
  const toggle = (id: string) => {
    const s = new Set(chosen);
    s.has(id) ? s.delete(id) : s.add(id);
    setSel(s);
  };

  const eqTraces = useMemo(
    () => shown.map((c) => ({ x: c.pts.map((p) => p[0]), y: c.pts.map((p) => p[1]), name: c.label, mode: "lines", line: { color: colorOf(c.id), width: c.group === "gated" ? 2.4 : 1.5, dash: c.dashed ? "dot" : "solid" }, hovertemplate: "$%{y:.2f}" })),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [shown.map((c) => c.id).join(), curves.length],
  );
  const ddTraces = shown.map((c) => ({ x: c.pts.map((p) => p[0]), y: drawdown(c.pts).map((p) => p[1] * 100), name: c.label, mode: "lines", line: { color: colorOf(c.id), width: 1.4 }, hovertemplate: "%{y:.1f}%" }));
  const histTraces = shown
    .filter((c) => c.id !== "cash")
    .map((c) => ({ x: periodReturns(c.pts, period).map((v) => v * 100), type: "histogram", name: c.label, opacity: 0.6, marker: { color: colorOf(c.id) }, nbinsx: 30 }));

  const scatter = useMemo(() => {
    const pts: any[] = [];
    for (const c of curves) {
      const end = c.pts.length ? c.pts[c.pts.length - 1][1] / c.pts[0][1] - 1 : NaN;
      pts.push({ name: c.label, group: c.group, x: -maxDD(c.pts) * 100, y: end * 100 });
    }
    return pts;
  }, [curves]);

  const rows: any[] = (strat.data?.strategies || []).filter((s: any) => style === "all" || s.style === style);
  const val = (r: any) => (metric === "excess_vs_spy" ? r.excess_vs_spy : r.metrics?.[metric]);
  const ranked = [...rows].filter((r) => isNum(val(r))).sort((a, b) => val(b) - val(a)).slice(0, 12);

  const cells = (grid.data?.cells || []).filter((c: any) => `${c.instrument}:${c.multiplier}` === inst && c.cohort === "ordinary");
  const sizes = [...new Set<number>(cells.map((c: any) => c.position_usd))].sort((a, b) => a - b);
  const allocs = [...new Set<number>(cells.map((c: any) => c.allocation_pct))].sort((a, b) => a - b);
  const z = sizes.map((s) => allocs.map((a) => {
    const c = cells.find((x: any) => x.position_usd === s && x.allocation_pct === a);
    return c && isNum(c[heat]) ? (heat === "trades" ? c[heat] : c[heat] * 100) : null;
  }));
  const insts = [...new Set<string>((grid.data?.cells || []).filter((c: any) => c.cohort === "ordinary").map((c: any) => `${c.instrument}:${c.multiplier}`))];

  if (acct.loading && !acct.data) return <Loading label="Loading research" />;
  if (acct.error) return <ErrorBox message={acct.error} retry={acct.reload} />;
  const a = acct.data;

  return (
    <div className="h-full overflow-y-auto p-3 flex flex-col gap-3">
      <div className="flex items-center gap-3 flex-wrap">
        <h1 className="text-[15px] font-semibold text-ink">Strategy Lab</h1>
        <Seg value={win} options={WINDOWS} labels={WLABEL} onChange={setWin} />
        {a?.available && (
          <>
            <Chip color={a.run.quick ? "amber" : "green"}>{a.run.quick ? "Quick run · small sample" : "Full run"}</Chip>
            <Chip color="red" title="All gates must pass on untouched data before any claim is made">{a.claim}</Chip>
            <span className="text-xs text-mute">
              {a.trial_counts.family} configurations counted in the multiple-testing family · run <span className="num">{a.run.name}</span>
            </span>
          </>
        )}
      </div>

      {!a?.available ? (
        <Panel><Empty title="No $100-account study available">Run <span className="num">python -m quant_ai.research account</span> to populate this page.</Empty></Panel>
      ) : (
        <>
          <div className="grid grid-cols-[1fr_270px] gap-3 h-[400px]">
            <Panel title="Growth of $100" right={<span>historical · not a forecast</span>} bodyClass="p-2">
              {shown.length ? <Plot data={eqTraces} height={352} layout={{ yaxis: { ...baseLayout().yaxis, tickprefix: "$" } }} /> : <Empty title="Select at least one curve" />}
            </Panel>
            <Panel title="Curves" bodyClass="overflow-y-auto p-2 text-sm" className="min-h-0">
              {(["gated", "hypothetical", "benchmark"] as const).map((g) => (
                <div key={g} className="mb-2">
                  <div className="th mb-1 flex items-center gap-1.5">
                    {g === "gated" ? "Quant AI (risk-gated)" : g === "hypothetical" ? "Hypothetical · forced to trade" : "Benchmarks"}
                    {g === "hypothetical" && <Chip color="amber" title="These bypass the validation gate on purpose to show the downside of trading without an edge. Not a recommendation.">HYPOTHETICAL</Chip>}
                  </div>
                  {curves.filter((c) => c.group === g).map((c) => (
                    <label key={c.id} className="flex items-center gap-2 py-0.5 cursor-pointer hover:text-ink text-mute">
                      <input type="checkbox" checked={chosen.has(c.id)} onChange={() => toggle(c.id)} />
                      <span className="inline-block w-2.5 h-0.5" style={{ background: colorOf(c.id) }} />
                      <span className="text-xs leading-4">{c.label}</span>
                    </label>
                  ))}
                </div>
              ))}
              <div className="text-[11px] text-dim leading-4">
                * Total-return proxy computed here from Yahoo-recorded dividends reinvested at the ex-date close (close-to-close, no taxes). The research run's own SPY benchmark is price-only
                {a.spy_total_return ? ` ($${a.spy_total_return.price_only_end.toFixed(2)} price-only vs $${a.spy_total_return.total_return_end.toFixed(2)} with ${a.spy_total_return.dividends_paid} dividends).` : "."}
              </div>
            </Panel>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <Panel title="Drawdown from peak" bodyClass="p-2">
              <Plot data={ddTraces} height={230} layout={{ yaxis: { ...baseLayout().yaxis, ticksuffix: "%" } }} />
            </Panel>
            <Panel title="Return distribution" right={<Seg value={period} options={["Daily", "Weekly", "Monthly"] as const} onChange={setPeriod} />} bodyClass="p-2">
              <Plot data={histTraces} height={230} layout={{ barmode: "overlay", xaxis: { ...baseLayout().xaxis, ticksuffix: "%" }, hovermode: "closest" }} />
              <div className="text-[11px] text-dim px-2">Cash is excluded (all zeros). Flat-cash curves produce no spread.</div>
            </Panel>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <Panel title="Risk versus return" bodyClass="p-2">
              <Plot
                height={260}
                data={(["gated", "hypothetical", "benchmark"] as const).map((g, i) => ({
                  x: scatter.filter((p) => p.group === g).map((p) => p.x),
                  y: scatter.filter((p) => p.group === g).map((p) => p.y),
                  text: scatter.filter((p) => p.group === g).map((p) => p.name),
                  mode: "markers",
                  name: g === "gated" ? "Quant AI" : g === "hypothetical" ? "Hypothetical forced" : "Benchmarks",
                  marker: { size: 10, color: ["#4c8dff", "#d9a21b", "#8590a3"][i], symbol: g === "hypothetical" ? "diamond" : "circle" },
                  hovertemplate: "%{text}<br>return %{y:.1f}% · max drawdown %{x:.1f}%<extra></extra>",
                }))}
                layout={{ xaxis: { ...baseLayout().xaxis, title: { text: "Max drawdown (%)", font: { size: 10 } } }, yaxis: { ...baseLayout().yaxis, title: { text: "Total return (%)", font: { size: 10 } }, ticksuffix: "%" }, hovermode: "closest" }}
              />
            </Panel>
            <Panel
              title="Strategy ranking"
              right={
                <>
                  <select className="input" value={style} onChange={(e) => setStyle(e.target.value)}>
                    {["all", "day", "swing", "longer"].map((s) => <option key={s} value={s}>{s === "all" ? "All horizons" : s}</option>)}
                  </select>
                  <select className="input" value={metric} onChange={(e) => setMetric(e.target.value)}>
                    {[["net_return", "Net return"], ["sharpe", "Sharpe"], ["sortino", "Sortino"], ["profit_factor", "Profit factor"], ["win_rate", "Win rate"], ["max_drawdown", "Max drawdown"], ["excess_vs_spy", "Excess vs SPY (price only)"]].map(([k, l]) => <option key={k} value={k}>{l}</option>)}
                  </select>
                </>
              }
              bodyClass="p-2 overflow-y-auto"
            >
              {strat.data?.available ? (
                <>
                  <div className="flex gap-2 mb-1 items-center">
                    <Chip color={strat.data.run.quick ? "amber" : "green"}>{strat.data.run.quick ? "Quick run" : "Full evaluation"}</Chip>
                    <Chip color="red">{strat.data.claim}</Chip>
                    <span className="text-xs text-mute">{rows.length} strategy rows · none passed the gates</span>
                  </div>
                  {ranked.length === 0 ? <Empty title="No rows match" /> : (
                    <div className="flex flex-col gap-1">
                      {ranked.map((r) => {
                        const v = val(r);
                        const mx = Math.max(...ranked.map((x) => Math.abs(val(x)))) || 1;
                        return (
                          <div key={r.id} className="grid grid-cols-[170px_1fr_64px] items-center gap-2 text-xs" title={`${r.strategy} · ${r.timeframe} · ${r.cohort} · ${r.symbols.length} symbols`}>
                            <span className="truncate text-mute">{r.style} · {r.timeframe} · {r.strategy.replace("_", " ")}{r.cohort !== "ordinary" ? " · lev/inv ETFs" : ""}</span>
                            <div className="h-2 bg-line relative"><div className={`absolute h-full ${v >= 0 ? "bg-up/70" : "bg-down/70"}`} style={{ width: `${(Math.abs(v) / mx) * 100}%` }} /></div>
                            <span className="num text-right">{["net_return", "max_drawdown", "win_rate", "excess_vs_spy"].includes(metric) ? pct(v, 1, metric === "excess_vs_spy") : num(v)}{r.insufficient && <span className="text-warn" title="Too few trades to trust"> *</span>}</span>
                          </div>
                        );
                      })}
                      <div className="text-[11px] text-dim mt-1">* too few trades for reliable statistics. Rankings are descriptive; correlated rows are not independent evidence.</div>
                    </div>
                  )}
                </>
              ) : (
                <Empty title={strat.data?.running?.length ? "Full strategy evaluation is still running" : "No strategy evaluation yet"}>
                  Per-strategy results appear here as soon as the evaluation writes its results. Per-strategy equity curves are not exported by the engine yet, so none are drawn.
                </Empty>
              )}
            </Panel>
          </div>

          <div className="grid grid-cols-[1fr_420px] gap-3">
            <Panel
              title="Position size × allocation heatmap"
              right={
                <>
                  <select className="input" value={inst} onChange={(e) => setInst(e.target.value)}>
                    {insts.map((i) => <option key={i} value={i}>{{ "spot:1": "Spot 1x", "margin:2": "Margin 2x (hypothetical)", "leveraged_etf:2": "Leveraged ETF 2x (synthetic)", "leveraged_etf:3": "Leveraged ETF 3x (synthetic)" }[i] ?? i}</option>)}
                  </select>
                  <Seg value={heat} options={["net_return", "max_drawdown", "trades"] as const} labels={{ net_return: "Net return", max_drawdown: "Drawdown", trades: "Trades" }} onChange={setHeat} />
                </>
              }
              bodyClass="p-2"
            >
              {grid.data?.available && cells.length ? (
                <Plot
                  height={300}
                  data={[{ type: "heatmap", x: allocs.map((a) => `${a}%`), y: sizes.map((s) => `$${s}`), z, colorscale: heat === "net_return" ? [[0, "#e5484d"], [0.5, "#161a23"], [1, "#22b07d"]] : [[0, "#161a23"], [1, "#d9a21b"]], zmid: heat === "net_return" ? 0 : undefined, hovertemplate: "size %{y} · allocation %{x}<br>%{z:.2f}<extra></extra>", colorbar: { thickness: 8, tickfont: { size: 9 } } }]}
                  layout={{ hovermode: "closest", margin: { l: 56, r: 10, t: 8, b: 40 }, xaxis: { ...baseLayout().xaxis, type: "category", title: { text: "Allocation of equity", font: { size: 10 } } }, yaxis: { ...baseLayout().yaxis, type: "category", title: { text: "Position size", font: { size: 10 } } } }}
                />
              ) : <Empty title="Grid not available" />}
              <div className="text-[11px] text-dim px-2">Training-window results on the selected momentum strategy (SPY). Used for selection only; the right panel shows frozen choices on untouched data. Leverage rows are HYPOTHETICAL scenarios; broker rules are unverified.</div>
            </Panel>
            <Panel title="Frozen choices on untouched data" bodyClass="overflow-auto">
              {grid.data?.holdout?.length ? (
                <table className="tbl">
                  <thead><tr><th>Setup</th><th className="text-right">Return</th><th className="text-right">Max DD</th><th className="text-right">Trades</th></tr></thead>
                  <tbody>
                    {grid.data.holdout.map((h: any, i: number) => (
                      <tr key={i} title={h.cohort}>
                        <td className="text-xs">{money(h.position_usd, false, 0)} · {h.allocation_pct}% · {h.instrument.replace("_", " ")} {h.multiplier}x{h.cohort !== "ordinary" ? " (real ETFs)" : ""}</td>
                        <td className={`num text-right ${h.net_return >= 0 ? "up" : "down"}`}>{pct(h.net_return)}</td>
                        <td className="num text-right">{pct(h.max_drawdown, 1, false)}</td>
                        <td className="num text-right">{h.trades ?? NA}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              ) : <Empty title="No holdout rows" />}
              <div className="p-2 text-[11px] text-dim leading-4">Compare these with SPY buy-and-hold on the same window above: a positive number here is not an edge unless it beats the benchmark and passes every gate.</div>
            </Panel>
          </div>

          {strat.data?.available && (
            <Panel title="Strategy table (final test)" bodyClass="overflow-auto max-h-[300px]">
              <table className="tbl">
                <thead><tr>{["Horizon", "Timeframe", "Strategy", "Instruments", "Net return", "SPY same window", "Max DD", "Sharpe", "Win rate", "Profit factor", "Trades", "Costs", "Verdict"].map((h) => <th key={h} className={h === "Horizon" || h === "Timeframe" || h === "Strategy" || h === "Instruments" || h === "Verdict" ? "" : "text-right"}>{h}</th>)}</tr></thead>
                <tbody>
                  {rows.map((r: any) => (
                    <tr key={r.id}>
                      <td>{r.style}</td><td className="num">{r.timeframe}</td><td>{r.strategy.replace("_", " ")}</td><td className="text-mute">{r.cohort}</td>
                      <td className="num text-right">{pct(r.metrics.net_return)}</td><td className="num text-right text-mute" title="Price-only SPY buy-and-hold over the same final-test window">{pct(r.spy_return)}</td><td className="num text-right">{pct(r.metrics.max_drawdown, 1, false)}</td>
                      <td className="num text-right">{num(r.metrics.sharpe)}</td><td className="num text-right">{pct(r.metrics.win_rate, 0, false)}</td>
                      <td className="num text-right">{num(r.metrics.profit_factor)}</td><td className="num text-right">{r.metrics.trade_count ?? NA}{r.insufficient ? "*" : ""}</td>
                      <td className="num text-right">{money(r.metrics.costs_usd)}</td>
                      <td><Details summary={<span className="text-mute">No claim · {(r.failed_gates || []).length} gate{(r.failed_gates || []).length === 1 ? "" : "s"} failed</span>}>{(r.failed_gates || []).map((g: string) => <div key={g}>{g}</div>)}</Details></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </Panel>
          )}
        </>
      )}
    </div>
  );
}
