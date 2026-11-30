import { useState } from "react";
import { Chip, Details, Empty, ErrorBox, Loading, Meter, Panel, Seg, useFetch } from "../components/ui";
import { NA, isNum, money, pct } from "../format";
import { useApp } from "../state";

const PROFILES = ["conservative", "balanced", "aggressive"] as const;
const LIMIT_LABELS: Record<string, [string, "pct" | "int" | "x"]> = {
  trade_risk: ["Risk per trade", "pct"],
  daily_loss: ["Daily loss limit", "pct"],
  drawdown: ["Drawdown halt", "pct"],
  total_loss: ["Total loss limit", "pct"],
  allocation: ["Maximum invested", "pct"],
  reserve: ["Cash reserve", "pct"],
  asset_exposure: ["Largest single asset (notional)", "pct"],
  cluster_exposure: ["Largest correlated group (notional)", "pct"],
  gross_exposure: ["Gross notional cap", "pct"],
  net_exposure: ["Net notional cap", "pct"],
  max_positions: ["Open positions", "int"],
  max_daily_trades: ["Trades per day", "int"],
  max_leverage: ["Leverage cap (research only)", "x"],
};
const pretty = (k: string) => LIMIT_LABELS[k]?.[0] ?? k.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase());
const fmtLimit = (k: string, v: unknown) => { const f = LIMIT_LABELS[k]?.[1]; return typeof v !== "number" ? String(v) : f === "pct" ? pct(v, 0, false) : f === "x" ? `${v}x` : String(v); };

export default function Risk() {
  const { research, paper } = useApp();
  const risk = useFetch<any>("/api/risk");
  const dec = useFetch<any>("/api/decisions?limit=300", 120_000);
  const [profile, setProfile] = useState<(typeof PROFILES)[number]>("balanced");
  if (risk.loading && !risk.data) return <Loading />;
  if (risk.error) return <ErrorBox message={risk.error} retry={risk.reload} />;
  const ks = risk.data.kill_switch;
  const r = research.data?.available ? research.data : null;
  const arm = r?.profiles?.[profile]?.risk_gated;
  const rej: any[] = arm?.rejections || [];
  const maxRej = Math.max(1, ...rej.map((x) => x.count));
  const limits = risk.data.profiles?.[profile] || {};
  const scalar = Object.entries(limits).filter(([, v]) => typeof v === "number" || typeof v === "boolean" || typeof v === "string");
  const acct = paper.data?.exists ? paper.data : null;

  return (
    <div className="h-full overflow-y-auto p-3 flex flex-col gap-3">
      <div className="flex items-center gap-3">
        <h1 className="text-[15px] font-semibold">Risk Center</h1>
        <Seg value={profile} options={PROFILES} onChange={setProfile} />
      </div>

      <div className="grid grid-cols-4 gap-3">
        <Tile title="Kill switch" value={ks.state === "ENGAGED" ? "Engaged" : ks.state === "clear" ? "Clear" : "Unavailable"} color={ks.state === "ENGAGED" ? "red" : ks.state === "clear" ? "green" : "gray"} sub={ks.state === "unavailable" ? ks.detail : "Blocks all new risk when engaged. Reset only from the CLI with a confirmation token."} />
        <Tile title="Live trading" value="Disabled" color="red" sub="No broker connected. Requires verified negative-balance protection and your written approval." />
        <Tile title="Paper exposure" value={acct ? pct(acct.mark.exposure_pct, 1, false) : NA} color="gray" sub={acct ? `${acct.positions.length} open · ${money(acct.mark.cash)} cash · 1x only, no liquidation risk` : "No paper account"} />
        <Tile title="Latest research verdict" value={r ? "No edge proven" : NA} color={r ? "amber" : "gray"} sub={r ? r.claim : "No research run available"} />
      </div>

      <div className="grid grid-cols-[1.2fr_1fr] gap-3">
        <Panel title="Why Quant AI is holding cash" right={arm ? <span>{profile} · {r.window.replace("_", " ")} · {arm.trades} trades</span> : undefined} bodyClass="p-3">
          {!arm ? <Empty title="No research run available" /> : (
            <>
              <p className="text-sm text-ink mb-3">
                {arm.cash_only ? "The risk engine blocked every candidate trade, so the account stayed fully in cash." : `${arm.trades} trades were allowed; the engine also blocked these candidates:`} Reasons across all blocked candidates:
              </p>
              <div className="flex flex-col gap-2.5">
                {rej.map((x) => (
                  <div key={x.code}>
                    <div className="flex justify-between text-sm"><span className="text-ink">{x.text}</span><span className="num text-mute">{x.count.toLocaleString()}</span></div>
                    <Meter value={x.count} max={maxRej} color="info" />
                    <div className="text-[11px] text-dim num">{x.code}</div>
                  </div>
                ))}
                {rej.length === 0 && <div className="text-sm text-mute">No rejections recorded.</div>}
              </div>
              <div className="text-[11px] text-dim mt-3">One candidate can be blocked for several reasons, so counts overlap. Quant AI only trades when validated evidence says the edge survives costs; cash is a valid position.</div>
            </>
          )}
        </Panel>

        <Panel title={`Limits · ${profile}`} bodyClass="p-3 overflow-auto">
          {scalar.length === 0 ? <Empty title="Limits unavailable" /> : (
            <>
              <table className="tbl"><tbody>
                {Object.keys(LIMIT_LABELS).filter((k) => k in limits).map((k) => [k, (limits as any)[k]] as [string, unknown]).map(([k, v]) => (
                  <tr key={k}><td className="text-mute">{pretty(k)}</td><td className="num text-right text-ink">{fmtLimit(k, v)}</td></tr>
                ))}
              </tbody></table>
              <Details summary="All fields (technical)"><pre className="num text-[11px] whitespace-pre-wrap">{JSON.stringify(limits, null, 1)}</pre></Details>
            </>
          )}
          <div className="text-[11px] text-dim mt-2">Frozen profile values. Aggressive widens research limits only; safety checks never change.</div>
        </Panel>
      </div>

      <div className="grid grid-cols-2 gap-3">
        <Panel title="Drawdown and tail risk by profile" bodyClass="p-0 overflow-auto">
          <table className="tbl">
            <thead><tr><th>Profile</th><th>Behaviour</th><th className="text-right">Max drawdown</th><th className="text-right">Longest underwater</th><th className="text-right">Trades</th></tr></thead>
            <tbody>
              {r && PROFILES.flatMap((p) => Object.entries<any>(r.profiles[p] || {}).map(([a, v]) => (
                <tr key={p + a}>
                  <td className="capitalize">{p}</td>
                  <td>{a === "risk_gated" ? <Chip color="blue">Quant AI</Chip> : <Chip color="amber">Hypothetical · {a.includes("floor") ? "floor" : "ceiling"}</Chip>}</td>
                  <td className="num text-right">{pct(v.max_drawdown, 1, false)}</td>
                  <td className="num text-right">{isNum(v.longest_drawdown_sessions) ? `${v.longest_drawdown_sessions} sessions` : NA}</td>
                  <td className="num text-right">{v.trades ?? NA}</td>
                </tr>
              )))}
            </tbody>
          </table>
          {!r && <Empty title="No research run available" />}
          <div className="p-2 text-[11px] text-dim">Probability of ruin and expected shortfall per size and leverage setup are in Strategy Lab. Chances come from resampling one historical window and describe the simulation, not the future.</div>
        </Panel>

        <Panel title="Recorded risk decisions" right={<span>{dec.data?.items?.length ?? 0} in the log</span>} bodyClass="p-3 overflow-auto">
          {!dec.data?.items?.length ? <Empty title="No decisions recorded" /> : (
            <div className="flex flex-col gap-2">
              {dec.data.summary.slice(0, 8).map((s: any) => (
                <div key={s.code}>
                  <div className="flex justify-between text-sm"><span className="text-ink">{s.text}</span><span className="num text-mute">{s.count}</span></div>
                  <Meter value={s.count} max={dec.data.summary[0].count} color="warn" />
                </div>
              ))}
              <Details summary="Technical codes"><div className="num text-[11px]">{dec.data.summary.map((s: any) => `${s.code} ×${s.count}`).join(" · ")}</div></Details>
              <div className="text-[11px] text-dim">Entries marked HYPOTHETICAL come from planning and research runs, not live execution.</div>
            </div>
          )}
        </Panel>
      </div>

      <div className="border border-down/30 bg-down/5 px-3 py-2 text-xs text-mute">
        <span className="text-down font-medium">Standing rule · </span>{risk.data.negative_balance_rule}
      </div>
    </div>
  );
}

function Tile({ title, value, sub, color }: { title: string; value: string; sub: string; color: "green" | "red" | "amber" | "gray" }) {
  const c = { green: "text-up", red: "text-down", amber: "text-warn", gray: "text-ink" }[color];
  return (
    <div className="bg-panel border border-line px-3 py-2.5">
      <div className="th">{title}</div>
      <div className={`text-[17px] font-medium leading-7 ${c}`}>{value}</div>
      <div className="text-xs text-mute leading-4">{sub}</div>
    </div>
  );
}
