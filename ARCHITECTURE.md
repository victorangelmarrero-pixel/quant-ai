# Architecture

Src layout, one package `src/quant_ai`, added only when a phase needs it.

| Module | Phase | Role |
|---|---|---|
| `config` | 1 | Immutable pydantic settings, safe defaults |
| `modes` | 1 | Trading modes + guarded transitions (live needs explicit token) |
| `data/` | 2 (done) | `models`, `calendar` (NYSE sessions/zoneinfo), `validation`, `providers/{base,yahoo,ccxt_provider}`, `store` (Parquet + DuckDB), `service` (incremental update), CLI `python -m quant_ai.data` |
| `indicators` | 3 (done) | Vectorized causal indicators (SMA/EMA/RSI/MACD/ATR/Bollinger/ADX/VWAP/rel. volume/z-scores/robust z/corr/ROC) |
| `strategies/` | 3 (done) | Trend, mean reversion, momentum, MTF alignment; structured `Signal` |
| `anomaly/` | 3 (done, OHLCV-only) | Detectors, quality gate, justification (bad data/splits/dividends), unavailable-detector registry |
| `scanner/` | 3 (done) | One-shot scan over cached data, per-series cache, dedupe/expiry registry, explainable ranking, CLI |
| `research/` | 4 | Backtest, walk-forward, Monte Carlo |
| `risk/`, `portfolio/` | 5 | Fail-closed risk engine, sizing, optimization |
| `broker/` | 5-7 | PaperBroker, RobinhoodReadOnlyBroker, RobinhoodExecutionBroker (disabled) |
| `dashboard/` | 6 | Streamlit + Plotly |
| `ai/` | 8 | Optional local Ollama explanations (never authoritative) |

## Principles
- Deterministic core; zero AI tokens by default (ECO mode).
- Risk engine is independent of any model and fails closed.
- Settings reject assisted-live mode and execution. Phase 7 must enforce separate, verified human approval for each order at the broker boundary.
- Data is never fabricated; live/delayed/historical/simulated are labelled.
- No Docker, Redis, or servers in v1. Embedded DuckDB + Parquet files.

## Decisions
- D1: Python 3.12 venv; pandas 3 / numpy 2 / pydantic 2.
- D2: Foundation installs only numpy, pandas, pydantic, pytest, ruff. DuckDB, pyarrow, Streamlit, Plotly, SciPy, scikit-learn, CCXT arrive with the phase that needs them.
- D4: Bars stored raw (split-adjusted, not dividend-adjusted) + dividend/split columns; adjusted series derived locally. Yahoo Adj Close not stored.
- D5: Provider failures and unverified restatements leave the Parquet snapshot intact. Validation reports gaps and shortfalls without filling them.
- D6: NYSE session rules apply from 2022-01-01. Validation reports off-grid bars as errors and gaps as warnings.
- D3: TA-Lib deferred: needs a C library; decide in Phase 3 (pure pandas/numpy indicators are likely sufficient and easier to audit).

## Permanent requirement: Market Inefficiency & Anomaly Detection Engine
Module `anomaly/` (detectors in Phase 3, validation in Phase 4, ranking/alerts in Phases 5-6). Deterministic Python only, zero AI tokens, runs as a local background monitor with configurable intervals, incremental updates and caching.

**Detector families:** cross-exchange discrepancies and legitimate arbitrage; statistical mispricing / mean reversion; flash crashes and abnormal moves; abnormal volume (relative volume); order-book / liquidity imbalance; news- and earnings-driven overreaction; correlation breakdown; lead-lag; ETF dislocations; funding-rate and futures-basis anomalies; volatility and regime transitions; unusual spreads.
**Methods:** configurable thresholds, z-scores, volatility-adjusted deviations, rolling correlations; multiple-testing control (e.g. Benjamini-Hochberg FDR), out-of-sample validation, overfitting guards.
**Per-opportunity evaluation:** significance, historical recurrence, net expected profit after costs/spread/slippage, liquidity, required capital, feasibility, expected duration, downside, conflicting evidence, data freshness/reliability, out-of-sample performance.
**Must separate real inefficiencies from:** bad data, stale quotes, structural changes, justified moves (data-quality gates run first; failing data suppresses detection).
**Output:** ranked "Market Opportunities" dashboard section (net opportunity, risk, feasibility, capital efficiency); local, de-duplicated alerts with cooldowns.
**Safety:** never exploit broker bugs, erroneous quotes, unauthorized access or exchange vulnerabilities. Anomalies never auto-execute; every proposal passes the independent risk engine and the mode's approval rules. No-trade is a valid outcome.
**Data implications (Phase 2 design):** store data with provider/exchange, `data_class` and ingest timestamps so multi-venue comparison and freshness checks are possible; quote/order-book/funding/open-interest/news-timestamp datasets are added when their detectors are built.

## Phase 3 design notes
- **Causality:** every indicator/feature at bar t uses bars <= t; signals exist only from the bar's close. Tests assert truncation invariance and future-rewrite invariance for indicators, strategies, derived series and detector events.
- **Scanner flow.** Load completed bars as of the requested cutoff, select the trailing window, and run the quality gate at that cutoff. Per-series results can be reused when the config, primary and higher-timeframe bars, quality gates, and corporate-action maps match. Cross-series detectors are recomputed on each scan. Ranking runs after expiry and before accepted opportunities enter the alert registry.
- **Historical replay.** Use `run_scan(..., now=cutoff, write_state=False)` to bypass the persisted result cache and alert registry. The CLI's `--dry-run` opens the store read-only. Replays see the current stored revision of each bar and the daily actions whose bars closed by the cutoff.
- **Opportunity timing.** The primary detector supplies `known_at`. `evaluated_at` records the scan cutoff used for ranking, including newer feature and strategy evidence.
- **Incremental scope:** the data layer downloads incrementally; the scanner skips unchanged series but recomputes indicators over bounded tail windows (O(window)) rather than streaming state. Streaming recursions are a later optimisation.
- **Config:** `ScannerConfig` (pydantic, optional `config/scanner.toml`). All thresholds/weights/cost assumptions are adjustable and unvalidated.
- D7: Strategy `evaluate()` emits SHORT CANDIDATE only as research-only; no execution path exists.
- D8: Momentum agreement uses the MACD line, not the histogram (histogram vanishes in steady trends).
- D9: Event age, expiry, and alert cooldown count completed market bars. A trigger stays eligible through age 12 with the default detector and scanner settings.
