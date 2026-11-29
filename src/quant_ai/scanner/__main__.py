"""CLI: python -m quant_ai.scanner scan [--timeframes 5m,1h,1d] [--symbol S] [--top N] [--all]
[--refresh] [--force] [--dry-run] [--json]

Reads cached data only unless --refresh (then the data layer fetches, honouring refresh
intervals and rate limits). Zero AI calls. No background process is started.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from quant_ai.config import load_settings
from quant_ai.data.models import Timeframe, load_watchlist
from quant_ai.data.store import MarketStore
from quant_ai.scanner.config import load_scanner_config
from quant_ai.scanner.scan import ScanResult, run_scan

BIAS = {1: "long?", -1: "short?*", 0: "watch"}
ABBR = {"trend_following": "T", "mean_reversion": "MR", "momentum": "M"}
CLS = {
    "LONG CANDIDATE": "LONG",
    "SHORT CANDIDATE": "SHORT*",
    "WAIT": "wait",
    "AVOID": "avoid",
    "INSUFFICIENT DATA": "n/a",
}


def render(res: ScanResult, top: int, show_all: bool) -> str:
    out = [
        f"QUANT AI scan  asof {res.asof:%Y-%m-%d %H:%M} UTC | series: {len(res.series)} "
        f"({res.computed} computed, {res.cached} cached) | zero AI calls",
        "HEURISTIC research ranking. Scores are NOT probabilities or expected returns; "
        "unvalidated until Phase 4. *short = research-only.",
        "",
    ]
    opps = res.opportunities[:top]
    if opps:
        out.append(
            f"{'#':>2} {'symbol':<13}{'tf':<4}{'driver':<24}{'bias':<8}{'score':>5} {'age':>5} "
            f"{'status':<8} evidence"
        )
        for n, o in enumerate(opps, 1):
            ev = o.evidence[0] if o.evidence else ""
            out.append(
                f"{n:>2} {o.symbol:<13}{o.timeframe.value:<4}{o.driver:<24}{BIAS[o.bias]:<8}"
                f"{o.score:>5.0f} {o.age_bars:>4.1f}b {o.status:<8} {ev[:90]}"
            )
            if show_all:
                out += [f"      comps: {o.components}"] + [f"      + {e}" for e in o.evidence[1:]]
                out += [f"      ! {c}" for c in o.conflicts] + [f"      ~ {c}" for c in o.caveats]
            elif o.conflicts:
                out.append(f"      ! {len(o.conflicts)} conflict(s): {o.conflicts[0][:100]}")
    else:
        out.append("No active ranked candidates (no-trade is a valid outcome).")
    if res.rejected:
        out.append("")
        out.append(f"Rejected ({len(res.rejected)}): evidence insufficient/contradictory")
        for o in res.rejected[: (len(res.rejected) if show_all else 5)]:
            out.append(f"  - {o.symbol} {o.timeframe.value} {o.driver}: {'; '.join(o.reject_reasons)}")
    out += ["", f"Filtered: {res.suppressed} duplicate(s) in cooldown, {res.expired} expired."]
    out += ["", "Strategy signals on completed bars (T=trend MR=mean-rev M=momentum):"]
    rows = sorted(res.series, key=lambda r: (r.symbol, r.timeframe.seconds))
    for r in rows:
        cells = "  ".join(
            f"{ABBR.get(s.strategy, s.strategy)}:{CLS[s.classification.value]}" for s in r.signals
        )
        note = "" if r.gate.ok else f"  [excluded: {', '.join(r.gate.reasons)}]"
        out.append(f"  {r.symbol:<9}{r.timeframe.value:<4} {r.rows:>5} bars  {cells}{note}")
    if res.missing:
        out += ["", "No cached data: " + "; ".join(res.missing)]
    out += ["", "Detectors NOT available (required data not collected yet):"]
    out += [f"  - {n}: needs {', '.join(m)}" for n, m, _ in res.unavailable]
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="quant_ai.scanner")
    ap.add_argument("command", choices=["scan"])
    ap.add_argument("--watchlist", default="config/watchlist.toml")
    ap.add_argument("--config", default="config/scanner.toml")
    ap.add_argument("--timeframes")
    ap.add_argument("--symbol", action="append")
    ap.add_argument("--top", type=int, default=10)
    ap.add_argument("--all", action="store_true", help="show component scores and all evidence")
    ap.add_argument("--refresh", action="store_true", help="update cached data first (network)")
    ap.add_argument("--force", action="store_true", help="ignore the per-series result cache")
    ap.add_argument("--dry-run", action="store_true", help="replay without reading or writing scanner state")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    if a.dry_run and a.refresh:
        ap.error("--refresh writes cached data and cannot be combined with --dry-run")
    settings = load_settings()
    store = MarketStore(Path(settings.data_dir), read_only=a.dry_run)
    cfg = load_scanner_config(a.config)
    wl = load_watchlist(a.watchlist)
    tfs = [Timeframe(t) for t in a.timeframes.split(",")] if a.timeframes else None
    if a.refresh:
        from quant_ai.data.__main__ import main as data_main

        data_main(["update", "--watchlist", a.watchlist])
    res = run_scan(
        store,
        wl,
        cfg,
        timeframes=tfs,
        symbols=set(a.symbol) if a.symbol else None,
        write_state=not a.dry_run,
        force=a.force,
    )
    if a.json:
        import json

        print(json.dumps([o.model_dump(mode="json") for o in res.opportunities], indent=1))
    else:
        print(render(res, a.top, a.all))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
