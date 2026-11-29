# Leverage: configurable research and simulation feature (permanent requirement)

Status: REQUIREMENT, not implemented. Planned as Phase 4D, after the Phase 4C backtesting engine is validated.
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
6. **Rejection gate:** leverage above 1x is rejected unless, out of sample and net of all costs, it improves risk-adjusted performance (e.g. Calmar/Sortino and ruin probability not worse, bootstrap CI supports the improvement) versus the unleveraged version of the same strategy; otherwise `REJECTED: leverage adds risk without evidence of improved risk-adjusted performance`.

## Broker facts to verify in Phase 7 (UNVERIFIED, do not assume)
Robinhood perpetual futures and other leveraged products: whether they exist and are offered; Puerto Rico eligibility; account types; minimum collateral and order sizes; leverage limits; funding and fee schedules; official API/MCP availability for local software; leveraged-ETF eligibility. Use only official interfaces and documentation.

## Configuration direction
Replace the boolean `leverage_enabled=False` constraint with: `leverage_simulation_enabled` (research flag), `max_simulated_leverage` (1-10), per-instrument rule table, and an independent `live_leverage_allowed=False` that stays rejected at construction.
