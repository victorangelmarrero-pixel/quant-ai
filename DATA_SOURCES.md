# Data sources and data semantics (Phase 2)

All sources are free, public, keyless. No paid API, brokerage credential or account is used.

## Conventions
- **Timestamps:** UTC, tz-aware, microsecond precision. `ts` is the bar **start**; a bar is stored only once it has fully closed (forming bars are dropped).
- **Sessions:** US equities/ETFs use the NYSE regular session 09:30-16:00 America/New_York (13:00 on early-close days), via `zoneinfo`, so DST is handled (09:30 ET = 13:30 UTC in summer, 14:30 UTC in winter). Pre/post-market is not modelled or stored. The NYSE calendar supports local session dates from 2000-01-01. Earlier dates raise a calendar error, which validation and ingestion report as `unsupported_calendar`. Crypto is 24/7 on a UTC grid. The 08:30 ET economic-release window is pre-open and therefore outside equity bar data; it will be handled by the event/news layer.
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

Coverage uses the most recent cached revision. The replay admits opens strictly before
the cutoff and closes through it. The cache has no archived point-in-time vintages and
uses the current watchlist. The engine requires an explicit versioned price basis.
For split-adjusted inputs, whole-share sizing uses split metadata from the same fetch
basis to translate contemporaneous units into stored units. A snapshot truncated in time
must retain its basis metadata. Raw input containing a recorded split in the replay is
rejected. Later provider revisions can change the available vintage and historical values.

Dividend entitlement uses shares held before the ex-session open. The completed daily
action record recognizes a receivable and attributes it to the associated trade, including
a trade closed earlier that session. Cash becomes available only at the supplied payable
timestamp, after the action is known. The cache omits payable timestamps, so its dividend
credits remain receivables. The daily action source provides ex-date amounts on the
corresponding cached share-price basis.

Leverage scenarios use cached underlying OHLCV. They lack broker marks, historical funding,
borrow schedules, verified fee and margin schedules, leveraged-instrument quotes and
historical coverage of delisted symbols. Perpetual and margin rules are hypothetical.
Daily-reset ETF paths are derived from underlying prices.


## Historical bulk acquisition

The calendar includes the September 11–14, 2001 closures, the June 11, 2004
Reagan and January 2, 2007 Ford days of mourning, the October 29–30, 2012
Hurricane Sandy closures, and the December 5, 2018 Bush and January 9, 2025
Carter days of mourning. Juneteenth begins in 2022 and Saturday New Year's Day
does not close the preceding Friday. Early-close rules before 2010 are
approximate. Discrepancies appear as `missing_bars` or
`calendar_session_mismatch` warnings. Off-calendar bars still fail integrity
validation.

Tier 0 uses Yahoo for daily history from 2000 and clamps intraday backfills
to 700 days of 1h, 55 days of 5m and 25 days of 1m. Each 1m request covers
at most seven calendar days. The intraday limits use the current run clock,
including on resume. IPO dates, data depth and provider availability can
shorten the observed span. Yahoo is unofficial and subject
to its personal-use terms.

Tier 1 uses the [Coinbase Exchange public candles API](https://docs.cdp.coinbase.com/exchange/reference/exchangerestapi_getproductcandles)
for USD spot pairs. Direct provider access supports 1m, 5m, 15m, 1h, 6h and 1d.
Requests have at most 300 buckets. The backfill walks backward over 1d and 1h
until two consecutive empty windows or the requested floor. The default
5m window is three years and the default 1m window is 90 days. A gap remains
missing and forming candles are dropped. Coinbase OHLCV is venue-specific.
Review Coinbase's terms before redistribution.

```sh
.venv/bin/python -m quant_ai.data acquire --universe config/universe.toml --tier all --budget-gb 2 --max-requests 40000 --dry-run
.venv/bin/python -m quant_ai.data acquire --universe config/universe.toml --tier all --budget-gb 2 --max-requests 40000 --resume
.venv/bin/python -m quant_ai.data coverage
```

Dry-run counts are calendar-based estimates and exclude retries and temporary
rewrites. Coinbase retries count toward the cap. For Yahoo, a request is a
`yfinance` history invocation and the library manages its own auxiliary HTTP.
Each successful segment is validated and merged into the Parquet series before
an atomic manifest cursor update. A series-level failure is recorded in the
manifest and the final JSON reports `partial` after processing the other
series. Repeated throttling, request exhaustion and disk limits stop the run.
`--resume` retries failed series, keeps the original upper bounds, and skips
completed series. Launch a fresh run to extend a completed series. The default hard stop is 1.6 GB, including existing files
and simultaneous temporary Parquet and manifest files. The manifest records
coverage, validation warnings, gaps, retrieval timestamps and request counts.
A segment containing a detected Yahoo restatement pauses acquisition for
reconciliation.

Alpaca IEX is an optional, disabled data-only adapter outside the acquisition
tiers. See [Alpaca setup](docs/ALPACA_SETUP.md) for the approval and opt-in steps.
