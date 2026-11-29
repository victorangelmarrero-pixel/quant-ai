# Proposal: acquiring larger free historical datasets (NOT APPROVED, NOTHING DOWNLOADED)

Status: proposal only. No download, signup, API key or new provider code until you approve specific tiers below.
Date: 2026-11-29. Provider facts were checked against public documentation via web search on this date; items marked **UNVERIFIED** must be confirmed on the provider's own page before use, and several sources disagree (noted).

## 1. Why more data is the binding constraint
Current cache (free, Yahoo + Kraken): 345 daily bars per US symbol (Jul 2025 onward), 577 hourly, ~1,478 5-minute, 719 crypto bars; Kraken 5m ~2.5 days. Consequences measured in Phases 4C/4D: strategies close 0-24 trades per window (minimum 30); the best anomaly hypothesis has 18 independent events (minimum 30) across 2,250 tests; leverage optimisation ran on 10-24 trades; perpetual futures had no eligible path (no funding history). No profitability, anomaly or leverage conclusion is possible until sample sizes grow by roughly one order of magnitude (more years AND more symbols for pooled testing).

## 2. What each research question needs
| Question | Minimum data |
|---|---|
| Daily trend/mean-reversion/momentum validation | 10-25 years of daily bars for ~40 liquid ETFs and large caps (pooled), with splits/dividends |
| Anomaly detectors (daily/hourly) | same panel + 2+ years hourly; pooled events across symbols to reach >= 30 independent events |
| Day-trading / opening-range style | multi-year 5m for equities (Yahoo cannot supply: 5m limited to ~60 days) |
| Crypto strategies | multi-year hourly/5m spot from a US-accessible venue |
| Perpetual futures / funding research | funding-rate history + perp klines (and mark prices) |
| Survivorship bias | point-in-time universe incl. delisted names (not available free; see section 5) |

## 3. Provider options (free)
| Provider | Auth | Depth / granularity | Limits | Notes and risks |
|---|---|---|---|---|
| Yahoo Finance (current, `yfinance`) | none | daily: full history; 1h ~730d; 5m/15m ~60d; 1m ~7d | unofficial, throttling, no SLA | Cannot give multi-year intraday. Mitigation: start a forward-only nightly 5m/1h collector so history accumulates (about one year of 5m per year). Personal-use terms |
| Coinbase Exchange public candles | none | granularities 60/300/900/3600/21600/86400 s; max **300 candles per request** ([docs](https://docs.cdp.coinbase.com/exchange/reference/exchangerestapi_getproductcandles)) | rate limit **UNVERIFIED**; gaps where no trades | US-accessible spot venue; no funding data. History depth per product UNVERIFIED. Paging cost: 5m for 1 year = 105,120 candles = ~351 requests per pair |
| Alpaca Market Data (free plan) | **free account + API key** (brokerage-adjacent credentials) | IEX feed; docs list "7+ years" on the pricing page but older pages say 5 years / since 2016 (**conflicting**) ([docs](https://docs.alpaca.markets/docs/about-market-data-api)); latest 15 minutes not available on free | historical calls listed at 200/min | **IEX-only volume is a small share of consolidated volume: biases volume, liquidity and unusual-volume detectors.** Needs your decision because it requires an account/key (earlier rule: no brokerage credentials) |
| Binance public bulk data (`data.binance.vision`) | none (static files) | klines (1m...1d) daily/monthly zips, spot and futures; funding rates monthly from 2020-01 ([repo](https://github.com/binance/binance-public-data/), [FAQ](https://www.binance.com/en-BH/support/faq/how-to-download-historical-market-data-on-binance-5810ae42176b4770b880ce1f14932262)) | none documented; checksums provided | **Jurisdiction/terms risk: Binance.com restricts US persons (you reside in Puerto Rico); data-use terms were NOT found in my search.** Only proceed if you accept that risk after reading their terms. Only free source found with perp klines and funding history. Binance.US publishes a separate market-history page (not evaluated) |
| Tiingo (free) | free account + key | EOD history depth on free tier UNVERIFIED | 50 req/hour, 1,000/day, 1 GB/month ([docs](https://api.tiingo.com/products/iex-api)) | Could cross-check Yahoo daily and corporate actions; small symbol sets only |
| Alpha Vantage (free) | free key | `outputsize=full` and adjusted series are premium | 25 requests/day ([site](https://www.alphavantage.co/premium)) | Too restrictive for bulk use; not recommended |
| Stooq daily CSV | none | daily history for many US tickers | UNVERIFIED (terms, availability, rate limits) | Possible second source for daily cross-checks; verify before relying |
| SEC EDGAR, FRED | EDGAR needs identifying User-Agent; FRED needs a free key | filings / macro series | EDGAR fair-access limits | Fundamentals/macro, not prices; later phase |
| Kraken historical OHLCVT files | none | UNVERIFIED availability | n/a | Our API client only gets the latest 720 candles per series |

Not recommended: paid vendors (Polygon/Massive, Databento, Norgate, Sharadar, CRSP) unless you explicitly choose to pay later.

## 4. Proposed tiers, sizes and effort
Storage uses a conservative **40 bytes/row** (measured 32-48 B/row on small cached Parquet files; larger files compress better). Rows per symbol-year: equity 1d 252, 1h 1,764, 5m 19,656, 1m 98,280; crypto 1d 365, 1h 8,760, 5m 105,120, 1m 525,600.

| Tier | Content | Rows | Parquet size (upper bound) | Requests / effort | Needs |
|---|---|---|---|---|---|
| **0 (recommended first)** | Yahoo daily max history (~25y) for ~40 liquid ETFs/large caps (current watchlist + major sector/bond/commodity/volatility ETFs); Yahoo 1h 2y for the same 40; start forward-only nightly 5m collector (~31 MB/year for 40 symbols) | ~0.40M (+0.79M/yr 5m) | ~16 MB (+31 MB/yr) | ~80 requests one-off at the existing 1 request/second limit (~2 min); nightly job later | your approval only (no new provider, no keys) |
| **1** | Coinbase public candles for ~10 USD pairs: 1d 8y, 1h 5y, 5m 3y | ~3.6M | ~143 MB | ~12,000 requests (300 candles each): about 1 hour at a conservative 3 req/s (rate limit UNVERIFIED) | your approval; new provider adapter + tests |
| **2a** | Alpaca IEX 5m, ~7y, 40 symbols (volume caveat above) | ~5.5M | ~220 MB | ~550 paged requests (page size UNVERIFIED) | free account + key stored only in `.env` |
| **2b** | Binance public futures 1m klines (3y, 5 symbols) + funding history (for perp/leverage research) | ~7.9M + 16k | ~315 MB (zips ~ larger, UNVERIFIED) | ~180 monthly files per symbol-interval set | your acceptance of the jurisdiction/terms risk |
| Total if all tiers | | ~17M rows | ~0.7 GB | | |

Disk and memory are not the constraint on a 16 GB MacBook Air (0.7 GB on disk; scanner already reads tail windows). **Compute is:** the backtest engine loops over bars in Python (about 3M bars for 1m crypto is minutes per pass and multiplied across profiles/bootstraps). Recommendation: validate on daily/1h first, use 5m selectively, and vectorise or pre-filter before any 1m work.

What each tier unlocks (pooled over symbols): Tier 0 alone gives roughly 40 symbols x 25 years = ~250k daily bars, enough to test daily strategies and daily anomaly detectors at realistic event counts; Tier 1 gives the first multi-year crypto sample; Tier 2 is required only for day-trading-style 5m equity tests (2a) and perp funding/leverage research (2b).

## 5. Limitations that more free data will NOT fix
- **Survivorship bias:** free sources do not provide delisted symbols or point-in-time index membership. Mitigation: prefer broad ETFs/indices; snapshot the current symbol lists daily from now on so a point-in-time universe exists going forward; keep the label `survivorship_bias: present`.
- **Quotes/spreads/order books:** none of the free OHLCV sources supply historical bid/ask; costs stay assumptions and spread stays a proxy.
- **Funding and mark prices:** only the Binance route above (jurisdiction risk) was found; other venues' public funding history (e.g. other perp exchanges) are UNVERIFIED candidates.
- **Dividend/split basis:** Yahoo prices are split-adjusted, not dividend-adjusted; other providers may use different bases, so cross-provider merging must be avoided or reconciled explicitly.
- **Provider disagreement and revisions:** history can be restated; the existing restatement detection and bar-version precedence apply to new providers.

## 6. Safeguards for any approved download
New provider adapters implement the existing provider interface (bounded retries, rate limiter, completed bars only, UTC, validation, quarantine) with fixture-based tests; downloads are resumable and idempotent (dedupe by timestamp); a manifest records source URL, retrieval time, checksums where provided, row counts and gaps; data lives under gitignored `data/`; API keys only in `.env` (never committed, never logged); no paid API, no brokerage trading credentials, no live execution; every download is bounded by an explicit size/request budget you approve.

## 7. Decisions needed from you
1. Approve Tier 0 (Yahoo daily + 1h panel and the forward 5m collector)? Provide or approve the symbol list (default proposal: current 4 equities + ~36 liquid ETFs/large caps).
2. Approve Tier 1 (Coinbase public candles, ~10 USD pairs)? Which pairs?
3. Tier 2a (Alpaca free account/key, IEX-volume caveat): yes / no.
4. Tier 2b (Binance public data, jurisdiction/terms risk, funding history): yes / no. If no, perpetual-futures research stays impossible with current data.
5. Total size/request budget ceiling you are comfortable with (suggested: <= 1 GB disk).
