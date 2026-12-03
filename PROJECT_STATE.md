# Project state

**OpenBB data integration**. The data CLI supports optional cached macro and futures datasets through an isolated, free-only bridge. See [OpenBB integration](docs/OPENBB_INTEGRATION.md).

**Phase 7 T4**. The equity/ETF paper worker adds a NYSE session clock, immutable Yahoo batches, 65 isolated books, and a separate audit journal and LaunchAgent renderer. See [Operations](docs/OPERATIONS.md).

**Phase 7 T1**. The paper worker journals committed observations, signals, simulated orders and fills, and accounting snapshots. The audit CLI supports local anchoring, verification, export, and independent ledger reconciliation. See [Audit integrity](docs/AUDIT_INTEGRITY.md).

**Phase 6D checkpoint**. All 60 Coinbase files are snapshotted and validated. The real-data BTC evaluation and sizing mechanics runs produced no supported claim. The exposed Yahoo 324-trade momentum result failed its random-entry gate on the fixed-trial lower bound. The new timing diagnostic also fell short of pre-registered synthetic power. Full local research jobs need host launch and the full test suite needs a localhost-capable environment. See [Phase 6D handoff](docs/PHASE6D_HANDOFF.md).

**Phase 7 preparation**. The deterministic paper-only worker, resumable ledgers, matched-window reporting, read-only Robinhood quotes and the Terminal Paper Lab are implemented. Robinhood verification is pending on the supervisor host. The seven-day experiment remains unstarted. See [Phase 7 plan](docs/PHASE7_PLAN.md).
**STATUS (2026-11-29): Phase 5 audit remediation complete and verified (428 tests, Ruff clean). HISTORICAL DATA ACQUISITION IS IN PROGRESS (Tier 0 Yahoo complete; Tier 1 Coinbase running in background). Evaluation phase NOT started; no backtest/anomaly/leverage conclusions exist on the expanded data.**
- Phase 6C terminal built (Claude, no Codex): `src/quant_ai/api/` (FastAPI, reason translations), `frontend/` (React/TS/Vite/Tailwind/Lightweight Charts/Plotly), `scripts/run_terminal.sh`, `docs/TERMINAL.md`, 21 screenshots in `docs/screenshots/`. Verified in headless Chrome (1440x900, 1920x1080), interaction script found+fixed 2 real bugs (stale-closure splitter, timeframe/data mismatch). Research: Yahoo evaluation + $100 account study COMPLETE, no supported claim; Coinbase 1m still downloading.
- Phase 6B dashboard built (Claude, no Codex): `src/quant_ai/dashboard/` (calc, sources, paper, quotes, theme, app), `scripts/run_dashboard.sh`, 60 dashboard tests incl. all pages x modes, calc verified against `results.json`. Not visually screenshot-verified. Depends on: full evaluate/account runs (running), per-trade ledger export (not yet), Phase 7 broker/live wiring.
- Tier 0 Yahoo: 200 series, 448 requests, 0 errors, daily from 2000 + 1h 700d / 5m 55d / 1m 25d (Yahoo hard limits). Data dir ~43 MB (budget 2 GB, hard stop 1.6 GB).
- Tier 1 Coinbase (15 USD pairs x 1d/1h/5m/1m): runner `scripts/run_tier1.sh` (log `data/logs/tier1.log`, resumable via `data/manifest.json`). Throughput raised 0.7 -> ~3.9 req/s (keep-alive + 4 workers, shared 5 req/s cap vs documented 10/s public limit).
- Real-data defects fixed: Yahoo backfill false restatement; Yahoo intraday window clamp + per-series failure isolation; Coinbase connection-per-request latency.
- Not done: Alpaca, Binance/perp data (eligibility unresolved, docs/PERP_DATA_RESEARCH.md), and the full $100 account study.
- Resume: `nohup caffeinate -i scripts/run_tier1.sh >/dev/null 2>&1 &` (safe to repeat; completed series skipped).
Commits: Phase 1 `5f6bb95`, Phase 2 `de76c1b`, Phase 3 (see `git log`).

## Backtest corrections

- Stitched walk-forward metrics use the minimum test-fold bar coverage and report each fold's coverage.
- The opt-in `flat_by_session_close` exits remaining equity and ETF positions at the NYSE calendar close, including early closes. Forced fills use the last completed same-session bar's close and standard costs. Crypto ignores the flag.
- Stitched walk-forward risk marks now carry cumulative fold costs. The summary reconciles to the sum of fold costs and the closed-trade costs in the regression fixture.
- Task 2a adds the offline `quant_ai.research evaluate` CLI for verified Yahoo snapshots. Evaluation uses a hashed protocol, purged frozen selection, long-only $100 books, and a joint anomaly family for both entry delays. Only the quick mechanics run has been run on the Yahoo snapshot. The full study and its runtime remain unmeasured.
- Task 2b adds `quant_ai.research account` for the $100 sizing and leverage grid, risk-gated portfolio return distributions, and cash and buy-and-hold comparisons. The real-snapshot quick run exercised hypothetical entries and the opt-in 2x margin comparisons. Scheduled carry now enters replay reward checks, initial risk and the pre-trade liquidation buffer. The full account-study runtime remains unmeasured.

## Done in Phase 3
- `indicators.py` (causal, vectorized), `strategies/` (trend, mean reversion, momentum, MTF), `anomaly/` (9 detectors,
  quality gate, justification, 5 honest "unavailable" detectors), `scanner/` (config, state, ranking, scan, CLI).
- Watchlist now 5m/1h/1d. Small real datasets cached (gitignored `data/`, ~1.5 MB). Real-data fixtures in `tests/fixtures/cache` (144 KB).
- Tests: 137 deterministic passed, 2 live smoke passed (`pytest -m live`). Ruff clean. No Codex used (reserved for Phase 4 start).
- Real-data scan findings fixed during the phase: age counted in wall-clock bars (now market-time); early-close volume baseline false positive (now rejected); MACD-histogram momentum design flaw (now MACD line); `expected_bar_starts` microsecond rounding bug; flash-crash "bad print" logic unreachable (now explicit wick path).

## Known limitations / methodological concerns
- No multiple-testing control, significance calibration or out-of-sample validation yet: ~9 detectors x 18 series per scan will produce chance hits. Robust z of heavy-tailed returns is not a p-value. (Phase 4)
- Correlation/relative-strength z use overlapping windows (overstated significance).
- Strategy/detector parameters, stops/targets, ranking weights and cost assumptions (3/5/60 bps) are untuned guesses; costs are assumed, not measured (no quote data).
- No news/earnings data: moves cannot be attributed; every price event carries that caveat.
- Corporate actions only from the Yahoo daily series; same-day intraday ex-dividend/split events are invisible until the daily bar completes.
- Yahoo drops trailing bars sometimes; Kraken 5m history ~2.5 days; crypto volume seasonality not modelled; other special sessions (e.g. pre-holiday) not modelled beyond early closes.
- Scanner "incremental" = unchanged series skipped via cache; indicators recomputed on bounded windows; cross-series always recomputed.
- Single process, one-shot; no background monitor, no local alert delivery yet (registry only).

## Next
Phase 4 start: targeted Codex audit (calendar logic, restatement logic, signal timing, look-ahead), then backtesting lab,
walk-forward, Monte Carlo, FDR/multiple-testing control for detectors, benchmark comparison.

## Phase 4A/4B summary
- Phase 4A: independent Codex audit (0 critical, 7 high, 8 medium, 4 low). Phase 4B: Codex implemented fixes test-first (22 targeted high-severity cases failed before, pass now); Claude verified.
- Tests: 198 deterministic passed (includes tmp-file tests), 2 live smoke not re-run. Ruff + format clean. No new dependencies or datasets. Local `data/` and test fixtures migrated by rename to the reversible `id-<hex>` layout.
- Existing tests modified (all strengthened): RSI Wilder reference (SMA seed), ADX flat-zero, relative-strength onset inside retention window, dry-run state test (table absence), alert registry test (market bars), real-data determinism (full result), exact mean-reversion midpoint, strategy future-mutation test.
- Repo-history defect found and fixed: `src/quant_ai/data/` was never committed before this phase (ignore rule `data/`); now committed.

## Remaining blockers before a backtesting engine (Phase 4C)
- Signal-to-order-to-fill contract (entry only after signal availability, next-bar execution), conservative same-bar stop/target ordering, explicit exit/invalidation predicates, position sizing, portfolio/cash ledger.
- Costs: commissions, spread, slippage, liquidity (scanner cost score is heuristic only).
- Equity data: split/dividend accounting for prices/quantities/cash, point-in-time universe and delistings (survivorship), pre-2022 calendar.
- Statistics: multiple-testing control (FDR), out-of-sample/walk-forward framework, calibrated significance for detectors (M6 partial).
- Known limits retained: single-writer storage, one-shot scanner, heuristic ranking weights and assumed costs (unvalidated).

## Requirement update (during Phase 4C)
Leverage is now a permanent configurable RESEARCH/SIMULATION requirement (1x-10x, instrument-restricted), planned as Phase 4D; documented in docs/LEVERAGE_RESEARCH.md, CLAUDE.md, ROADMAP.md. The running Phase 4C Codex task still rejects `leverage_enabled=True` by construction (acceptable: 4C engine is unleveraged); 4D replaces this with `leverage_simulation_enabled` + an always-rejected `live_leverage_allowed`. ARCHITECTURE.md pointer to be added after the 4C task finishes (avoid edit collision).

## Phase 4C summary
- New `src/quant_ai/backtest/` (engine, costs, metrics, anomaly_validation, validation, smallaccount, CLI `python -m quant_ai.backtest {run,validate,anomalies,smallaccount}`); `CapitalConfig` ($100 start, $5-$50 positions, $25-$1000 accounts, 20% reserve, 25% position cap, drawdown halt, leverage/shorts rejected); strategies gained causal `exit_long/exit_short`; anomaly caveat text updated (BH-FDR now applied in validation, scanner heuristic still uncontrolled).
- Engine rules: signal at close t, fill at t+1 open + spread/slippage, absolute brackets, gap-through-stop fills at open, ambiguous bar => stop first, no price improvement on targets, long-only, no leverage, cash reserve, edge-consumed-by-costs rejection, dividends credited, drawdown halt, full audit trail. Costs and fractional access are ASSUMPTIONS.
- Tests: 249 passed (198 existing untouched + 51 new), 2 live deselected. Ruff clean.
- Real cached data supports only mechanics checks: 345 daily / 577 hourly / ~1,478 5m bars per US symbol, ~719 crypto bars; 0-10 trades per strategy window; max 18 independent events per anomaly hypothesis (need 30). Survivorship bias present (watchlist universe).
- M6 closed in framework terms (empirical permutation/bootstrap + BH-FDR across 2,250 hypotheses); no detector has yet shown evidence.

## Remaining blockers / next
- Data depth: need far more history (esp. intraday/crypto 5m: Kraken ~2.5 days) via a larger, user-approved data download before any claim is possible; delisted symbols for survivorship.
- Independent Codex audit of `backtest/` recommended; liquidity uses prior-bar dollar volume (assumption); costs assumed.
- Phase 4D leverage simulation; Phase 5 risk engine/optimization; Phase 7 broker verification (fractional shares, min orders, eligibility) remain.

## Phase 4D summary
- Part A: all 11 Phase 4C audit findings fixed (see REVIEW_LOG.md). Part B: `backtest/leverage.py`, `leverage_math.py`, `optimizer.py`, `LeverageConfig` (simulation off by default, max 10x, `live_leverage_allowed=True` rejected, instrument rule table UNVERIFIED), CLI `python -m quant_ai.backtest leverage`.
- Models: margin (borrow interest), perp (hypothetical funding scenarios, adverse-first liquidation, open-gap shortfall beyond collateral => ruin), synthetic daily-reset leveraged ETF; stop-to-liquidation buffer; ruin via block-bootstrap re-simulation; CVaR, drawdown incl. intrabar marks; joint size x leverage optimiser on train windows only, frozen choice vs 1x on matched holdouts; conservative/balanced/aggressive profiles. Codex set balanced = 50% allocation cap, 10% reserve (my spec left it open; adjust if desired). Aggressive grid includes $100 at 10x.
- Verified by Claude: 286 tests pass (249 prior + 37 new, 3 prior tests changed for audited behavior), ruff clean, liquidation known answers (10x/5% => 95.0; short 105.0), daily-reset decay (0.96 vs 0.99), config guards, CLI on cache.
- Cached-data outcome: training evaluations show 10-24 closed trades (<30 minimum); perps have no eligible aligned cached path; zero anomaly candidates. Leverage conclusions are IMPOSSIBLE on this data: no funding history, no leveraged-instrument quotes, no broker marks, survivorship-biased universe, tiny samples.

## Blockers / needs user approval
- Larger historical datasets (esp. multi-year daily for many symbols incl. delisted, deeper crypto/perp data with funding history) require your approval before any download; free-source limits documented in DATA_SOURCES.md.
- Phase 4D code (leverage engine/optimiser) has not had its own independent audit.
- Phase 5 (risk engine/portfolio optimisation) and Phase 7 (broker verification: Robinhood products, Puerto Rico eligibility, min collateral/orders, fees, margin rules, official API) remain.

## Phase 5 summary
- `risk/` (fail-closed RiskEngine, frozen conservative/balanced/aggressive profiles, net-stop volatility sizing with shrinkage of the edge toward zero, stale/spread-proxy/liquidity/signal checks, exposure/cluster/leverage/liquidation-buffer limits, daily-loss/drawdown/total-loss limits, duplicate-order prevention, append-only DuckDB audit, persistent kill switch with CLI-only token reset), `portfolio/` (multi-style ranking, same-asset consolidation, as-of correlation clusters, constrained allocator with explicit CASH, 4D stress replay), `backtest/adaptive_exits.py` (causal ExitPolicy: vol-scaled, trailing, break-even, time-decay; walk-forward; cached SPY study kept fixed policy), optional risk gating inside the backtest engine (risk_engine=None byte-identical).
- CLIs: `python -m quant_ai.portfolio plan ...`, `python -m quant_ai.risk kill-switch {status,engage,reset}`.
- Tests: 350 passed (286 + 64), 2 live deselected; ruff clean; no existing test changed. Verified by Claude (suite, plan output, kill switch lifecycle).
- Default research profile aggressive (user's high risk tolerance); hard invariants not profile-dependent.

## Limitations / next
- Spread is an OHLC proxy; sizing depends on a 30-trade shrinkage prior and assumed costs; short-window correlation is noisy; kill switch is a software guardrail; Phase 5 not independently audited.
- Binding constraint remains DATA: see docs/DATA_ACQUISITION_PROPOSAL.md (decisions needed: Tier 0 approval + symbol list, Tier 1 pairs, Alpaca yes/no, Binance yes/no, size budget).
- Still pending: Phase 6 dashboard, Phase 7 broker verification (Robinhood, Puerto Rico, min collateral, fees, API), Phase 8 local AI, Phase 9 validation, Phase 10 optional live (separate authorization).

## Current working-tree status (2026-11-29 ~16:05 AST), UNCOMMITTED
- Codex task task-mx291j12-6t8xuk FAILED after 18m: `You've hit your usage limit ... try again at 5:17 PM.` Part A (Phase 5 audit fixes H1-H7, M1-M6, L1, assumption registry, split rejection reasons) reached Codex's green checkpoint: Claude re-ran `pytest` = 376 passed, 2 live deselected. Part A has NOT yet been reviewed by Claude beyond the suite (no diff review, no per-finding verification of regression tests) and has not been committed.
- Part B (acquisition) is only drafted: new files `data/acquire.py`, `data/providers/{coinbase,alpaca,http}.py`, `config/universe.toml`, calendar edit (+26/-7) exist but have NO tests; `ruff check` reports 6 B023 (loop-variable closures in `acquire.py:317-318`, a real correctness hazard for segment requests); `ruff format` not applied. Do not run acquisition until fixed and tested.
- Not done: Binance eligibility unresolved (see docs/PERP_DATA_RESEARCH.md); no downloads from any provider; Alpaca untouched.
- Resume plan: after the reset, `codex-companion task --resume-last --write --model gpt-6.2-sol --effort medium` with a prompt limited to: finish Part B (fix B023, calendar 2000-2021 closures + tests, Coinbase/acquire/Alpaca tests, 1M-row read test), then full suite + ruff. Then Claude verifies Part A+B, runs `acquire --dry-run`, then Tier 0/1 downloads within the 2 GB budget, then the evaluation task.

## Phase 7 T2

- Added immutable hourly Coinbase feed publication, readiness, a restartable 25-second supervisor and a macOS user LaunchAgent template. The official seven-day run still requires explicit paper authorization and a scheduled start.
- Phase 7 records `robinhood-indicative-spot-v1` with indicative bid/ask fills, explicit zero fees flagged as unverified, and synchronized public Coinbase quote comparisons. See [Operations](docs/OPERATIONS.md).

## 2026-11-30 launch status
- Crypto paper worker: LaunchAgent `com.quantai.phase7`, root data/paper/phase7, scheduled start 2026-11-30T07:00:00Z (first tick 08:00Z). Equity worker: `com.quantai.phase7equity`, root data/paper/phase7-equity, activates at the 09:30 ET open on 2026-11-30 if readiness passes (else next session). Dashboard with Trade Tracker on http://127.0.0.1:8766 (old 8765 instance untouched, lacks tracker routes). See docs/OPERATIONS.md and docs/REQUIREMENTS_TRACEABILITY.md.
## Local intelligence research

- Added a standalone Ollama bull/bear debate with a veto-only adapter, validated local cache and JSONL archive. The paper workers have no debate integration. See [Local intelligence](docs/LOCAL_INTELLIGENCE.md#bullbear-debate).
