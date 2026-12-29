# Project state

**Order-flow edge study (2026-12-25): predicts a little, does not pay its costs**. 45 signals on NQ order-by-order data and QQQ quotes, 0 of 1,232 trade versions passed. Code in `src/quant_ai/lab/flow/edge/`, page `#flujo`, no orders sent. See [report](docs/orderflow_edge_informe.md).

**Hyperliquid 4h breakout (2026-12-25): no repeatable edge shown**. Fixed base met its written bar (+$15,998 in 2020-2024, +$3,579 in the single 2024-2025 validation) but lost $879 in the last year; best of 2,938 versions rejected (PBO 0.52). Code in `src/quant_ai/hyper/`, page `#rupturas`, 125 tests. The live paper account is ready and NOT started. See [report](docs/hyper_breakout_informe.md).

**Crypto shorts study (finished 2026-12-23): FAIL**. 0 of 5 long+short versions pass and all 5 shorts-only versions lose, 2015-07 to 2024-06, simulated perpetual, 0.40% round trip plus funding. Out-of-sample window not opened. See [result](docs/shorts_result.md).

**$1,500 paper runs (started 2026-12-22)**. `crypto-1500` (LaunchAgent `com.quantai.phase7-1500`, `data/paper/phase7-1500`, 28 days from 2026-12-22T19:00Z) runs the `crypto-multi` variants on seven coins with $10,000 books, assumed Binance.US costs (24 bps round trip) and a net-gain-over-loss entry gate. `btc-trend200` (LaunchAgent `com.quantai.btctrend200`, `data/paper/btc-trend200`, from 2026-12-23T00:00Z) ran the 200-day BTC rule with and without a 15% stop; STOPPED 2026-12-24 at Victor's request, replaced by the seven-coin `crypto-trend-week` run (no trades, both books $10,000; records kept). Rules: [crypto-1500](docs/crypto_1500_preregistration.md), [trend200](docs/btc_trend200_live_preregistration.md).

**Algorithm shadow log (2026-12-22, first cycle finished: elected version M2 FAILED the single comparison)**. The algorithm decides alone. `scripts/shadow_log.py` logs every taken and discarded signal with its hypothetical result; `scripts/shadow_candidates.py` runs a closed list of new versions. Design data ends 2024-06-30, and the comparison period is opened once. See [preregistration](docs/shadow_log_algorithm_preregistration.md).

**AI shadow experiment (built 2026-12-22, PARKED, never started)**. Parked the same day because Victor chose no AI veto. A forward paper test compares the same crypto trades with and without a Claude veto. It will run only on the server, hourly at minute 12, with AI spending capped at $10 per month. See [preregistration](docs/ai_shadow_preregistration.md).

**Phase 7 crypto-multi run (started 2026-12-22T15:00Z)**. A 28-day paper experiment on eight Robinhood-tradable coins runs hourly as LaunchAgent `com.quantai.phase7multi` in `data/paper/phase7-multi`. It catches up after sleep or outages. The blocked two-coin run is preserved in `data/paper/phase7`. See [Operations](docs/OPERATIONS.md).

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

## 2026-12-22 QQQ study (shares and calls)

- Research only, no execution and no change to the running paper tests. The current algorithm on QQQ, plus long calls on
  its entries: 0/36 pass. Details and the price-model caveat are in [STRATEGY_REGISTRY.md](STRATEGY_REGISTRY.md) (H-QQQ).

**T4 forward paper (2026-12-22, prepared, not started)**. Rules, program, tests and a launchd template exist
(`docs/crypto_trend_week_preregistration.md`, `scripts/paper_trend_week.py`). Nothing is installed or running. Starting it
needs Victor's approval.

**Entry-after-jump and trailing-stop study (2026-12-24)**: 0 of 8 versions passed; no live test changed
(`docs/entry_exit_preregistration.md`, `scripts/entry_exit_study.py`). T4 was not started at that time.
**T4 forward paper started 2026-12-24 20:00 UTC, 180 days** (`com.quantai.cryptotrendweek`, `data/paper/crypto-trend-week`), at
Victor's request. Sizing (10 versions) and exit timing (14 versions) studied the same day: 0 passed, T4 unchanged
(`docs/position_size_preregistration.md`, `docs/exit_timing_preregistration.md`). An impossible BTC candle (2017-04-15 23:00 UTC,
open $0.06) is dropped in those two studies only; earlier studies used it.

**Trigger study (2026-12-24)**: acting at once instead of once per hour failed, 0 of 4 rules better (H-TRIGGER). The 5-minute paper
watcher is prepared, not installed or running; starting it needs Victor's approval. T4's first hour (as of 21:00 UTC) was saved on time.

## Strategy Lab and order-flow engine (2026-12-25)

- `src/quant_ai/lab/` (research only, no execution): ORB, IFVG, failed auction, nine daily families, five optimisers, PBO, Reality Check,
  deflated Sharpe, walk-forward, Monte Carlo, locked holdout, simulated accounts, order-flow detectors on real NQ depth (3 days).
- 206,597 distinct configurations, **0 passed**, holdout never opened. No further trade or depth data purchase is recommended.
- Dashboard page `#lab`. Usage: [STRATEGY_LAB](docs/STRATEGY_LAB.md). Results and limits: [informe](docs/strategy_lab_informe.md).

**2026-12-25 — Strategy Lab simplificado.** Victor pidió dejar solo lo importante. `#lab` es una página con resultados, mapa 3D y Monte Carlo; el
laboratorio completo sigue en `#lab-completo`, fuera de los menús. Solo interfaz, sin reinicio. Respaldo: `Dashboard-respaldo-local/antes-del-lab-simple`.

**Reboot recovery and alerts (2026-12-25)**: added `com.quantai.dashboard` and `com.quantai.vigia` (`scripts/vigia.py`), see
[OPERATIONS](docs/OPERATIONS.md#recovery-after-a-reboot-and-alerts). No bot program, rule or data changed. Sudden-kill tests ran on isolated
copies. A real reboot is still pending and needs Victor.

**2026-12-29: transiciones del dashboard.** Diez transiciones aplicadas a las páginas existentes, sin dependencias nuevas: `frontend/src/motion.ts`,
`motion.css` y `components/motion.tsx`. Solo interfaz: no cambió ningún bot, regla, dato ni API. Publicado en `frontend/dist` sin reiniciar el
dashboard. Respaldo: `Dashboard-respaldo-local/antes-de-transiciones`. Pendiente: `#flujo` no muestra sus datos hasta reiniciar el dashboard.
