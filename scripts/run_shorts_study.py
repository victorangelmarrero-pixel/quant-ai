"""Run the preregistered shorts study as a guest: one background process that yields to everything else.

The worker has no network and can write only to its own report folder. This guard signals only that worker,
and pauses it around each hour change until the live paper tests have saved.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data/reports/shorts-study"
LIVE = [ROOT / f"data/paper/{name}/health.json" for name in ("phase7-multi", "phase7-1500")]
COST_STUDY = ROOT / "data/reports/bot-costs-study/meta.json"  # Written last by that study.
CODE = ("backtest", "risk", "strategies", "phase7", "data", "anomaly")
PROFILE = f"""(version 1)(allow default)(deny network*)(deny file-write*)
(allow file-write* (subpath "{OUT}") (literal "/dev/null"))"""


def measure():
    """Read-only system figures."""
    def text(*command):
        return subprocess.run(command, capture_output=True, text=True, check=True, timeout=30).stdout

    swap = float(re.search(r"used = ([\d.]+)M", text("/usr/sbin/sysctl", "vm.swapusage"))[1]) / 1024
    free = int(re.search(r"(\d+)%", text("/usr/bin/memory_pressure", "-Q").splitlines()[-1])[1])
    idle = float(re.findall(r"([\d.]+)% idle", text("/usr/bin/top", "-l", "2", "-n", "0", "-s", "2"))[-1])
    return {"swap_gb": round(swap, 2), "memory_free_pct": free, "cpu_idle_pct": idle,
            "disk_free_gb": round(shutil.disk_usage(ROOT).free / 1e9, 1),
            "on_power": "AC Power" in text("/usr/bin/pmset", "-g", "batt")}


def hour_blocks(now, health):
    """Reasons to stay paused around the hour change."""
    if now.minute >= 55:
        return ["hour_change"]
    due = now.replace(minute=0, second=0, microsecond=0)
    late = [name for name, row in health.items()
            if row.get("status") not in ("healthy", "complete")
            or (row["status"] == "healthy" and datetime.fromisoformat(row["as_of"]) < due)]
    return [f"live_test_not_saved:{name}" for name in late]


def resource_blocks(use, running):
    """Stricter limits to start than to continue, so it does not flap."""
    limits = {
        "swap": use["swap_gb"] > (6.6 if running else 6.0),
        "memory": use["memory_free_pct"] < (25 if running else 35),
        "cpu": use["cpu_idle_pct"] < (8 if running else 20),
        "disk": use["disk_free_gb"] < 3,
        "battery": not use["on_power"],
    }
    return [name for name, blocked in limits.items() if blocked]


def blocks(running):
    now = datetime.now(UTC)
    try:
        health = {path.parent.name: json.loads(path.read_text()) for path in LIVE}
        reasons = hour_blocks(now, health)
        use = measure()
    except Exception as error:  # Anything unreadable means yield.
        return [f"unreadable:{type(error).__name__}"], {}
    if not COST_STUDY.exists():
        reasons.append("cost_study_running")
    return reasons + resource_blocks(use, running), use


def code_id():
    digest = hashlib.sha256()
    files = [p for folder in CODE for p in sorted((ROOT / "src/quant_ai" / folder).rglob("*.py"))]
    for path in [*files, ROOT / "src/quant_ai/config.py", ROOT / "src/quant_ai/indicators.py",
                 ROOT / "src/quant_ai/modes.py", ROOT / "scripts/research_shorts.py"]:
        digest.update(path.relative_to(ROOT).as_posix().encode() + path.read_bytes())
    return digest.hexdigest()


def report(state, reasons=(), use=None):
    done = len(list((OUT / "design").glob("B*-*-*.json")))
    row = {"state": state, "reasons": list(reasons), "pieces_done": done, "pieces_total": 200,
           "checked_at": datetime.now(UTC).isoformat(), "machine": use or {}}
    temporary = OUT / "status.tmp"
    temporary.write_text(json.dumps(row, indent=2) + "\n")
    temporary.replace(OUT / "status.json")


def worker(arguments):
    command = ["/usr/sbin/taskpolicy", "-b", "/usr/bin/sandbox-exec", "-p", PROFILE, sys.executable, "-B",
               *arguments]
    # One thread for every numeric library; no credentials in the environment.
    environment = {"PATH": "/usr/bin:/bin", "HOME": str(OUT), "TMPDIR": str(OUT), "PYTHONUNBUFFERED": "1"}
    environment |= dict.fromkeys(("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "VECLIB_MAXIMUM_THREADS",
                                  "POLARS_MAX_THREADS", "NUMEXPR_NUM_THREADS"), "1")
    with (OUT / "run.log").open("a") as log:
        return subprocess.Popen(command, cwd=ROOT, env=environment, stdout=log, stderr=log,
                                stdin=subprocess.DEVNULL, start_new_session=True)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    lock = (OUT / "guard.lock").open("w")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    # Kept outside the sealed pieces: other threads edit the shared code, and one study must use one version.
    fingerprint = OUT / "code_sha256"
    os.nice(19)
    while (found := blocks(False))[0]:
        report("waiting", *found)
        time.sleep(60)
    if not fingerprint.exists():
        fingerprint.write_text(code_id())
    if fingerprint.read_text() != code_id():
        report("blocked", ["shared_code_changed"])
        raise SystemExit("shared code changed since the study began")
    process, running = worker(["scripts/research_shorts.py", "design"]), True
    try:
        while process.poll() is None:
            reasons, use = blocks(running)
            if running and reasons:
                os.killpg(process.pid, signal.SIGSTOP)
                running = False
            elif not running and not reasons:
                os.killpg(process.pid, signal.SIGCONT)
                running = True
            report("running" if running else "paused", reasons, use)
            time.sleep(20)
    finally:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGCONT)
            process.terminate()
    report("finished" if process.returncode == 0 else f"failed:{process.returncode}")
    raise SystemExit(process.returncode)


if __name__ == "__main__":
    main()
