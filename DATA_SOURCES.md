# Data sources and data semantics (Phase 2)

All sources are free, public, keyless. No paid API, brokerage credential or account is used.

## Conventions
- **Timestamps:** UTC, tz-aware, microsecond precision. `ts` is the bar **start**; a bar is stored only once it has fully closed (forming bars are dropped).
- **Sessions:** US equities/ETFs use the NYSE regular session 09:30-16:00 America/New_York (13:00 on early-close days), via `zoneinfo`, so DST is handled (09:30 ET = 13:30 UTC in summer, 14:30 UTC in winter). Pre/post-market is not modelled or stored. The NYSE calendar supports local session dates from 2022-01-01. Earlier dates raise a calendar error, which validation and ingestion report as `unsupported_calendar`. Crypto is 24/7 on a UTC grid. The 08:30 ET economic-release window is pre-open and therefore outside equity bar data; it will be handled by the event/news layer.
- **Daily equity bars:** `ts` = session open instant (UTC). Daily crypto bars: 00:00 UTC.
- **Data class** (stored per row, `historical` re-derived on read for bars more than 24h past their actual market close): `historical`, `delayed` (recent Yahoo bars: no real-time guarantee), `realtime` (recent bars from a venue's public feed), `simulated` (reserved; never produced by providers).
- **Never fabricated:** gaps are reported (`missing_bars`), never interpolated or forward-filled. Ingestion quarantines invalid rows and counts them in `rejected_rows`. Prices and volume must be finite, prices positive, volume nonnegative, and high and low must bracket the open and close. Timestamps must be non-null, UTC-aware, and on the applicable market grid.
- **Validation.** `empty`, `schema`, `invalid_ts`, `duplicate_ts`, `not_sorted`, `future_ts`, `forming_bar`, `bad_rows`, `unexpected_bars` (closed-day or off-grid starts), and `unsupported_calendar` are errors. `missing_bars` counts interior gaps. `trailing_missing_bars` counts missing completed bars after the last observation through the cutoff, including within tolerance. `stale` applies when that count exceeds `stale_tolerance_bars`.
- **Caching.** Parquet lives at `data/ohlcv/<venue>/<symbol>/<timeframe>.parquet`. Each venue and symbol directory uses `id-` followed by hex-encoded UTF-8. A canonical `BASE/QUOTE` symbol is encoded as one component. Absolute paths, traversal components, and path separators outside that notation are rejected. DuckDB holds the fetch log and per-series action observations. MarketStore analytics use a read-only connection.
- **Writes.** The newest `ingested_at` wins for each `ts`. Equal ingest times prefer the later input row, with incoming rows following stored rows. Parquet writes use unique staging files in the destination directory and atomic replacement. Run one writer process per data directory. The store keeps one revision per timestamp.
- **Reliability:** per-provider minimum request interval, at most `max_attempts` tries with exponential backoff for transient errors only; failures leave the cache untouched and are logged as `error`.

## Adjusted vs unadjusted prices; corporate actions
- Stored `open/high/low/close` for Yahoo = **split-adjusted as of fetch date, not dividend-adjusted** (`auto_adjust=False`). Yahoo's `Adj Close` is deliberately **not stored**: it is restated after every dividend and would silently go stale in an incremental cache.
- Daily rows carry `dividend` (cash per share) and `split_ratio` (e.g. 4.0 for 4:1); empty means none reported. Total-return/adjusted series are computed locally and deterministically from these columns in the research phase.
- **Restatements.** Incremental updates re-fetch the last `overlap_bars` completed observations. A price revision beyond `restatement_tolerance` (1e-4) or a changed action triggers a refetch covering the full cached span. Equity intraday updates also check the provider's completed daily action feed and record the actions reconciled for each timeframe. A replacement must cover all cached and newly observed timestamps, agree with the triggering fetch, and pass completeness, integrity, and freshness checks. An unverified replacement produces an error and preserves the previous snapshot.
- Intraday equity bars carry null dividend and split fields. Scan-time action attribution uses cached daily bars once those bars have closed. Backtests use the current watchlist. Historical universe membership, delistings, and symbol changes are unavailable.

## Providers
### Yahoo Finance (`yahoo`, via `yfinance`), equities and ETFs
- Unofficial; terms limit use to personal/non-commercial and prohibit redistribution; no SLA, can throttle or change without notice.
- Timeframes: 1m (~7 days), 5m and 15m (~60 days), 1h (~730 days), 1d (full history). **4h not supported** (not resampled: sessions do not align).
- Recent bars labelled `delayed`. Observed: on 2026-11-27 (early-close day) the last two 5m bars (12:50, 12:55 ET) were absent from the feed; validation reports those bars as a trailing gap even within freshness tolerance.
- No bid/ask, order book, funding, open interest; fundamentals/earnings/news come later.

### CCXT public market data (`ccxt:kraken` default), crypto
- Public endpoints only (no keys, no trading). CCXT supports many exchanges; Kraken chosen as a USD-quoted, keyless venue. Availability can vary by jurisdiction; Kraken public data was reachable in testing. Other venues are a one-line change (`ccxt:<exchange>`).
- Timeframes: 1m, 5m, 15m, 1h, 4h, 1d. **History limit:** Kraken returns only the latest 720 candles per timeframe (1m ~12h, 5m ~2.5d, 15m ~7.5d, 1h 30d, 4h 120d, 1d ~720d). Requests beyond that are reported as `history_shortfall`. Deeper history needs another source (e.g. exchange bulk files; CoinAPI optional, paid, not used).
- Recent bars labelled `realtime`. Venue prices are venue-specific (BTC/USD on Kraken is not "the" price); the venue is stored with every row to allow cross-venue comparison later.

## Not yet collected (needed by later phases, incl. the anomaly engine)
Bid/ask quotes, order-book snapshots, funding rates, open interest/basis, multi-venue prices, news and earnings timestamps, economic calendar, fundamentals. Each will record venue, data class and ingest time like OHLCV.


## Backtest interpretation

Coverage is the most recent cached revision, filtered on bar end at the chosen cutoff.
The cache holds no archival point-in-time vintages. The universe contains today's
watchlist symbols and is survivorship-biased. Yahoo's split-restated history is already
on one share-price scale, so the simulator applies no additional split share adjustment.
A later provider restatement can still change old replay inputs, and a split cannot be
reconstructed on the original share scale from the current cache. Simulated dividend
entitlement is the quantity held before the ex-session open. The ledger credits the cash
when the daily record closes, using the ex-date as a proxy for payment date. An intraday
exit before the dividend becomes observable keeps its original trade record. The later
dividend is recorded as a separate cash credit and enters portfolio returns.
