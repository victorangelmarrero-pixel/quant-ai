# Requirements traceability (audit pass 1, 2026-11-30 01:15 AST)

Status key: DONE = implemented and covered by tests/evidence I saw; PARTIAL; MISSING; UNTESTED = code exists, no verification of the behavior; BLOCKED.
Basis: file survey, PROJECT_STATE.md, docs/PHASE7_PLAN.md, `pytest` (all pass), `ruff` (clean). Items marked "doc-claimed" come from project docs and have NOT been re-verified in this pass.

| # | Requirement | Status | Evidence / gap |
|---|---|---|---|
| 1 | Market data acquisition + validation (US cached, Coinbase, Yahoo snapshot) | PARTIAL | Historical snapshots exist; data/ohlcv is static. No continuous equity/ETF feed. |
| 2 | Continuous live ingestion (equities/ETFs/crypto) | MISSING (equities), PARTIAL (crypto) | Only Robinhood crypto quote JSONL (`data/quotes/`) runs; no scheduler for candles; no equity quote source. |
| 3 | Indicators, momentum/trend/mean-reversion/breakout | DONE (doc-claimed) | Phases 2-4; no evidence of edge (data-limited). |
| 4 | Anomalies + BH-FDR | DONE framework / no findings | Zero candidates on cached data. |
| 5 | Regime detection | UNTESTED | Not located in this pass; needs search. |
| 6 | Day/swing/long-term strategies | PARTIAL | Phase 7 sleeves are hourly BTC/ETH only; daily/long-term need separate registration (per PHASE7_PLAN). |
| 7 | Backtest, walk-forward, Monte Carlo | DONE (doc-claimed) | Phase 4C/4D; 4D and 5 not independently audited per PROJECT_STATE. |
| 8 | Sizing + leverage optimisation | DONE (simulation) | Leverage instrument rules UNVERIFIED; no leveraged quotes. |
| 9 | Portfolio allocation + risk engine | DONE (doc-claimed) | Fail-closed engine, kill switch, DuckDB risk journal with `verify_integrity`. |
| 10 | Phase 6D outstanding evaluations | PARTIAL | One `research account --resume` job running (PID 7680, ~1h50m). Two other results not located; to confirm. |
| 11 | Robinhood read-only crypto quotes | PARTIAL | Collector + GET allowlist exist. Spread (~187 bps), quote type, fee/markup, executable-vs-indicative all UNVERIFIED. |
| 12 | Defeat Beta evaluation | MISSING | Not started. |
| 13 | Robin Stocks evaluation | MISSING | Not started (read-only/no-credentials constraint applies). |
| 14 | Local AI layer (Ollama) | MISSING | Ollama running; qwen3.5 2b/4b/9b present. No integration, benchmark, cohorts or provenance logging. |
| 15 | OpenJarvis evaluation | MISSING | `~/.openjarvis` and `~/OpenJarvis` exist; not yet inspected (will be read-only). |
| 16 | Trade Tracker with chart markers, filters, CSV/JSON export | PARTIAL/UNTESTED | `PaperLab.tsx` exists; Terminal chart markers, per-trade fields list, exports not verified. |
| 17 | Hash-chained, append-only trade/decision journal; separate signal/order/fill/accounting records | PARTIAL | Risk journal has an integrity check; Phase 7 ledgers are mutable JSON with atomic checkpoints, no hash chain, no external anchor. |
| 18 | Independent reconciliation command | MISSING | No rebuild-from-records verifier found. |
| 19 | Tamper/restart/stale/partial-fill tests | PARTIAL | Phase 7 tests cover idempotent resume, stale, kill switch (doc-claimed). Tamper tests absent. |
| 20 | 65 portfolios (12 variants x 5 capitals + 5 validated cash) | DONE (rehearsal) | Rehearsal exported 65 ledgers (doc-claimed). |
| 21 | Benchmarks (SPY TR, cash, BTC, ETH, equal-weight) | PARTIAL | Implemented in report; matched windows need live verification. |
| 22 | Autonomous operation (launchd, heartbeat, no dup workers) | PARTIAL | nohup worker + lock only; no launchd, no equity-session activation. Mac currently held awake by caffeinate/Claude. |
| 23 | Official 7-day crypto experiment | NOT STARTED | Requires clear kill switch file, feed producer (external), authorized UTC-hour-aligned start. Feed producer is the main missing piece. |
| 24 | Official equity/ETF experiment at 10:30 AM PR | BLOCKED | Phase 7 worker covers only BTC/ETH hourly. Needs an equity feed, session calendar and registered strategies. |
| 25 | Website redesign (docs only) | MISSING (doc only) | Will add to ROADMAP. |

## Honest scope assessment
Sections 3, 5, 7 (tracker), 8 (hash chain + verifier) and 12 (launchd) are each multi-hour tasks. Equities cannot launch at 10:30 AM PR (about 9h away) unless an equity feed and equity-capable worker exist by then, which is unlikely to be safe. The crypto experiment is the realistic first launch.

## Proposed order (each ends with tests + local commit; no push)
A. Critical path: live crypto candle feed producer, hash-chained journal + `verify` command, tracker fields/export, launchd agent, readiness gate, then official crypto start.
B. Execution realism: Robinhood spread/fee investigation using collected quotes.
C. Ollama benchmark and optional AI cohort (non-blocking).
D. Defeat Beta / Robin Stocks / OpenJarvis evaluations, equity feed and equity launch at next eligible session.
E. Phase 6D result collection and final report.
