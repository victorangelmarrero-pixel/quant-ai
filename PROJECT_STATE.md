# Project state
**Phase 3: Strategy engine + anomaly scanner v1: complete, awaiting user approval for Phase 4.**
Commits: Phase 1 `5f6bb95`, Phase 2 `de76c1b`, Phase 3 (see `git log`).

## Done in Phase 3
- `indicators.py` (causal, vectorized), `strategies/` (trend, mean reversion, momentum, MTF), `anomaly/` (9 detectors,
  quality gate, justification, 5 honest "unavailable" detectors), `scanner/` (config, state, ranking, scan, CLI).
- Watchlist now 5m/1h/1d. Small real datasets cached (gitignored `data/`, ~1.5 MB). Real-data fixtures in `tests/fixtures/cache` (144 KB).
- Tests: 137 deterministic passed, 2 live smoke passed (`pytest -m live`). Ruff clean. No Codex used (reserved for Phase 4 start).
- Real-data scan findings fixed during the phase: age counted in wall-clock bars (now market-time); early-close volume baseline false positive (now rejected); MACD-histogram momentum design flaw (now MACD line); `expected_bar_starts` microsecond rounding bug; flash-crash "bad print" logic unreachable (now explicit wick path).

## Known limitations / methodological concerns
- No multiple-testing control, significance calibration or out-of-sample validation yet: ~9 detectors x 18 series per scan will produce chance hits. Robust z of heavy-tailed returns is not a p-value. (Phase 4)
- Correlation/relative-strength z use overlapping windows (overstated significance).
- Strategy/detector parameters, stops/targets, ranking weights and cost assumptions (3/5/60 bps) are untuned guesses; costs are assumed, not measured (no quote data).
- No news/earnings data: moves cannot be attributed; every price event carries that caveat.
- Corporate actions only from the Yahoo daily series; same-day intraday ex-dividend/split events are invisible until the daily bar completes.
- Yahoo drops trailing bars sometimes; Kraken 5m history ~2.5 days; crypto volume seasonality not modelled; other special sessions (e.g. pre-holiday) not modelled beyond early closes.
- Scanner "incremental" = unchanged series skipped via cache; indicators recomputed on bounded windows; cross-series always recomputed.
- Single process, one-shot; no background monitor, no local alert delivery yet (registry only).

## Next
Phase 4 start: targeted Codex audit (calendar logic, restatement logic, signal timing, look-ahead), then backtesting lab,
walk-forward, Monte Carlo, FDR/multiple-testing control for detectors, benchmark comparison.
