# Project state
**Phase 5 (risk management + portfolio optimisation) implemented and verified; awaiting approval. On cached data the $100 aggressive plan holds 100% CASH (no validated edge). Live execution disabled. Data-acquisition proposal written (docs/DATA_ACQUISITION_PROPOSAL.md), NOT approved, nothing downloaded.**
**Phase 4B (audit remediation) complete, awaiting approval for Phase 4C. All 7 high findings fixed; M6 partial (FDR deferred); see REVIEW_LOG.md.**
Commits: Phase 1 `5f6bb95`, Phase 2 `de76c1b`, Phase 3 (see `git log`).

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
