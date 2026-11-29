# Architecture

Src layout, one package `src/quant_ai`, added only when a phase needs it.

| Module | Phase | Role |
|---|---|---|
| `config` | 1 | Immutable pydantic settings, safe defaults |
| `modes` | 1 | Trading modes + guarded transitions (live needs explicit token) |
| `data/` | 2 (done) | `models`, `calendar` (NYSE sessions/zoneinfo), `validation`, `providers/{base,yahoo,ccxt_provider}`, `store` (Parquet + DuckDB), `service` (incremental update), CLI `python -m quant_ai.data` |
| `strategies/`, `indicators/` | 3 | Baseline strategies (trend, mean reversion, momentum) |
| `research/` | 4 | Backtest, walk-forward, Monte Carlo |
| `risk/`, `portfolio/` | 5 | Fail-closed risk engine, sizing, optimization |
| `broker/` | 5-7 | PaperBroker, RobinhoodReadOnlyBroker, RobinhoodExecutionBroker (disabled) |
| `dashboard/` | 6 | Streamlit + Plotly |
| `ai/` | 8 | Optional local Ollama explanations (never authoritative) |

## Principles
- Deterministic core; zero AI tokens by default (ECO mode).
- Risk engine is independent of any model and fails closed.
- No mode transitions into live-capable operation without explicit confirmation; no autonomous live trading exists.
- Data is never fabricated; live/delayed/historical/simulated are labelled.
- No Docker, Redis, or servers in v1. Embedded DuckDB + Parquet files.

## Decisions
- D1: Python 3.12 venv; pandas 3 / numpy 2 / pydantic 2.
- D2: Foundation installs only numpy, pandas, pydantic, pytest, ruff. DuckDB, pyarrow, Streamlit, Plotly, SciPy, scikit-learn, CCXT arrive with the phase that needs them.
- D4: Bars stored raw (split-adjusted, not dividend-adjusted) + dividend/split columns; adjusted series derived locally. Yahoo Adj Close not stored.
- D5: Provider failures never modify the cache; gaps/shortfalls are reported, never filled.
- D6: Equity timestamps are session-aware; unknown ad-hoc market closures surface as `unexpected_bars`.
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
