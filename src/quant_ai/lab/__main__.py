"""python -m quant_ai.lab: import prices, queue, run, pause, resume, cancel, export and report. Research only."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from quant_ai.lab.data import build_sessions, lab_root, list_datasets, read_bars, save_dataset


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="quant_ai.lab", description=__doc__)
    p.add_argument("--root", type=Path, default=None, help="carpeta de datos del laboratorio")
    sub = p.add_subparsers(dest="command", required=True)
    a = sub.add_parser("import", help="importar velas de un minuto (CSV, .zst, .gz o Parquet)")
    a.add_argument("name")
    a.add_argument("files", nargs="+", type=Path)
    a.add_argument("--tick", type=float, required=True)
    a.add_argument("--symbol", required=True)
    a.add_argument("--source", required=True)
    a.add_argument("--tz", help="zona horaria si las fechas no la dicen")
    a = sub.add_parser(
        "import-24h", help="días completos de un futuro, con los mismos días de un conjunto ya importado"
    )
    a.add_argument("name")
    a.add_argument("files", nargs="+", type=Path)
    a.add_argument("--regular", required=True, help="conjunto de sesión regular del mismo instrumento")
    a = sub.add_parser("import-mbo", help="una sesión del libro de órdenes completo (Databento MBO, .dbn.zst)")
    a.add_argument("file", type=Path)
    a.add_argument("--day", required=True, help="AAAA-MM-DD, hora de Nueva York")
    a.add_argument("--symbol", default="NQ")
    a.add_argument("--tick", type=float, default=0.25)
    a = sub.add_parser("import-daily", help="fondos diarios desde una instantánea de Yahoo ya guardada")
    a.add_argument("snapshot", type=Path)
    a.add_argument("--name", default="ETF-1d")
    a.add_argument("--start", default="2005-01-03")
    sub.add_parser("datasets")
    a = sub.add_parser("queue", help="poner en cola un experimento registrado o un archivo JSON")
    a.add_argument("spec")
    a.add_argument("--parent")
    a = sub.add_parser("run", help="trabajar la cola")
    a.add_argument("--ignore-hours", action="store_true")
    a.add_argument("--limit", type=int)
    a = sub.add_parser("auto", help="ciclo autónomo con presupuesto")
    a.add_argument("--max-experiments", type=int, default=5)
    a.add_argument("--max-hours", type=float, default=2)
    for name in ("pause", "resume", "cancel", "rerun", "archive"):
        sub.add_parser(name).add_argument("id")
    a = sub.add_parser("list")
    a.add_argument("--status")
    a.add_argument("--text")
    a = sub.add_parser("export")
    a.add_argument("id")
    a.add_argument("format", choices=("csv", "json", "parquet"))
    a.add_argument("output", type=Path)
    a = sub.add_parser("report")
    a.add_argument("ids", nargs="*")
    a.add_argument("--output", type=Path)
    q = p.parse_args(argv)
    root = q.root or lab_root()

    if q.command == "import":
        sessions, report = build_sessions(read_bars(q.files, tz=q.tz), q.tick)
        print(
            json.dumps(
                save_dataset(root, q.name, sessions, report, q.source, q.symbol), ensure_ascii=False, indent=1
            )
        )
        return 0
    if q.command == "import-24h":
        from quant_ai.lab.data import dataset_meta, load_dataset
        from quant_ai.lab.ifvg import build_days, save_days

        meta = dataset_meta(root, q.regular)
        days, report = build_days(read_bars(q.files), load_dataset(root, q.regular))
        print(json.dumps(save_days(root, q.name, days, report, meta["source"] + ", día completo 18:00-17:00", meta["symbol"]),
                         ensure_ascii=False, indent=1)[:3000])  # fmt: skip
        return 0
    if q.command == "import-mbo":
        from quant_ai.lab.flow.mbo import process_day, save_day

        got = process_day(q.file, q.day, q.tick)
        save_day(root, f"{q.symbol}-{q.day}", got)
        print(json.dumps(got["report"], ensure_ascii=False, indent=1, default=str)[:3000])
        return 0
    if q.command == "import-daily":
        from quant_ai.data.models import Timeframe
        from quant_ai.data.store import MarketStore
        from quant_ai.lab.daily import SYMBOLS, panel_from_frames, save_panel

        store = MarketStore(q.snapshot, read_only=True, initialize_catalog=False)
        frames = {s: store.read("yahoo", s, Timeframe("1d"), relabel=False) for s in SYMBOLS}
        panel = panel_from_frames(frames, q.start)
        print(
            json.dumps(
                save_panel(root, q.name, panel, f"Yahoo, {q.snapshot.name}"), ensure_ascii=False, indent=1
            )
        )
        return 0
    if q.command == "datasets":
        for d in list_datasets(root):
            print(d["name"], d["symbol"], d["sessions"], d["start"], d["end"], d["fingerprint"])
        return 0

    from quant_ai.lab import service

    if q.command == "queue":
        from quant_ai.lab.presets import PRESETS

        spec = PRESETS.get(q.spec) or json.loads(Path(q.spec).read_text())
        print(service.queue(root, spec, q.parent))
    elif q.command == "run":
        from quant_ai.lab.runner import run_queue

        for eid, status in run_queue(root, respect_hours=not q.ignore_hours, limit=q.limit):
            print(eid, status)
    elif q.command == "auto":
        from quant_ai.lab.runner import research_cycle

        print(
            "\n".join(research_cycle(root, max_experiments=q.max_experiments, max_hours=q.max_hours))
            or "nada nuevo que probar"
        )
    elif q.command == "list":
        for r in service.Store(root).list(status=q.status, text=q.text):
            print(
                r["id"],
                r["status"],
                r["run_state"],
                f"{r['progress']:.0%}",
                r["score"],
                "; ".join(r["reasons"]),
            )
    elif q.command == "export":
        print(service.export(root, q.id, q.format, q.output))
    elif q.command == "report":
        text = service.report(root, q.ids or None)
        q.output.write_text(text) if q.output else print(text)
    else:
        print(service.act(root, q.id, q.command))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
