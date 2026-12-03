import { Chip, Details, Dot, Empty, ErrorBox, Loading, Meter, Panel, useFetch } from "../components/ui";
import { NA, ago, bytes, pct } from "../format";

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

type DatasetHealth = {
  last_success: string | null;
  age_seconds: number | null;
  stale: boolean;
  last_error: string | null;
  reliability: string;
  rows: number;
};
type Gate = { passed: boolean; reason: string };
type ModelList = { models: string[]; error: string | null };
type Debate = {
  symbol: string | null;
  as_of: string | null;
  recorded_at: string | null;
  final: string | null;
  reasons: string[];
  judge: { decision: string | null; disagreement: string | null } | null;
  analysts: Record<string, { status: string | null; reason: string | null }>;
  rounds: Record<string, string | null>;
};
type QlibStudy = {
  status: "not_run" | "unavailable" | "recorded";
  run_dir?: string;
  timestamp?: string;
  verdict?: unknown;
  criteria?: Record<string, unknown>;
  net_returns?: Record<string, number | null>;
};
type Integrations = {
  openbb: { venv_exists: boolean | null; datasets: Record<string, DatasetHealth> };
  ollama: {
    installed: ModelList;
    loaded: ModelList;
    worker: Gate;
    power: Gate;
    free_memory_bytes: number | null;
    memory: Record<string, Gate & { required_bytes: number }>;
  };
  debates: Debate[];
  qlib: QlibStudy;
  errors: { source: string; timestamp: string | null; decision: string | null; reason: string | null }[];
  skills: { name: string; description: string }[];
};

function GateRow({ label, gate }: { label: string; gate: Gate }) {
  return (
    <li className="flex items-baseline gap-2">
      <Chip color={gate.passed ? "green" : "red"}>{gate.passed ? "Pass" : "Fail"}</Chip>
      <span><span className="text-ink">{label}</span> <span className="text-mute">{gate.reason}</span></span>
    </li>
  );
}

function Models({ label, list, empty }: { label: string; list: ModelList; empty: string }) {
  return (
    <div className="flex flex-wrap items-center gap-2">
      <span className="th">{label}</span>
      {list.error ? <span className="text-down">{list.error}</span> : list.models.length
        ? list.models.map((model) => <Chip key={model}>{model}</Chip>)
        : <span className="text-mute">{empty}</span>}
    </div>
  );
}

function verdictText(value: unknown): string {
  if (typeof value === "boolean") return value ? "Pass" : "Fail";
  if (typeof value === "string") return value;
  if (value && typeof value === "object") {
    const criterion = value as { passed?: unknown; pass?: unknown; verdict?: unknown };
    return verdictText(criterion.passed ?? criterion.pass ?? criterion.verdict);
  }
  return "Verdict not recorded";
}

function QlibResult({ study }: { study: QlibStudy }) {
  if (study.status === "not_run") return <Empty title="Not run">No Qlib weekly ETF study summary was found.</Empty>;
  if (study.status === "unavailable") return <Empty title="Study summary unavailable">See the integration errors log for details.</Empty>;
  const criteria = Object.entries(study.criteria ?? {});
  return (
    <div className="p-3 flex flex-col gap-2">
      <div>Overall verdict · <span className="font-medium">{verdictText(study.verdict)}</span></div>
      <div className="text-xs text-mute break-all">{study.run_dir} · {study.timestamp ? new Date(study.timestamp).toLocaleString() : "Timestamp unavailable"}</div>
      <table className="tbl">
        <thead><tr><th>Portfolio</th><th className="text-right">Net return</th></tr></thead>
        <tbody>
          {([["study", "Qlib"], ["spy", "SPY"], ["equal_weight", "Equal weight"]] as const).map(([key, label]) => (
            <tr key={key}><td>{label}</td><td className="num text-right">{study.net_returns?.[key] == null ? "Not recorded" : pct(study.net_returns[key])}</td></tr>
          ))}
        </tbody>
      </table>
      {criteria.length ? (
        <table className="tbl"><thead><tr><th>Criterion</th><th>Verdict</th></tr></thead><tbody>
          {criteria.map(([criterion, verdict]) => (
            <tr key={criterion}><td>{criterion.replaceAll("_", " ")}</td><td>{verdictText(verdict)}</td></tr>
          ))}
        </tbody></table>
      ) : <div className="text-mute">No criterion verdicts were recorded in this summary.</div>}
    </div>
  );
}

function IntegrationsSection() {
  const integrations = useFetch<Integrations>("/api/integrations", 30_000);
  const data = integrations.data;
  return (
    <section className="flex flex-col gap-3" aria-labelledby="integrations-title">
      <h2 id="integrations-title" className="text-[15px] font-semibold">Integrations &amp; AI research</h2>
      {integrations.error && <ErrorBox message={integrations.error} retry={integrations.reload} />}
      {integrations.loading && !data && <Loading label="Reading integrations" />}
      {data && (
        <div className="grid grid-cols-1 xl:grid-cols-2 gap-3">
          <Panel title="Data sources & freshness" right={data.openbb.venv_exists == null ? "OpenBB environment unreadable" : data.openbb.venv_exists ? "OpenBB environment found" : "OpenBB environment missing"} bodyClass="overflow-x-auto">
            {Object.keys(data.openbb.datasets).length ? (
              <table className="tbl">
                <thead><tr><th>OpenBB dataset</th><th>Status</th><th>Last success</th><th>Reliability</th><th className="text-right">Rows</th></tr></thead>
                <tbody>
                  {Object.entries(data.openbb.datasets).map(([name, health]) => {
                    const status = health.last_error ? ["red", "Error"] as const
                      : !health.last_success ? ["gray", "No cache"] as const
                      : health.stale ? ["amber", "Stale"] as const : ["green", "OK"] as const;
                    return (
                      <tr key={name}>
                        <td className="num">{name}</td>
                        <td><Chip color={status[0]} title={health.last_error ?? undefined}><Dot color={status[0]} />{status[1]}</Chip></td>
                        <td className="num text-mute" title={health.last_success ?? undefined}>{health.last_success ? ago(health.last_success) : "No successful fetch"}</td>
                        <td>{health.reliability}</td>
                        <td className="num text-right">{health.last_success ? health.rows.toLocaleString() : NA}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            ) : <Empty title="OpenBB health unavailable">See the integration errors log for details.</Empty>}
          </Panel>

          <Panel title="Local AI · Ollama" bodyClass="p-3 flex flex-col gap-2">
            <Models label="Installed" list={data.ollama.installed} empty="Ollama reports no installed models." />
            <Models label="Loaded" list={data.ollama.loaded} empty="Ollama reports no models loaded." />
            <ul className="flex flex-col gap-1.5 mt-1">
              <GateRow label="Paper worker" gate={data.ollama.worker} />
              <GateRow label="Power" gate={data.ollama.power} />
              <li className="text-mute">Strictly free memory · {data.ollama.free_memory_bytes == null ? "Unavailable" : bytes(data.ollama.free_memory_bytes)} · 2,048-token baseline</li>
              {Object.entries(data.ollama.memory).map(([model, gate]) => (
                <GateRow key={model} label={`${model} · ${bytes(gate.required_bytes)} required`} gate={gate} />
              ))}
            </ul>
            <p className="text-xs text-mute">The debate can only veto a deterministic candidate. The risk engine has final say.</p>
          </Panel>

          <Panel title="Recent debates" bodyClass="max-h-[360px] overflow-auto">
            {data.debates.length ? data.debates.map((debate, index) => (
              <div key={`${debate.recorded_at}/${debate.symbol}/${index}`} className="px-3 py-2 border-b border-line last:border-b-0">
                <Details summary={<span className="inline-flex flex-wrap gap-2 items-center">
                  <span className="font-medium">{debate.symbol ?? "Symbol unavailable"}</span>
                  <Chip>{debate.final ?? "Outcome unavailable"}</Chip>
                  <span className="text-mute" title={debate.as_of ?? undefined}>{debate.as_of ? new Date(debate.as_of).toLocaleString() : "Cutoff unavailable"}</span>
                </span>}>
                  {([["bull", "Bull"], ["bear", "Bear"], ["bull_rebuttal", "Bull rebuttal"]] as const).map(([role, label]) => (
                    <div key={role}><b>{label}</b> · {debate.rounds[role] ?? "No argument recorded"}</div>
                  ))}
                  <div><b>Judge</b> · {debate.judge?.decision ?? "No decision recorded"}</div>
                  {debate.judge?.disagreement && <div><b>Disagreement</b> · {debate.judge.disagreement}</div>}
                  {debate.reasons.length > 0 && <div><b>Reasons</b> · {debate.reasons.join(" · ")}</div>}
                  {Object.entries(debate.analysts).map(([role, analyst]) => (
                    <div key={role} className="text-mute"><span className="capitalize">{role}</span> · {analyst.status ?? "Status unavailable"}{analyst.reason && ` · ${analyst.reason}`}</div>
                  ))}
                </Details>
              </div>
            )) : <Empty title="No debates recorded yet">{data.errors.some((error) => error.source === "Debates") ? "See the integration errors log for archive read errors." : "No debate records were found in the local archive."}</Empty>}
          </Panel>

          <Panel title="Qlib preregistered study verdict"><QlibResult study={data.qlib} /></Panel>

          <Panel title="Integration errors log" bodyClass="max-h-[300px] overflow-auto">
            {data.errors.length ? (
              <table className="tbl">
                <thead><tr><th>Time</th><th>Source</th><th>Detail</th></tr></thead>
                <tbody>
                  {data.errors.map((error, index) => (
                    <tr key={`${error.source}/${index}`}>
                      <td className="num whitespace-nowrap text-mute" title={error.timestamp ?? undefined}>{error.timestamp ? ago(error.timestamp) : "Unrecorded"}</td>
                      <td className="whitespace-nowrap">{error.source}</td>
                      <td className="break-words">{[error.decision, error.reason].filter(Boolean).join(" · ")}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : <Empty title="No integration errors recorded">No OpenBB refresh failures or rejected intel records were found.</Empty>}
          </Panel>

          <Panel title="Research skills" bodyClass="p-3">
            {data.skills.length ? (
              <ul className="flex flex-col gap-2">
                {data.skills.map((skill) => <li key={skill.name}><div className="num">{skill.name}</div><p className="text-mute">{skill.description}</p></li>)}
              </ul>
            ) : <Empty title="No research skills available">{data.errors.some((error) => error.source === "Research skills") ? "See the integration errors log for skill read errors." : "No local skill manifests were found."}</Empty>}
          </Panel>
        </div>
      )}
    </section>
  );
}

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
      <IntegrationsSection />
    </div>
  );
}
