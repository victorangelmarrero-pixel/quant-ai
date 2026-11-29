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
- D6: NYSE session rules apply from 2000-01-01. Validation reports off-grid bars as errors and flags session discrepancies and gaps as warnings.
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

## Phase 5 offline risk and portfolio planning

The risk engine is a decision gate for research and paper simulation. An order carries
the completed signal bar's start time, quality and evidence status, prior-bar dollar
volume, and a two-bar Corwin–Schultz spread proxy in basis points. Freshness uses the
market calendar. The spread gate compares the proxy with a trailing median and MAD
and with the assumed full spread. Intraday US session boundaries and missing bar
pairs are excluded from the spread calculation. The proxy uses OHLC ranges and has
no live bid/ask or executable depth information.

The frozen defaults below are research scenarios. Position caps apply to collateral
per proposal. Asset, cluster, and portfolio exposure limits apply to notional. The
daily loss and drawdown thresholds can be configured when a profile is constructed.
The replay uses the New York calendar date for account-day loss and trade counts.

| Profile | Net stop budget | Daily loss | Drawdown | Total loss | Leverage ceiling | Position cap | Cash reserve |
|---|---:|---:|---:|---:|---:|---:|---:|
| Conservative | 1% | 3% | 15% | 20% | 2× | 25% | 20% |
| Balanced | 2.5% | 7.5% | 30% | 40% | 4× | 50% | 10% |
| Aggressive (research default) | 10% | 20% | 50% | 75% | 10× | 100% | 0% |

The assumed minimum order is $1 for spot and fractional access is configurable.
The gate requires at least 30 completed signal bars, a minimum prior-bar dollar
volume of $1,000, and the applicable 4C participation rate. Margin and perpetual
research also use the 4D instrument bounds and stop-to-liquidation buffer.
Spot stays at 1×. The risk gate can only reduce or reject a proposal.

A loss breach latches the kill switch during a risk mark or decision. DuckDB stores
switch events and append-only decision records in `data/risk.duckdb`. Each decision
records the input hash and ordered reasons. Approving a proposal reserves its
idempotency key permanently and its fingerprint within a 24-hour window. Approval
and its audit entry share a transaction. A journal failure rejects the proposal.
The CLI reset appends a manual switch event and requires the explicit
`RESET-RISK-KILL-SWITCH` token. Replay can use an in-memory journal for an isolated
experiment. Filesystem access to the local DuckDB file remains an administrative
trust boundary.

Sizing uses an ATR stop with the 4C net-stop loss calculation, a zero-mean shrinkage
prior equivalent to 30 trades, a quarter-Kelly ceiling, and profile, liquidity and
instrument caps. The planner ranks day, swing, momentum, mean-reversion and anomaly
candidates by net edge per unit of volatility plus estimation uncertainty. Cached
candidates carry unvalidated evidence and zero allocation by default. Style-specific
gross return assumptions opt into a **HYPOTHETICAL** scenario. The proxy for uncertainty
in those scenarios is volatility. The sample standard error for measured evidence
uses the supplied trade variance and count and can understate serial dependence.

The allocator successively sizes candidates against marginal covariance, keeps one
sleeve per asset and reports the residual as cash. Return correlations use completed
daily bars, pairwise aligned on UTC bar-start date. Pairs with insufficient overlap
get no diversification credit. Equity and crypto sessions have different endpoints
and correlations are noisy in a short rolling window. The reported volatility is a
common-horizon approximation. Conditional portfolio stress reuses 4D synchronized
OHLC-block re-simulation with frozen allocations and a single entry per asset.
It reports 95th-percentile maximum drawdown, 5% terminal P&L expected shortfall,
liquidation and ruin fractions. Mixed signal timeframes use a common daily stress
clock when aligned data permit. Mixed instrument terms or unaligned source clocks
can make stress metrics unavailable. Fractional access, fills and trading costs
remain assumptions at $100.

In the replay, the optional risk gate uses the same proposal decisions before fills
and observes the existing ledger's intrabar, close, open and post-fill risk marks.
The fixed-bracket path remains the default. Adaptive ATR brackets, ATR trails,
cost-aware break-even and time decay update after a completed bar has resolved its
existing bracket. Updated levels apply to the next bar. The walk-forward study
selects from a fixed five-policy grid on training windows and compares only the
frozen selection and the fixed policy on each purged holdout.

### Phase 5 audit remediation

Offline account approvals carry an account and session identifier, a versioned snapshot and an exact
event timestamp. The journal reserves cash including modeled friction, gross and directional exposure,
and an entry slot before returning approval. A simulated fill reconciles the reservation against the
next account version. Cancellation and expiry release unfilled capacity. Changing a session in an
existing account journal requires reconciliation. Replay and planning use isolated journals initialized
from the operator switch. A replay's losses and simulated fills stay inside that experiment.

The New York risk day follows the start of the OHLC interval. Closing risk is observed before the
next day opens. When an OHLC interval straddles midnight, the whole interval is charged to its start
day because the time of the extreme is unknown. Simultaneous closes from different start days use
the highest applicable opening equity for the combined adverse risk mark. Replay carry uses elapsed
time for margin borrowing and UTC funding intervals for hypothetical perps.

Decision and switch streams record policy, event time and commit time and have SHA-256 chains.
`python -m quant_ai.risk kill-switch verify` checks those chains. Historical records migrated from an
older schema are stamped as legacy and retain unknown commit times. The manual reset token is a
software guardrail. The local chains are tamper-evident against uncoordinated edits to records, and
require an external trusted checkpoint to detect coordinated replacement or rewriting of the file.

Portfolio plans include the active assumption registry. No broker rule or account eligibility has
been verified. Named scenarios and explicit CLI overrides stay within offline research. Risk-gated
replay uses explicit, identified evidence available by signal close or labels a per-candidate
hypothetical return assumption. Cash remains a valid result.
