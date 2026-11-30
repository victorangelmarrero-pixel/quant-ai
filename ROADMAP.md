# Roadmap
1. Foundation (done) 2. Market data (done) 3. Strategy engine + anomaly scanner v1 (done, awaiting approval) 4. Research (backtest, MC)
5. Risk & optimization 6. Dashboard 7. Robinhood (verify official docs; read-only first)
8. Local AI (Ollama) 9. Validation (paper, Codex reviews, security) 10. Optional assisted live (separate authorization)
Each phase ends with a report; the next starts only on user approval.

## Cross-cutting: Anomaly Detection Engine (permanent)
Phase 2: data model keeps venue + data class + freshness metadata. Phase 3 (done): OHLCV detectors (abnormal move, flash crash, volume, deviation, volatility, overreaction, regime, correlation breakdown, relative strength) + ranking + scanner CLI. Phase 4: significance, FDR control, out-of-sample validation. Phase 5: cost/liquidity/capital feasibility, risk-engine gating. Phase 6: Market Opportunities dashboard + local alerts. Phase 7+: venue-specific data (order books, funding, basis) as available. Phase 9: paper-trade validation.

## Phase 4C (in progress): backtesting lab + statistical validation (small-account-first)
Event-driven engine (next-bar execution, conservative intrabar rules, cash ledger, costs, liquidity), analytics, anomaly validation with BH-FDR (closes M6), walk-forward / block bootstrap / sensitivity / benchmarks, small-account simulations ($25-$1000 accounts, $5-$50 positions).

## Phase 4D (planned, after 4C is validated): leverage research and simulation
See docs/LEVERAGE_RESEARCH.md: instrument leverage rules, liquidation/maintenance/funding model, 1x-10x comparison under identical market paths, joint size-and-leverage optimisation, ruin probability, rejection gate for leverage without out-of-sample risk-adjusted evidence. Live leveraged execution remains disabled until backtesting, paper trading, broker verification (Phase 7: Puerto Rico eligibility, minimum collateral, order sizes, official API) and explicit user approval.

## Future (documented only, NOT implemented): website visual redesign
Inspired by the Kestrel dashboard reference: premium dark glassmorphism. Translucent dark panels, frosted-glass (backdrop blur) effects, subtle ambient lighting/gradients, elegant typography, minimalist sidebar navigation, restrained borders, integrated financial charts. Preserve the existing TradingView-style trading terminal (Lightweight Charts), the Trade Tracker, and all current functionality; this is a skin and layout refresh only, to be done after the 7-day paper experiments conclude.
