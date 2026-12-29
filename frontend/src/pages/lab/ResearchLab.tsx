/* eslint-disable @typescript-eslint/no-explicit-any */
import { useEffect, useMemo, useState } from "react";
import { useFetch } from "../../components/ui";
import "./lab.css";
import { Facts, RUN, STATUS, int, num, strategyOf, titled } from "./parts";
import OrderFlow from "./flow";
import * as T from "./tabs";

const TABS: [string, string, (c: any) => any][] = [
  ["datos", "Datos", T.Data], ["estrategias", "Estrategias", T.Strategies], ["parametros", "Parámetros", T.Parameters], ["optimizador", "Optimizador", T.Optimizer],
  ["backtest", "Backtest", T.Backtest], ["pruebas", "Pruebas estadísticas", T.Stats], ["walk", "Walk-forward", T.WalkForward], ["montecarlo", "Monte Carlo", T.MonteCarlo],
  ["robustez", "Robustez", T.Robustness], ["regimenes", "Tipos de mercado", T.Regimes], ["ranking", "Ranking", T.Rankings], ["cuentas", "Cuentas simuladas", T.Accounts],
  ["ficticio", "Dinero ficticio", T.Paper], ["historial", "Historial", T.History],
];

export default function ResearchLab() {
  const [tab, setTab] = useState(() => sessionStorage.getItem("lab-tab") ?? "ranking");
  const [chosen, setId] = useState<string | null>(null);
  const [config, setConfig] = useState<number | null>(null);
  const [part, setPart] = useState(() => sessionStorage.getItem("lab-part") ?? "lab");
  const [busy, setBusy] = useState(false);
  const loaded = useFetch<any>("/api/lab/overview", busy ? 3000 : 20000);
  const o = useMemo(() => ({ ...loaded, data: loaded.data && { ...loaded.data, experiments: loaded.data.experiments.map(titled), presets: Object.fromEntries(Object.entries<string>(loaded.data.presets).map(([k, title]) => [k, titled({ id: k, title }).title])) } }), [loaded]);
  const id = chosen ?? o.data?.experiments[0]?.id ?? null;
  const e = useFetch<any>(id ? `/api/lab/experiments/${id}` : null, busy ? 3000 : 20000);
  useEffect(() => setBusy(!!o.data?.running), [o.data?.running]);
  useEffect(() => setConfig(null), [id]);
  useEffect(() => sessionStorage.setItem("lab-tab", tab), [tab]);
  useEffect(() => sessionStorage.setItem("lab-part", part), [part]);
  const exp = e.data?.id === id ? titled(e.data) : null;
  const single = exp?.dataset?.endsWith("1min") ? "ORB" : exp?.family === "subasta" ? "SUBASTA" : exp?.dataset?.endsWith("24h") ? "IFVG" : null;
  const params = o.data ? (single ? o.data.spaces[single].parameters : dailyParams(o.data.spaces, exp?.only)) : {};
  const [, title, View] = TABS.find(([k]) => k === tab) ?? TABS[10];
  return (
    <div className="lab">
      <div className="lab-body">
        <div className="row" style={{ justifyContent: "space-between" }}>
          <div className="row">
            <h1>Strategy Lab</h1>
            <div className="switch" role="group" aria-label="Parte del laboratorio">{[["lab", "Experimentos"], ["flow", "Order flow"]].map(([k, l]) => <button key={k} aria-pressed={part === k} onClick={() => setPart(k)}>{l}</button>)}</div>
          </div>
          {part === "lab" && !!o.data?.experiments.length && <label>Experimento
            <select value={id ?? ""} onChange={(x) => setId(x.target.value)} style={{ maxWidth: 520 }}>{o.data.experiments.map((x: any) => <option key={x.id} value={x.id}>{x.title} · {x.id.slice(-6)}</option>)}</select></label>}
        </div>
        {part === "flow" ? <OrderFlow /> : <>
        {strategyOf(id) && <p className="soft"><b>{strategyOf(id)[0]}.</b> {strategyOf(id)[1]}</p>}
        <nav className="lab-tabs" role="tablist" aria-label="Secciones de Strategy Lab">
          {TABS.map(([k, l]) => <button key={k} role="tab" aria-selected={k === tab} onClick={() => setTab(k)}>{l}</button>)}
        </nav>
        {exp && <Facts items={[["Estado", STATUS[exp.status] ?? exp.status], ["Motor", RUN[exp.run_state] ?? exp.run_state], ["Datos", exp.dataset], ["Probadas", `${int(exp.completed)} de ${int(exp.possible)}`], ["Robustez", exp.score == null ? "sin nota" : `${num(exp.score, 1)} de 100`]]} />}
        <div role="tabpanel" aria-label={title} style={{ display: "grid", gap: 18, gridTemplateColumns: "minmax(0, 1fr)" }}>
          {o.data ? <View o={o.data} id={id} exp={exp} params={params} setId={setId} reload={() => { o.reload(); e.reload(); }} config={config} setConfig={setConfig} />
            : <section className="card"><p className="empty">{o.error ? "El laboratorio no responde. Reinicia el dashboard para cargarlo." : "Cargando"}</p></section>}
        </div>
        </>}
      </div>
    </div>
  );
}

function dailyParams(spaces: any, only?: string[] | null) {
  const out: Record<string, Set<any>> = { family: new Set() };
  for (const [name, s] of Object.entries<any>(spaces)) {
    if (["ORB", "IFVG", "SUBASTA"].includes(name) || (only && !only.includes(name))) continue;
    out.family.add(name);
    for (const [k, v] of Object.entries<any[]>(s.parameters)) v.forEach((x) => (out[k] ??= new Set()).add(x));
  }
  return Object.fromEntries(Object.entries(out).map(([k, v]) => [k, [...v]]));
}
