import { Chip, Details, Dot, Empty, ErrorBox, Loading, Meter, Panel, useFetch } from "../components/ui";
import { NA, ago, bytes } from "../format";

const TF_ORDER = ["1d", "1h", "5m", "1m"];
const READY: [string, string, boolean?][] = [
  ["paper_account", "Paper account created"],
  ["kill_switch_readable", "Kill switch readable"],
  ["snapshot", "Research snapshot available"],
  ["account_study_full", "Full $100-account study complete"],
  ["evaluation_full", "Full strategy evaluation complete"],
  ["validated_edge", "A strategy has passed every validation gate"],
  ["live_enabled", "Live trading is off (must stay off)", true],
];

export default function System() {
  const sys = useFetch<any>("/api/system", 30_000);
  if (sys.loading && !sys.data) return <Loading />;
  if (sys.error && !sys.data) return <ErrorBox message={sys.error} retry={sys.reload} />;
  const s = sys.data;
  const acq: any[] = [...s.acquisition].sort((a, b) => (a.provider + TF_ORDER.indexOf(a.timeframe)).localeCompare(b.provider + TF_ORDER.indexOf(b.timeframe)));
  const st = s.storage;
  const running = (n: string) => s.processes.find((p: any) => p.name === n);
  const runIcon = (r: any) => (r.status === "complete" ? <Dot color="green" /> : r.status === "unreadable" ? <Dot color="red" /> : <Dot color="blue" />);

  return (
    <div className="h-full overflow-y-auto p-3 flex flex-col gap-3">
      <div className="flex items-center gap-3">
        <h1 className="text-[15px] font-semibold">System</h1>
        <span className="text-xs text-mute">auto-refreshing every 30 s · updated {ago(sys.updated ? new Date(sys.updated).toISOString() : null)}</span>
      </div>

      <div className="grid grid-cols-3 gap-3">
        {[["Coinbase acquisition", "Coinbase acquisition"], ["Yahoo strategy evaluation", "Yahoo evaluation"], ["$100 account study", "$100 account study"]].map(([label, key]) => {
          const p = running(key);
          return (
            <div key={label} className="bg-panel border border-line px-3 py-2.5">
              <div className="th">{label}</div>
              <div className="flex items-center gap-2 mt-1">
                <Dot color={p ? "blue" : "gray"} />
                <span className="text-ink text-sm">{p ? "Running" : "Not running"}</span>
                {p && <span className="num text-xs text-mute">pid {p.pid} · {p.elapsed}</span>}
              </div>
            </div>
          );
        })}
      </div>

      <div className="grid grid-cols-[1.3fr_1fr] gap-3">
        <Panel title="Data acquisition" bodyClass="p-3">
          <div className="grid grid-cols-[110px_50px_1fr_90px] gap-x-3 gap-y-2 items-center text-sm">
            {acq.map((a) => {
              const tot = a.complete + a.pending + a.error;
              return (
                <>
                  <span key={a.provider + a.timeframe + "n"} className="text-ink capitalize">{a.provider}</span>
                  <span className="num text-mute">{a.timeframe}</span>
                  <Meter value={a.complete} max={tot} color={a.error ? "warn" : a.complete === tot ? "up" : "info"} />
                  <span className="num text-right text-mute">{a.complete}/{tot} series</span>
                </>
              );
            })}
          </div>
          <div className="mt-4">
            <div className="flex justify-between text-xs text-mute mb-1"><span>Storage</span><span className="num">{bytes(st.bytes)} of {bytes(st.budget_bytes)} · hard stop {bytes(st.hard_stop_bytes)}</span></div>
            <Meter value={st.bytes} max={st.budget_bytes} color={st.bytes > st.hard_stop_bytes ? "down" : "info"} />
          </div>
          {s.errors.length > 0 && (
            <div className="mt-3"><Details summary={<span className="text-warn">{s.errors.length} series currently in error · resuming the download retries them</span>}>
              {s.errors.map((e: any) => <div key={e.series} className="num text-[11px]">{e.series}: {e.detail}</div>)}
            </Details></div>
          )}
          <div className="mt-3"><Details summary="Download log (latest lines)"><pre className="num text-[11px] whitespace-pre-wrap">{s.log_tail.join("\n") || "no log"}</pre></Details></div>
        </Panel>

        <Panel title="Paper-trading readiness" bodyClass="p-3">
          <ul className="flex flex-col gap-1.5 text-sm">
            {READY.map(([k, label, mustBeOff]) => {
              const on = s.readiness[k];
              const good = mustBeOff ? !on : on;
              return (
                <li key={k} className="flex items-center gap-2">
                  <span className={good ? "text-up" : mustBeOff ? "text-down" : "text-dim"}>{good ? "✓" : "○"}</span>
                  <span className={good ? "text-ink" : "text-mute"}>{label}</span>
                </li>
              );
            })}
          </ul>
          <div className="text-[11px] text-dim mt-3 leading-4">Paper trading works now for practice. Quant AI will not trade by itself until a strategy passes every validation gate.</div>
        </Panel>
      </div>

      <div className="grid grid-cols-2 gap-3">
        <Panel title="Research runs" bodyClass="overflow-auto max-h-[260px]">
          {!s.runs.length ? <Empty title="No runs yet" /> : (
            <table className="tbl"><tbody>
              {s.runs.map((r: any) => (
                <tr key={r.name}>
                  <td className="w-5">{runIcon(r)}</td>
                  <td className="num text-ink">{r.name}</td>
                  <td className="text-mute">{r.kind}</td>
                  <td>{r.status === "complete" ? (r.quick ? <Chip color="amber">quick</Chip> : <Chip color="green">full</Chip>) : <Chip color="blue">{r.status}</Chip>}</td>
                  <td className="text-right text-mute num">{ago(r.updated)}</td>
                </tr>
              ))}
            </tbody></table>
          )}
        </Panel>
        <Panel title="Data coverage" bodyClass="p-3">
          <div className="text-xs text-mute mb-2">Snapshot <span className="num text-ink">{s.snapshot ?? NA}</span> (Yahoo, frozen for research)</div>
          {s.coverage?.length ? (
            <table className="tbl"><thead><tr><th>Timeframe</th><th>Earliest usable start</th><th className="text-right">Series ready</th></tr></thead><tbody>
              {s.coverage.map((c: any) => (
                <tr key={c.timeframe}><td className="num">{c.timeframe}</td><td className="num text-mute">{String(c.earliest_usable_start).slice(0, 10)}</td><td className="num text-right">{c.usable_series}/{c.total_series}</td></tr>
              ))}
            </tbody></table>
          ) : <div className="text-sm text-mute">Coverage summary not available. See validation.md in the snapshot folder.</div>}
          <div className="text-[11px] text-dim mt-2 leading-4">Yahoo intraday history is short by design (1h ≈ 2 years, 5m ≈ 55 days, 1m ≈ 25 days). Daily history reaches back to 2000.</div>
        </Panel>
      </div>
    </div>
  );
}
