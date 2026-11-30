"""Build a throw-away demo workspace for screenshots/demos. Never touches the real data directory.

Creates <out>/ with symlinks to the real research outputs (read-only use) and its OWN paper account that is
clearly labelled DEMONSTRATION DATA. Point the API at it with QUANT_AI_DATA_DIR=<out>.
"""

from __future__ import annotations

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from quant_ai.dashboard import paper, sources


def main(out: Path) -> None:
    real = sources.data_dir()
    out.mkdir(parents=True, exist_ok=True)
    for name in ("reports", "snapshots", "ohlcv", "manifest.json", "logs", "risk.duckdb"):
        link = out / name
        if not link.exists() and (real / name).exists():
            link.symlink_to(real / name)
    acct = paper.new_account(100.0, "paper-main")
    acct["label"] = "SIMULATED - DEMONSTRATION DATA (not a real account, not research results)"
    base = datetime.now(UTC) - timedelta(days=9)
    acct["created_at"] = base.isoformat()
    acct["equity_history"][0]["ts"] = base.isoformat()
    snap = sources.snapshots(real)[0]

    def px(sym: str, back: int) -> float:
        return float(sources.load_bars(snap, sym, "1d")["close"].iloc[-1 - back])

    paper.submit(
        acct,
        paper.Order(
            "SPY",
            "long",
            30,
            px("SPY", 6),
            "demo",
            stop=px("SPY", 6) * 0.97,
            target=px("SPY", 6) * 1.04,
            rationale="demo: manual entry",
        ),
        freshness="delayed",
        kill_switch="clear",
    )
    paper.close(acct, "SPY", px("SPY", 3), "manual_close")
    paper.submit(
        acct,
        paper.Order(
            "AAPL",
            "long",
            20,
            px("AAPL", 4),
            "demo",
            stop=px("AAPL", 4) * 0.96,
            rationale="demo: manual entry",
        ),
        freshness="delayed",
        kill_switch="clear",
    )
    paper.close(acct, "AAPL", px("AAPL", 2), "manual_close")
    paper.submit(
        acct,
        paper.Order(
            "NVDA",
            "long",
            25,
            px("NVDA", 1),
            "demo",
            stop=px("NVDA", 1) * 0.95,
            target=px("NVDA", 1) * 1.08,
            rationale="demo: manual entry",
        ),
        freshness="delayed",
        kill_switch="clear",
    )
    try:
        paper.submit(
            acct,
            paper.Order("TSLA", "short", 10, px("TSLA", 0), "demo"),
            freshness="delayed",
            kill_switch="clear",
        )
    except paper.PaperError:
        pass
    paper.deposit(acct, 100.0, "demo biweekly contribution")
    for i, eq in enumerate((100.0, 99.4, 100.6, 100.3, 101.2, 100.8, 201.9)):
        acct["equity_history"].append(
            {
                "ts": (base + timedelta(days=i + 1)).isoformat(),
                "equity": eq,
                "deposited": 100.0 if i < 6 else 200.0,
            }
        )
    paper.save(out, acct)
    print(f"demo workspace at {out}")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
