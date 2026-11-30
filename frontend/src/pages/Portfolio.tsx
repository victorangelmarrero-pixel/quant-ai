import { useMemo, useState } from "react";
import { post } from "../api";
import Plot, { baseLayout } from "../components/Plot";
import { Chip, Details, Empty, Loading, Panel, Seg, Stat } from "../components/ui";
import { NA, isNum, money, num, pct, price, shortTime, tone } from "../format";
import { useApp } from "../state";
import { PositionsTable } from "./Terminal";

export default function Portfolio() {
  const { paper, mode } = useApp();
  const acct = paper.data?.exists ? paper.data : null;
  const [q, setQ] = useState("");
  const [res, setRes] = useState<"all" | "wins" | "losses">("all");
  const [dep, setDep] = useState("100");
  const [open, setOpen] = useState<number | null>(null);

  const trades = useMemo(
    () => (acct?.closed_trades || []).filter((t: any) => (!q || `${t.symbol} ${t.strategy} ${t.close_reason}`.toLowerCase().includes(q.toLowerCase())) && (res === "all" || (res === "wins" ? t.net_pnl_usd > 0 : t.net_pnl_usd <= 0))),
    [acct, q, res],
  );

  if (paper.loading && !paper.data) return <Loading />;
  if (!acct)
    return (
      <div className="h-full flex items-center justify-center">
        <div className="max-w-sm text-center">
          <h1 className="text-[15px] font-semibold mb-1">No simulated account</h1>
          <p className="text-mute text-sm mb-3">Create a $100 paper account to practise exactly as you would trade real money. No broker is involved and nothing is deposited anywhere.</p>
          <button className="btn btn-primary" onClick={async () => (await post("/api/paper/create", { initial: 100 }), paper.reload())}>Create $100 paper account</button>
        </div>
      </div>
    );

  const m = acct.mark;
  const hist = acct.equity_history || [];
  const x = hist.map((h: any) => h.ts);
  const unavailable = !isNum(m.day_pnl);
  const alloc = [
    { label: "Cash", value: m.cash },
    ...acct.positions.map((p: any) => ({ label: p.symbol, value: p.market_value })),
  ].filter((a) => a.value > 0);

  return (
    <div className="h-full overflow-y-auto p-3 flex flex-col gap-3">
      <div className="flex items-center gap-3">
        <h1 className="text-[15px] font-semibold">Portfolio</h1>
        <Chip color="amber">SIMULATED · {acct.account_id}</Chip>
        {/DEMO/.test(acct.label || "") && <Chip color="red" title={acct.label}>DEMONSTRATION DATA</Chip>}
        {mode !== "Paper" && <span className="text-xs text-mute">Showing the paper account regardless of mode.</span>}
      </div>

      <div className="flex border border-line bg-panel overflow-x-auto">
        <Stat label="Equity" value={money(m.equity)} />
        <Stat label="Deposited" value={money(m.deposited)} sub={`${acct.contributions.length} deposits + initial`} />
        <Stat label="Trading P&L (excl. deposits)" value={money(m.net_trading_pnl, true)} tone={tone(m.net_trading_pnl)} sub={isNum(m.deposited) && m.deposited ? pct(m.net_trading_pnl / m.deposited) + " of deposited" : undefined} />
        <Stat label="Realized" value={money(m.realized, true)} tone={tone(m.realized)} sub="closed trades, after costs" />
        <Stat label="Unrealized" value={money(m.unrealized, true)} tone={tone(m.unrealized)} sub="open positions" />
        <Stat label="Day P&L" value={unavailable ? NA : money(m.day_pnl, true)} tone={tone(m.day_pnl)} sub={unavailable ? "needs a prior-day mark" : undefined} />
      </div>

      <div className="grid grid-cols-[1fr_320px] gap-3">
        <Panel title="Equity vs money deposited" bodyClass="p-2" right={<button className="btn" onClick={async () => (await post("/api/paper/mark", {}), paper.reload())}>Record mark</button>}>
          {hist.length < 2 ? (
            <Empty title="Not enough history yet">The equity curve builds as the account is marked. Use “Record mark” or place trades.</Empty>
          ) : (
            <Plot
              height={250}
              data={[
                { x, y: hist.map((h: any) => h.equity), name: "Equity", mode: "lines", line: { color: "#4c8dff", width: 2 }, fill: "tozeroy", fillcolor: "rgba(76,141,255,0.06)" },
                { x, y: hist.map((h: any) => h.deposited), name: "Deposited", mode: "lines", line: { color: "#8590a3", width: 1.3, dash: "dot", shape: "hv" } },
              ]}
              layout={{ yaxis: { ...baseLayout().yaxis, tickprefix: "$", rangemode: "tozero" } }}
            />
          )}
        </Panel>
        <Panel title="Capital allocation" bodyClass="p-2">
          <Plot height={250} data={[{ type: "pie", hole: 0.62, labels: alloc.map((a) => a.label), values: alloc.map((a) => a.value), textinfo: "label+percent", textfont: { size: 10 }, marker: { colors: ["#2a3140", "#4c8dff", "#22b07d", "#d9a21b", "#b07cff", "#4cc9d9"], line: { color: "#10131a", width: 2 } }, sort: false }]} layout={{ showlegend: false, margin: { l: 8, r: 8, t: 8, b: 8 }, hovermode: "closest" }} />
        </Panel>
      </div>

      <div className="grid grid-cols-[1fr_340px] gap-3">
        <Panel title={`Open positions (${acct.positions.length})`} bodyClass="overflow-auto max-h-[240px]">
          <PositionsTable acct={acct} reload={paper.reload} mode={mode} />
        </Panel>
        <Panel title="Contributions" bodyClass="p-3 flex flex-col gap-2">
          <div className="text-xs text-mute">Recording a deposit only updates this simulation. Nothing here moves real money.</div>
          <div className="flex gap-2">
            <input className="input w-24 num" value={dep} onChange={(e) => setDep(e.target.value)} />
            <button className="btn btn-primary" onClick={async () => { await post("/api/paper/deposit", { amount: Number(dep) }); paper.reload(); }}>Record deposit</button>
          </div>
          <div className="overflow-auto max-h-[110px]">
            {acct.contributions.length === 0 ? <div className="text-xs text-dim">No deposits beyond the initial {money(acct.initial)}.</div> : (
              <table className="tbl"><tbody>{[...acct.contributions].reverse().map((c: any, i: number) => <tr key={i}><td className="num text-mute">{shortTime(c.ts)}</td><td className="num text-right">{money(c.amount)}</td></tr>)}</tbody></table>
            )}
          </div>
        </Panel>
      </div>

      <Panel
        title={`Trade history (${trades.length})`}
        right={<><input className="input w-40" placeholder="Search symbol, strategy…" value={q} onChange={(e) => setQ(e.target.value)} /><Seg value={res} options={["all", "wins", "losses"] as const} onChange={setRes} /></>}
        bodyClass="overflow-auto max-h-[360px]"
      >
        {trades.length === 0 ? (
          <Empty title="No closed trades">When you close a simulated position, the full record appears here: why it was opened, costs, and why it was closed.</Empty>
        ) : (
          <table className="tbl">
            <thead><tr><th>Closed</th><th>Symbol</th><th>Strategy</th><th className="text-right">Entry → Exit</th><th className="text-right">Gross</th><th className="text-right">Costs</th><th className="text-right">Net</th><th>Exit reason</th></tr></thead>
            <tbody>
              {trades.map((t: any, i: number) => (
                <>
                  <tr key={i} className="cursor-pointer" onClick={() => setOpen(open === i ? null : i)}>
                    <td className="num text-mute">{shortTime(t.closed_at)}</td><td className="num text-ink">{t.symbol}</td><td>{t.strategy}</td>
                    <td className="num text-right">{price(t.entry_price)} → {price(t.exit_price)}</td>
                    <td className={`num text-right ${tone(t.gross_pnl_usd)}`}>{money(t.gross_pnl_usd, true)}</td>
                    <td className="num text-right text-mute">{money(t.expected_entry_cost_usd + t.actual_exit_cost_usd + t.financing_usd)}</td>
                    <td className={`num text-right ${tone(t.net_pnl_usd)}`}>{money(t.net_pnl_usd, true)}</td>
                    <td className="text-mute">{t.close_reason.replace(/_/g, " ")}</td>
                  </tr>
                  {open === i && (
                    <tr key={`d${i}`}><td colSpan={8} className="bg-raise/40">
                      <div className="grid grid-cols-3 gap-4 text-xs py-1">
                        <div><div className="th mb-1">Why it was opened</div>{t.open_rationale}</div>
                        <div><div className="th mb-1">Size and leverage</div>{num(t.qty, 5)} units at {t.leverage}x. Chosen manually; no automatic sizing was recorded.</div>
                        <div><div className="th mb-1">Costs</div>Entry {money(t.expected_entry_cost_usd, false, 4)} (assumed) · exit {money(t.actual_exit_cost_usd, false, 4)} · financing {money(t.financing_usd, false, 4)}</div>
                      </div>
                    </td></tr>
                  )}
                </>
              ))}
            </tbody>
          </table>
        )}
      </Panel>
      <Details summary="How these numbers are calculated">
        Equity = cash + open positions at the latest price. Trading P&L = equity − total deposited, so deposits never count as profit. Costs are an assumed {acct.cost_bps_per_side} bps per side, not measured.
      </Details>
    </div>
  );
}
