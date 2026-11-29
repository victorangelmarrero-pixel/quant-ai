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
| `backtest/` | 4C | Offline event-driven simulator, walk-forward, bootstrap, anomaly FDR and small-account study |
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

## Permanent requirement: small-account-first architecture ($100 start)
Every sizing, cost, ranking and validation component must work for a $100 account first.
- **Capital defaults** (`config.CapitalConfig`): starting capital $100; position-size grid $5/$10/$15/$20/$25/$50; account-size grid $25/$50/$100/$250/$500/$1000; cash reserve and per-position caps; leverage and shorts rejected at construction.
- **Economics:** costs are fractions of notional, so small orders feel fixed minimums and spreads most. Trades are rejected pre-trade when round-trip cost consumes too much of the expected reward, or when minimum order sizes cannot be met. No-trade is a first-class outcome.
- **Accessibility:** research flags opportunities as `small-account accessible` only if long-only, unleveraged, fractional-compatible (assumption pending Phase 7) and liquid at the intended notional. Arbitrage, shorting and leveraged products are marked inaccessible, not assumed.
- **Comparison:** the same market path is replayed under every position size; results report net profit, drawdown, cost drag, capital efficiency (net profit per capital committed), idle cash, and Pareto-efficient (return, risk, capital) combinations.
- **Safety:** depletion guards (reserve, trade-frequency limit, drawdown halt); research-only until separately approved.


## Phase 4C offline validation

Signals use completed bars. At an explicit cutoff, source opens strictly before the
cutoff can execute and closes at or before it can supply features. A forming bar supplies
its timestamp and open. At a shared timestamp the portfolio processes closes, then gap
and previously signalled exits, then entries in symbol order. Intrabar fills carry the
bar-close timestamp. Stops resolve ambiguous bracket touches. The event ledger retains
open, adverse and post-fill marks for drawdown and the halt, and the return clock uses
completed closes. The final report values open positions and reports pending orders.

The default position request is $15. Risk-based sizing budgets modeled net stop loss,
including trading costs. The report tracks stop-gap excess separately. The entry caps
apply before funding the trade,
with cash reserved for both commissions and the configured reserve. Drawdown halts latch
for the replay. The daily trade limit uses one New York calendar date across the portfolio.
Entry participation uses the prior completed bar's close times volume as a liquidity proxy
and can reduce or reject an entry. Risk exits have priority over the entry cap. An entry
whose expected next open is missing is cancelled. Stops and timed exits on existing positions
can only be evaluated against the observed bars. Scanner round-trip costs split into equal
spread and slippage components on each side. Costs, participation, minimum orders and
fractional access are assumptions.

Strategy validation uses chronological train, validation and test windows with a holding-bar
gap. Each symbol stops taking entries early enough to exit before the segment ends.
The default sensitivity grid varies only stop ATR by ±10%. Training selects by net
return. The chronological test alone feeds the claim gates, and separate anchored or rolling
walk-forward windows report stitched net equity across flat-account boundaries. Guard peaks
restart at each walk-forward segment. The buy-and-hold benchmark pays entry and exit costs
using the first eligible and last observed opens of the segment. Random-entry trials shuffle eligible signal timing with each symbol’s signal count fixed.
They retain the selected strategy’s cost, sizing, bracket and exit policies.

Ratios require the minimum closed-trade count, complete return-clock coverage and a minimum
number of disjoint period blocks. Mixed equity and crypto portfolios use UTC daily returns.
Geometric annualisation uses the expected period count, including missing interior bars.
Expectancy resampling groups simultaneous exits by portfolio clock period and checks
sensitivity to the treatment of endpoints. Block independence is an assumption. The ruin estimate is the share of
resampled paths crossing an equity threshold. Its interval describes simulation uncertainty
conditional on the sample and block model. The claim also requires positive test-period
return, a strictly positive expected-value bootstrap interval, a random-entry p-value at
most 0.10, and no single trade or period above half of net profit.

## Phase 4D leverage research

The opening, bracket, closing and fill paths are shared with the 1x replay. A leverage
research configuration enables instrument-restricted simulations. Leveraged positions
account for collateral, borrowing, carrying charges, marked P&L, receivables and liabilities.
The liquidation model checks the adverse range before the favorable range. Open gaps fill
at the open and may create shortfalls beyond collateral. The separate gap stress applies
5%, 10% and 20% adverse shocks to in-position marks.

The optimiser selects on chronological training windows. A frozen choice is paired with the
same strategy at 1x on the same dates, collateral request and profile. ETF scenarios derive
daily-reset marks from the underlying and use its original strategy signals. The report
includes cash and separate eligible underlying universes for margin, perpetual and ETF
scenarios. See [Leverage research](docs/LEVERAGE_RESEARCH.md).
