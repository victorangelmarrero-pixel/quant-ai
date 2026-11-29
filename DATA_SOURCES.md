# Data sources and data semantics (Phase 2)

All sources are free, public, keyless. No paid API, brokerage credential or account is used.

## Conventions
- **Timestamps:** UTC, tz-aware, microsecond precision. `ts` is the bar **start**; a bar is stored only once it has fully closed (forming bars are dropped).
- **Sessions:** US equities/ETFs use the NYSE regular session 09:30-16:00 America/New_York (13:00 on early-close days), via `zoneinfo`, so DST is handled (09:30 ET = 13:30 UTC in summer, 14:30 UTC in winter). Pre/post-market is not modelled or stored. Crypto is 24/7 on a UTC grid. The 08:30 ET economic-release window is pre-open and therefore outside equity bar data; it will be handled by the event/news layer.
- **Daily equity bars:** `ts` = session open instant (UTC). Daily crypto bars: 00:00 UTC.
- **Data class** (stored per row, `historical` re-derived on read for bars older than 24h): `historical`, `delayed` (recent Yahoo bars: no real-time guarantee), `realtime` (recent bars from a venue's public feed), `simulated` (reserved; never produced by providers).
- **Never fabricated:** gaps are reported (`missing_bars`), never interpolated or forward-filled. Rows failing integrity checks (non-positive/NaN price, high<low, high/low not bracketing open/close, negative volume) are quarantined (counted in `rejected_rows`), not stored.
- **Validation report codes:** `empty`, `schema`, `duplicate_ts`, `not_sorted`, `future_ts`, `bad_rows` (errors); `missing_bars`, `unexpected_bars` (bars on closed days/off-grid), `stale` (last bar older than `stale_tolerance_bars` behind the latest completed bar, calendar-aware) (warnings).
- **Caching:** Parquet per (provider, symbol, timeframe) under `data/ohlcv/`; DuckDB `data/quant.duckdb` holds the fetch log. Updates are incremental (resume from last bar, re-fetching `overlap_bars`), skipped within the per-timeframe refresh interval (`DataConfig.refresh_seconds`), deduplicated by `ts`, written atomically.
- **Reliability:** per-provider minimum request interval, at most `max_attempts` tries with exponential backoff for transient errors only; failures leave the cache untouched and are logged as `error`.

## Adjusted vs unadjusted prices; corporate actions
- Stored `open/high/low/close` for Yahoo = **split-adjusted as of fetch date, not dividend-adjusted** (`auto_adjust=False`). Yahoo's `Adj Close` is deliberately **not stored**: it is restated after every dividend and would silently go stale in an incremental cache.
- Daily rows carry `dividend` (cash per share) and `split_ratio` (e.g. 4.0 for 4:1); empty means none reported. Total-return/adjusted series are computed locally and deterministically from these columns in the research phase.
- **Split handling:** completed bars should never change. On each incremental fetch the overlapping bars are compared to the cache; a close differing by more than `restatement_tolerance` (1e-4) marks the series *restated* and the full window is re-downloaded and replaced.
- Intraday bars carry no dividend/split columns (null). Delistings and symbol changes are **not** handled (survivorship bias risk, to be addressed in Phase 4).

## Providers
### Yahoo Finance (`yahoo`, via `yfinance`), equities and ETFs
- Unofficial; terms limit use to personal/non-commercial and prohibit redistribution; no SLA, can throttle or change without notice.
- Timeframes: 1m (~7 days), 5m and 15m (~60 days), 1h (~730 days), 1d (full history). **4h not supported** (not resampled: sessions do not align).
- Recent bars labelled `delayed`. Observed: on 2026-11-27 (early-close day) the last two 5m bars (12:50, 12:55 ET) were absent from the feed; validation cannot see trailing gaps within the stale tolerance, so treat the final bars as provisional.
- No bid/ask, order book, funding, open interest; fundamentals/earnings/news come later.

### CCXT public market data (`ccxt:kraken` default), crypto
- Public endpoints only (no keys, no trading). CCXT supports many exchanges; Kraken chosen as a USD-quoted, keyless venue. Availability can vary by jurisdiction; Kraken public data was reachable in testing. Other venues are a one-line change (`ccxt:<exchange>`).
- Timeframes: 1m, 5m, 15m, 1h, 4h, 1d. **History limit:** Kraken returns only the latest 720 candles per timeframe (1m ~12h, 5m ~2.5d, 15m ~7.5d, 1h 30d, 4h 120d, 1d ~720d). Requests beyond that are reported as `history_shortfall`. Deeper history needs another source (e.g. exchange bulk files; CoinAPI optional, paid, not used).
- Recent bars labelled `realtime`. Venue prices are venue-specific (BTC/USD on Kraken is not "the" price); the venue is stored with every row to allow cross-venue comparison later.

## Not yet collected (needed by later phases, incl. the anomaly engine)
Bid/ask quotes, order-book snapshots, funding rates, open interest/basis, multi-venue prices, news and earnings timestamps, economic calendar, fundamentals. Each will record venue, data class and ingest time like OHLCV.
