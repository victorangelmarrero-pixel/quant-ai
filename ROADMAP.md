# Roadmap
1. Foundation (done) 2. Market data (done, awaiting approval) 3. Strategy engine 4. Research (backtest, MC)
5. Risk & optimization 6. Dashboard 7. Robinhood (verify official docs; read-only first)
8. Local AI (Ollama) 9. Validation (paper, Codex reviews, security) 10. Optional assisted live (separate authorization)
Each phase ends with a report; the next starts only on user approval.

## Cross-cutting: Anomaly Detection Engine (permanent)
Phase 2: data model keeps venue + data class + freshness metadata. Phase 3: detectors (volume, z-score, volatility, correlation, spread). Phase 4: significance, FDR control, out-of-sample validation. Phase 5: cost/liquidity/capital feasibility, risk-engine gating. Phase 6: Market Opportunities dashboard + local alerts. Phase 7+: venue-specific data (order books, funding, basis) as available. Phase 9: paper-trade validation.
