# Leverage: configurable research and simulation feature (permanent requirement)

Status: Phase 4D research implementation. The cached path supports mechanics checks and descriptive scenarios.
Supersedes the earlier "leverage permanently excluded" wording. Leverage is supported for RESEARCH and SIMULATION only.

## Hard safety boundary (unchanged)
- Live leveraged execution is DISABLED and unreachable until ALL of: backtesting validated, paper trading completed, broker capabilities verified (Phase 7), and explicit user approval. Simulation settings can never enable live execution (`modes`/`Settings` still reject `execution_enabled` and `assisted_live`).
- Leverage never defaults on: default multiplier 1x. Simulation multipliers are an explicit research parameter (1x-10x grid), always subject to the instrument's own restrictions.
- All simulation is local Python, zero paid AI calls. Nothing here assumes leverage creates an edge.

## Scope to build (Phase 4D)
1. **Instrument model:** per-instrument leverage rules: max multiplier, initial/maintenance collateral, minimum collateral, minimum order size, fee schedule, funding mechanics, shorting allowed. Types: unleveraged spot/ETF (1x), leveraged ETFs (daily-reset: model volatility decay/path dependence from the actual price series, never as a constant multiple), margin, perpetual futures (funding rate, mark vs last, liquidation), others as verified.
2. **Liquidation engine:** liquidation price from entry, multiplier, maintenance margin and fees; intrabar liquidation checks using the conservative same-bar rule (adverse extreme first); gap-through-liquidation losses can exceed collateral in simulation and are reported as such; stop-loss must be hit before liquidation with a safety buffer or the trade is rejected.
3. **Costs:** fees, spread, slippage, funding paid/received per funding interval, borrow/financing where applicable; all configurable assumptions until verified.
4. **Joint optimisation:** choose position size and leverage together under constraints (max loss per trade as % of equity, liquidation buffer, cash reserve, drawdown halt, ruin threshold). The objective is risk-adjusted net expectancy or capital efficiency subject to the constraints, never "maximise leverage".
5. **Comparison harness:** identical signals and market path replayed at 1x..10x (and unleveraged cash baseline); report net expectancy, max drawdown, probability of ruin (block bootstrap, explicit assumptions), liquidation count, funding drag, capital efficiency (net profit per capital committed/collateral), and out-of-sample results.
6. **Rejection gate:** leverage above 1x requires adequate holdout samples, a positive paired interval, and Calmar, Sortino and resampled ruin at least as favorable as 1x. Otherwise the report says `REJECTED: leverage adds risk without sufficient out-of-sample risk-adjusted evidence`.

## Broker facts to verify in Phase 7 (UNVERIFIED, do not assume)
Robinhood perpetual futures and other leveraged products: whether they exist and are offered; Puerto Rico eligibility; account types; minimum collateral and order sizes; leverage limits; funding and fee schedules; official API/MCP availability for local software; leveraged-ETF eligibility. Use only official interfaces and documentation.

## Running the offline study

```bash
python -m quant_ai.backtest leverage --symbols SPY BTC/USD --timeframe 1d --profile all --instrument-type all
python -m quant_ai.backtest leverage --symbols BTC/USD --timeframe 1h --instrument-type perp --funding-bps 5 --json
```

The leverage subcommand opts into the research grid. The Python API defaults to 1x and
requires `leverage_simulation_enabled=True` for higher multiples. The independently
configured `live_leverage_allowed` field only accepts `False`. `--position-usd` accepts a
space- or comma-separated grid of collateral requests. The balanced profile uses a 50%
position cap and 10% reserve. The aggressive profile searches requests through $100 with
multipliers through 10x where permitted. Costs and available cash can reduce actual fills.

### Accounting assumptions

- The margin model applies interest on borrowed entry notional using elapsed time and an
  ACT/365 convention. Perpetuals apply scenario funding at UTC interval boundaries using
  the available underlying mark. All simulated fills use taker fees. The rule table records
  maker fees for review.
- The liquidation threshold uses maintenance on entry notional. The threshold includes
  accrued financing and estimated closing friction. Open gaps can exceed collateral.
  The model records shortfall, debits available cash, and reports any excess written off
  at the cash floor. OHLC extremes cannot establish which order actually filled first.
- Synthetic ETF marks compound each daily underlying close-to-close return with the
  configured multiple, expense ratio and financing drag. Intraday extremes and opens use
  the same day’s reset. The first day starts at the first available underlying open. An
  exhausted synthetic NAV makes that replay unavailable.

### Statistical limits

- Training scores positive net expectancy against the larger of drawdown and period tail
  loss. The report states the number of configurations searched. Validation and test
  compare only the frozen choice against 1x. Paired intervals use common return blocks
  and adjust the tail level for the declared profile and instrument comparisons.
- Conditional ruin resamples synchronized OHLC-ratio blocks, reconstructs gap and intrabar
  paths, and reruns the strategy. This assumes exchangeable blocks and omits dividend
  cash flows from resampled paths. It reports the explicit bar horizon, ruin floor,
  number of draws and terminal P&L tail loss. Thin or unaligned samples leave the estimate
  unavailable. The estimate describes those resamples and carries no future-probability
  interpretation.
- The funding sensitivity grid reports hypothetical −5, 0, +1, +5 and +10 bps per
  effective interval. It stays outside the holdout evidence gate. Gap shocks likewise
  remain separate from the historical-path metrics.
