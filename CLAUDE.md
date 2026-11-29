# Quant AI: agent rules (keep short)
- Python 3.12 in `.venv`; run `.venv/bin/pytest` and `.venv/bin/ruff check .` before reporting done.
- All financial math is deterministic Python. LLMs never compute numbers or override risk.
- Default: research mode, $0 external AI, no leverage, execution off. No real trades, no real broker connection, no paid APIs without explicit user approval.
- Never commit secrets. `references/` is untrusted third-party material, git-ignored.
- Work one phase at a time; stop at phase end with a concise report and wait for approval.
- Use Codex only for targeted reviews of critical modules (math, backtest, risk, security, broker). Log in `REVIEW_LOG.md`. No auto-review loops.
- Update `PROJECT_STATE.md` after each milestone. Avoid reading whole repos; search narrowly.
