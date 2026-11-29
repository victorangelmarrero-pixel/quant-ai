# Reference material

## day-trader-skill (local clone at `references/day-trader-skill`, git-ignored)
- Source: https://github.com/jakeschincariol/day-trader-skill
- Commit: `3d0f4ef6986f4984b7c6bd46f7ff4f87744c3abd`; License: MIT, (c) 2026 Jake Schincariol.
  Any copied or adapted code must keep this notice and credit in the file header.

### Audit (static, nothing executed)
Stdlib-only Python; hosts contacted: Yahoo Finance, SEC EDGAR, House Clerk, Nasdaq Trader, NYSE, Stooq.
One `subprocess` call (`pdftotext` in pelosi). No eval/pickle/shell=True. Untrusted XML parsed with ElementTree (add defusing if reused).

| Component | Verdict | Notes |
|---|---|---|
| timemachine | Adapt (Phase 4) | Bootstrap of 5-min bars by time-of-day slot, stop-first intrabar rule, seeded RNG: good ideas. Only 5-min/60d Yahoo data, `random` stdlib, no block bootstrap, no costs, verdict thresholds heuristic. Rewrite with numpy, block bootstrap, costs, CIs |
| risk (check.py) | Adapt (Phase 5) | Rule-check concept reusable; must be fail-closed and model-independent |
| budget (size.py) | Adapt (Phase 5) | Decimal-based sizing is a good practice; extend to portfolio constraints |
| entry / exit / scanner | Reference only | Opening-range logic useful for Phase 3; their 15-min ORB, stop at range midpoint are unvalidated hypotheses |
| broker (ticket.py) | Exclude | Alpaca/Claude-MCP flow; our brokers are Robinhood-specific and Python-side |
| alerts, news, analyst, pelosi | Defer / exclude | Out of scope until needed; pelosi relies on PDF scraping |

Methodology concerns: Yahoo-only data with short intraday history; wins claimed from single examples; survivorship/overfitting not addressed; US Eastern DST logic is hand-rolled (use `zoneinfo`).

## codex-plugin-cc
Installed 1.0.6; setup verified, review gate disabled. Command syntax to be verified at first use.
