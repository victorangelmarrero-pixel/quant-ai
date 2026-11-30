// Thin wrappers over the local FastAPI interface. Responses are loosely typed (`any`) because the
// research outputs evolve; every consumer treats missing fields as "unavailable", never as zero.
/* eslint-disable @typescript-eslint/no-explicit-any */
export type Mode = "Backtest" | "Paper" | "Live";

export async function get<T = any>(path: string): Promise<T> {
  const r = await fetch(path, { headers: { Accept: "application/json" } });
  if (!r.ok) throw new Error(`${path}: ${r.status}`);
  return r.json();
}

export async function post<T = any>(path: string, body: unknown): Promise<{ ok: boolean; status: number; data: T }> {
  const r = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Quant-Local": "1" },
    body: JSON.stringify(body),
  });
  let data: any = null;
  try {
    data = await r.json();
  } catch {
    /* empty body */
  }
  return { ok: r.ok, status: r.status, data };
}
