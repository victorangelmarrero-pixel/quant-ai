"""Leaves the finished study in the lab's own registry, so the 2,880 versions count there and can be ranked and filtered.

    python -m quant_ai.hyper.register
It writes one finished row and its files, never a queued one: the lab's runner has nothing to pick up.
"""

from __future__ import annotations

import hashlib
import json

import numpy as np
import pandas as pd

from quant_ai.hyper import study
from quant_ai.lab.data import lab_root
from quant_ai.lab.store import Store, now

NAME = "RUPTURAS-4H"


def register(root=None) -> str:
    store = Store(root or lab_root())
    p, v = study.load("pick"), study.load("validation")
    g = np.load(study.OUT / "grid.npz")
    net, rows = g["net"].astype(float), g["rows"]
    spec = {"name": NAME, "kind": "hyper", "dataset": "hyper-4h", "seed": 0, "title": "Rupturas de 4 horas en 8 monedas (Hyperliquid)",
            "period": list(study.DEV), "rules": "docs/hyper_breakout_preregistration.md"}  # fmt: skip
    text = json.dumps(spec, sort_keys=True, ensure_ascii=False)
    digest = hashlib.sha256(text.encode()).hexdigest()[:16]
    eid = f"{NAME}-{digest[:6]}"
    checks = verdict(p, v)["chosen"]
    curve = np.cumprod(1 + net, 1)
    sd = net.std(1, ddof=1)
    table = pd.DataFrame([{"config": i, **study.SPACE.config(i)} for i in range(study.SPACE.size)])
    table["net"], table["trades"] = rows[:, 1], rows[:, 0]
    table["profit_factor"], table["cost_to_gross"] = rows[:, 2], rows[:, 3]
    table["sharpe"] = np.where(sd > 1e-12, net.mean(1) / np.where(sd > 0, sd, 1) * np.sqrt(365), 0)
    peak = np.maximum(np.maximum.accumulate(curve, 1), 1)
    table["max_drawdown"] = ((peak - curve).max(1)) * 10_000
    table["expectancy"] = table["net"] / table["trades"].clip(lower=1)
    table["later_net"] = np.nan  # only the chosen one was ever measured on the later years
    table.loc[p["chosen"], "later_net"] = v["chosen"]["summary"]["net"]
    folder = store.folder(eid)
    table.to_parquet(folder / "configs.parquet", index=False)
    store.save(eid, "estadística", {k: p[k] for k in ("pbo", "reality_check", "deflated_sharpe")})
    store.save(eid, "walk_forward", p["walk_forward"])
    store.save(eid, "optimizadores", p["searches"])
    reasons = [c["name"] for c in checks if not c["ok"]]
    with store.db() as db:
        if db.execute("SELECT 1 FROM experiments WHERE id=?", (eid,)).fetchone():
            return eid
        at = now()
        db.execute("INSERT INTO experiments (id,name,kind,version,spec,spec_hash,dataset,fingerprint,code_version,seed,status,run_state,progress,"
                   "reasons,possible,attempted,completed,candidate,created,started,finished) VALUES (?,?,?,1,?,?,?,?,?,0,'REJECTED','done',1,?,?,?,?,?,?,?,?)",
                   (eid, NAME, "hyper", text, digest, "hyper-4h", "binance+hyperliquid", "quant_ai.hyper", json.dumps(reasons, ensure_ascii=False),
                    study.SPACE.size, study.SPACE.size, study.SPACE.size, p["chosen"], at, at, at))  # fmt: skip
    return eid


def verdict(p: dict, v: dict) -> dict:
    """The written criteria, one by one. Nothing here can be tuned: the limits are the ones of the preregistration."""
    def basics(d, where):
        s = d["summary"]
        cost = s["cost_to_gross"]
        return [{"name": f"Gana después de costos ({where})", "ok": s["net"] > 0, "value": s["net"]},
                {"name": f"Gana más de 1.10 por cada dólar perdido ({where})", "ok": (s["profit_factor"] or 0) > 1.10, "value": s["profit_factor"]},
                {"name": f"Los costos se llevan menos de la mitad ({where})", "ok": cost is not None and 0 <= cost <= 0.5, "value": cost}]  # fmt: skip

    b = study.load("base-development")
    years = b["summary"]["positive_years"] / b["summary"]["years"]
    base = [*basics(b, "2020 a 2024"), {"name": "Gana en la mayoría de los años", "ok": years > 0.5, "value": years}, *basics(v["base"], "2024 a 2025")]
    later = sum(v["chosen"]["big_winners"].values())
    early = list(study.load("extras")["chosen_big_winners_development"].values())
    big = sum(n > 0 for n in early) / len(early)
    chosen = [*basics(v["chosen"], "2024 a 2025"),
              {"name": "Escogerla no fue suerte (PBO, máximo 0.20)", "ok": p["pbo"]["pbo"] <= 0.20, "value": p["pbo"]["pbo"]},
              {"name": "Supera al azar entre todas (Reality Check, menos de 0.05)", "ok": p["reality_check"]["p_value"] < 0.05, "value": p["reality_check"]["p_value"]},
              {"name": "Sharpe corregido por tantos intentos (0.95 o más)", "ok": p["deflated_sharpe"]["dsr"] >= 0.95, "value": p["deflated_sharpe"]["dsr"]},
              {"name": "Escogiendo de nuevo cada 3 meses también gana", "ok": p["walk_forward"]["net"] > 0, "value": p["walk_forward"]["net"]},
              {"name": "Las versiones parecidas también ganan (70% o más)", "ok": p["neighbours_positive"] >= 0.70, "value": p["neighbours_positive"]},
              {"name": "Las ganadoras grandes se repiten", "ok": big > 0.5 and later > 0, "value": big}]  # fmt: skip
    return {"base": base, "chosen": chosen, "base_passed": all(c["ok"] for c in base), "chosen_passed": all(c["ok"] for c in chosen)}


if __name__ == "__main__":
    print(register())
