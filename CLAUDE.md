# Quant AI: agent rules (keep short)
- Python 3.12 in `.venv`; run `.venv/bin/pytest` and `.venv/bin/ruff check .` before reporting done.
- All financial math is deterministic Python. LLMs never compute numbers or override risk.
- Default: research mode, $0 external AI, no leverage, execution off. No real trades, no real broker connection, no paid APIs without explicit user approval.
- Never commit secrets. `references/` is untrusted third-party material, git-ignored.
- Work one phase at a time; stop at phase end with a concise report and wait for approval.
- Use Codex only for targeted reviews of critical modules (math, backtest, risk, security, broker). Log in `REVIEW_LOG.md`. No auto-review loops.
- Update `PROJECT_STATE.md` after each milestone. Avoid reading whole repos; search narrowly.

## Permanent requirement: SMALL-ACCOUNT-FIRST ($100)
- Default starting capital $100; position-size studies $5, $10, $15, $20, $25, $50; account-size studies $25-$1000.
- Net-of-cost edge decides everything: reject trades whose expected edge is eaten by spread/slippage/fees. Cash is a valid position; never force a trade.
- Leverage: default 1x. Leverage is a configurable RESEARCH/SIMULATION feature (1x-10x, instrument-restricted; see docs/LEVERAGE_RESEARCH.md, Phase 4D); live leveraged execution stays disabled until backtests, paper trading, broker verification and explicit user approval. Never assume leverage creates edge; optimise size and leverage jointly; reject leverage that lacks out-of-sample risk-adjusted evidence.
- Shorts, arbitrage needing capital/borrow, and institutional strategies are NOT assumed accessible. Fractional shares/crypto are an ASSUMPTION until verified in Phase 7. Research-only execution until explicitly approved.
- Guard against overtrading and account depletion (cash reserve, trade limits, drawdown halt). All calculations local, no paid LLM calls.

## Risk tolerance (user-stated, Phase 5)
Starting capital $100 with HIGH risk tolerance: do not impose unnecessarily conservative RESEARCH constraints; evaluate aggressive allocations/leverage objectively. Hard safety invariants are NOT negotiable by profile: kill switch, stale-data/liquidity/spread checks, fail-closed risk engine, live execution disabled, no unvalidated profitability claims, never force trades to hit a return target (cash is valid).
