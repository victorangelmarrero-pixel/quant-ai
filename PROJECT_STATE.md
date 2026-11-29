# Project state
**Phase 2: Market data: complete, awaiting user approval for Phase 3.**

## Done
- Phase 1 committed (`5f6bb95`). Phase 2 adds `src/quant_ai/data/` (see ARCHITECTURE.md), `config/watchlist.toml`
  (SPY, QQQ, NVDA, AAPL, BTC/USD, ETH/USD; 5m + 1d), `DataConfig`, CLI, and DATA_SOURCES.md (semantics, limits, corporate actions).
- Deps added: duckdb 2.0.1, pyarrow 26.0.1, yfinance 1.7.0, ccxt 4.5.94 (all in `.venv`, listed in pyproject).
- Tests: 42 deterministic passed; 2 live smoke tests passed (`pytest -m live`: Yahoo SPY 1d+5m, Kraken BTC/USD 1h). Ruff clean.
- CLI run on full watchlist worked; second run served from cache (no network).
- Added requirement (anomaly engine) documented in ARCHITECTURE/ROADMAP/DATA_SOURCES; not implemented.

## Known issues / limits
- Kraken keeps only the latest 720 candles per timeframe; shortfall is reported (`history_shortfall`). 5m crypto history ~2.5 days.
- Yahoo is unofficial; observed missing last two 5m bars on an early-close day. Trailing gaps within the stale tolerance are not flagged.
- Pre/post-market, delistings, symbol changes, 4h equities: not supported. Ad-hoc market closures only caught via `unexpected_bars` (one hardcoded: 2025-01-09).
- yfinance emits a pandas deprecation warning (upstream); harmless.
- Rate limits are per process (no cross-process coordination). Single-writer assumption for DuckDB/Parquet.
- Codex not used (no critical issue); REVIEW_LOG empty. Recommended Codex review before Phase 4: `calendar.py`, restatement logic in `service.py`.

## Next
Phase 3: indicators (pure pandas/numpy), baseline strategies (trend, mean reversion, momentum), scanner. Needs no new heavy deps; decide TA-Lib (likely skip).
