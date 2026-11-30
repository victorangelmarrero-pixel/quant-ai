# Requirements traceability (audit pass 1, 2026-11-30 01:15 AST)

Status key: DONE = implemented and covered by tests/evidence I saw; PARTIAL; MISSING; UNTESTED = code exists, no verification of the behavior; BLOCKED.
Basis: file survey, PROJECT_STATE.md, docs/PHASE7_PLAN.md, `pytest` (all pass), `ruff` (clean). Items marked "doc-claimed" come from project docs and have NOT been re-verified in this pass.

| # | Requirement | Status | Evidence / gap |
|---|---|---|---|
| 1 | Market data acquisition + validation (US cached, Coinbase, Yahoo snapshot) | PARTIAL | Historical snapshots exist; data/ohlcv is static. No continuous equity/ETF feed. |
| 2 | Continuous live ingestion (equities/ETFs/crypto) | PARTIAL | Crypto: Coinbase hourly feed producer + Robinhood quote collector run inside the worker. Equity: Yahoo hourly feed (unofficial, indicative) built; unverified live until the first session. |
| 3 | Indicators, momentum/trend/mean-reversion/breakout | DONE (doc-claimed) | Phases 2-4; no evidence of edge (data-limited). |
| 4 | Anomalies + BH-FDR | DONE framework / no findings | Zero candidates on cached data. |
| 5 | Regime detection | UNTESTED | Not located in this pass; needs search. |
| 6 | Day/swing/long-term strategies | PARTIAL | Phase 7 sleeves are hourly BTC/ETH only; daily/long-term need separate registration (per PHASE7_PLAN). |
| 7 | Backtest, walk-forward, Monte Carlo | DONE (doc-claimed) | Phase 4C/4D; 4D and 5 not independently audited per PROJECT_STATE. |
| 8 | Sizing + leverage optimisation | DONE (simulation) | Leverage instrument rules UNVERIFIED; no leveraged quotes. |
| 9 | Portfolio allocation + risk engine | DONE (doc-claimed) | Fail-closed engine, kill switch, DuckDB risk journal with `verify_integrity`. |
| 10 | Phase 6D outstanding evaluations | PARTIAL | Evaluation + Yahoo diagnostic collected (docs/PHASE6D_RESULTS.md, no supported claim); account study still running (6/15). |
| 11 | Robinhood read-only crypto quotes | DONE (cost verification) / UNVERIFIED executability | docs/ROBINHOOD_EXECUTION_COSTS.md: ~187 bps spread, estimated_price returns mid; cost model updated (cost version recorded per fill). |
| 12 | Defeat Beta evaluation | DONE (evaluation) | Yahoo-derived, not independent; daily only; docs/DATA_SOURCE_EVALUATIONS.md. Not integrated. |
| 13 | Robin Stocks evaluation | DONE (rejected) | Unofficial, credential-based, order functions; not installed. |
| 14 | Local AI layer (Ollama) | PARTIAL | `src/quant_ai/intel/` with tests, benchmark done; AI cohort worker NOT built (advice-file contract only). |
| 15 | OpenJarvis evaluation | DONE (not adopted) | docs/OPENJARVIS_EVALUATION.md. |
| 16 | Trade Tracker with chart markers, filters, export | PARTIAL | Built with API tests and frontend build; no forward trades exist yet so live UI is UNTESTED against real fills. |
| 17 | Hash-chained journal | DONE (tamper-evident) | journal.py, anchors outside repo, tamper tests + manual tamper check. Not tamper-proof. Not independently audited. |
| 18 | Independent reconciliation command | DONE | `reconcile` rebuilt 65 portfolios from journal in rehearsal; edited state detected in tests. |
| 19 | Tamper/restart/stale/partial-fill tests | PARTIAL | Phase 7 tests cover idempotent resume, stale, kill switch (doc-claimed). Tamper tests absent. |
| 20 | 65 portfolios (12 variants x 5 capitals + 5 validated cash) | DONE (rehearsal) | Rehearsal exported 65 ledgers (doc-claimed). |
| 21 | Benchmarks (SPY TR, cash, BTC, ETH, equal-weight) | PARTIAL | Implemented in report; matched windows need live verification. |
| 22 | Autonomous operation | PARTIAL | launchd agents (crypto, equity) loaded; depend on Mac awake (caffeinate -i), lid open/powered, network. |
| 23 | Official 7-day crypto experiment | SCHEDULED | Start 2026-11-30T07:00Z; first tick 08:00Z. |
| 24 | Official equity experiment | SCHEDULED | Agent loaded; activates at 14:30Z open if readiness passes, else next session. |
| 25 | Website redesign (docs only) | DONE (doc only) | ROADMAP.md. |

## Honest scope assessment
Sections 3, 5, 7 (tracker), 8 (hash chain + verifier) and 12 (launchd) are each multi-hour tasks. Equities cannot launch at 10:30 AM PR (about 9h away) unless an equity feed and equity-capable worker exist by then, which is unlikely to be safe. The crypto experiment is the realistic first launch.

## Proposed order (each ends with tests + local commit; no push)
A. Critical path: live crypto candle feed producer, hash-chained journal + `verify` command, tracker fields/export, launchd agent, readiness gate, then official crypto start.
B. Execution realism: Robinhood spread/fee investigation using collected quotes.
C. Ollama benchmark and optional AI cohort (non-blocking).
D. Defeat Beta / Robin Stocks / OpenJarvis evaluations, equity feed and equity launch at next eligible session.
E. Phase 6D result collection and final report.
