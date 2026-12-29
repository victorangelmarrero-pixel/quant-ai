"""Read-only access to research outputs, logs, the acquisition manifest and snapshots.

Nothing here writes to data/, opens quant.duckdb, or takes a lock on an active writer.
"""

from __future__ import annotations

import json
import os
import subprocess
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path

import pandas as pd

REPO = Path(__file__).resolve().parents[3]


def data_dir() -> Path:
    return Path(os.getenv("QUANT_AI_DATA_DIR", REPO / "data"))


def load_json(path: Path) -> dict | None:
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return None


@lru_cache(maxsize=256)
def _summary(path: str, changed: int, size: int) -> dict:
    """The few fields listings need. Files reach 800 MB, so an unchanged file is parsed once per process."""
    data = load_json(Path(path))
    if data is None:
        return {"status": "unreadable"}
    kind = "account" if "profiles" in data else "evaluation" if "strategies" in data else "unknown"
    return {"status": "complete", "quick": bool(data.get("quick")), "claim": data.get("claim"), "kind": kind}


def list_runs(root: Path | None = None) -> list[dict]:
    """Completed (results.json) and in-flight (report.md only) research runs, newest first."""
    base = (root or data_dir()) / "reports"
    runs = []
    if not base.is_dir():
        return runs
    for d in sorted(p for p in base.iterdir() if p.is_dir()):
        res, rep = d / "results.json", d / "report.md"
        info = {"name": d.name, "path": str(d), "kind": "unknown", "status": "empty", "mtime": 0.0}
        if res.is_file():
            stat = res.stat()
            info["mtime"] = stat.st_mtime
            info |= _summary(str(res), stat.st_mtime_ns, stat.st_size)
        elif rep.is_file():
            info["status"], info["mtime"] = "running or incomplete", rep.stat().st_mtime
            info["kind"] = "account" if "account" in d.name else "evaluation"
        runs.append(info)
    return sorted(runs, key=lambda r: r["mtime"], reverse=True)


def latest_run(kind: str, *, include_quick: bool = False, runs: list[dict] | None = None) -> dict | None:
    for r in runs if runs is not None else list_runs():
        if r["kind"] == kind and r["status"] == "complete" and (include_quick or not r.get("quick")):
            return r
    return None


def load_run(run: dict) -> dict | None:
    return load_json(Path(run["path"]) / "results.json")


def read_manifest(root: Path | None = None) -> dict | None:
    return load_json((root or data_dir()) / "manifest.json")


def acquisition_progress(manifest: dict | None) -> pd.DataFrame:
    if not manifest:
        return pd.DataFrame(columns=["provider", "timeframe", "complete", "pending", "error", "requests"])
    rows: dict[tuple[str, str], dict] = {}
    for key, v in manifest.get("series", {}).items():
        parts = key.split("|")
        if len(parts) < 3:
            continue
        r = rows.setdefault(
            (parts[0], parts[-1]),
            {
                "provider": parts[0],
                "timeframe": parts[-1],
                "complete": 0,
                "pending": 0,
                "error": 0,
                "requests": 0,
            },
        )
        status = v.get("status", "pending")
        r[status if status in ("complete", "pending", "error") else "pending"] += 1
        r["requests"] += int(v.get("request_count", 0) or 0)
    return pd.DataFrame(sorted(rows.values(), key=lambda r: (r["provider"], r["timeframe"])))


def dir_size_bytes(path: Path) -> int:
    total = 0
    for p, _, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(p, f))
            except OSError:
                pass
    return total


def tail(path: Path, lines: int = 12) -> list[str]:
    try:
        return Path(path).read_text(errors="replace").splitlines()[-lines:]
    except OSError:
        return []


PROCESS_PATTERNS = {
    "Coinbase acquisition": "quant_ai.data acquire",
    "Yahoo evaluation": "research evaluate",
    "$100 account study": "research account",
    "Dashboard": "streamlit",
}


def processes() -> list[dict]:
    try:
        out = subprocess.run(
            ["ps", "-axo", "pid=,etime=,command="], capture_output=True, text=True, timeout=5, check=False
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    found = []
    for line in out.splitlines():
        parts = line.strip().split(None, 2)
        if len(parts) < 3:
            continue
        pid, etime, cmd = parts
        for label, pat in PROCESS_PATTERNS.items():
            if pat in cmd and "ps -axo" not in cmd and "grep" not in cmd:
                found.append({"name": label, "pid": int(pid), "elapsed": etime})
    return found


def snapshots(root: Path | None = None) -> list[Path]:
    base = (root or data_dir()) / "snapshots"
    return (
        sorted((p for p in base.iterdir() if (p / "snapshot_manifest.json").is_file()), reverse=True)
        if base.is_dir()
        else []
    )


def load_bars(snapshot: Path, symbol: str, timeframe: str, venue: str = "yahoo", limit: int | None = None):
    """Read bars from a snapshot via the existing read-only store (never the live catalog)."""
    from quant_ai.data.models import Timeframe
    from quant_ai.data.store import MarketStore

    store = MarketStore(snapshot, read_only=True, initialize_catalog=False)
    return store.read(venue, symbol, Timeframe(timeframe), relabel=False, limit=limit)


def risk_decisions(limit: int = 200, root: Path | None = None) -> pd.DataFrame:
    """Recorded risk-engine decisions (read-only). Empty frame if unavailable or locked."""
    import duckdb

    path = (root or data_dir()) / "risk.duckdb"
    if not path.is_file():
        return pd.DataFrame()
    try:
        con = duckdb.connect(str(path), read_only=True)
        try:
            df = con.execute(
                "SELECT evaluated_at, accepted, decision FROM risk_decisions ORDER BY evaluated_at DESC LIMIT ?",
                [limit],
            ).df()
        finally:
            con.close()
    except Exception:
        return pd.DataFrame()
    rows = []
    for _, r in df.iterrows():
        try:
            d = json.loads(r["decision"]) if isinstance(r["decision"], str) else dict(r["decision"])
        except (TypeError, ValueError):
            d = {}
        proposal = d.get("proposal", d)
        rows.append(
            {
                "time": r["evaluated_at"],
                "symbol": proposal.get("symbol"),
                "side": proposal.get("side"),
                "status": d.get("status"),
                "collateral_usd": d.get("collateral_usd"),
                "leverage": d.get("leverage"),
                "reasons": ", ".join(d.get("reasons", []) or []),
                "label": d.get("label"),
                "raw": d,
            }
        )
    return pd.DataFrame(rows)


def kill_switch_status(root: Path | None = None) -> dict:
    import duckdb

    path = (root or data_dir()) / "risk.duckdb"
    if not path.is_file():
        return {"state": "unavailable", "detail": "no risk journal yet"}
    try:
        con = duckdb.connect(str(path), read_only=True)
        try:
            row = con.execute(
                "SELECT engaged, reason FROM risk_switch_events ORDER BY seq DESC LIMIT 1"
            ).fetchall()
        finally:
            con.close()
    except Exception as exc:
        return {"state": "unavailable", "detail": f"journal not readable ({type(exc).__name__})"}
    if not row:
        return {"state": "clear", "detail": "no switch events recorded"}
    engaged, reason = row[0]
    return {"state": "ENGAGED" if engaged else "clear", "detail": reason}


def now_utc() -> datetime:
    return datetime.now(UTC)
