# Perpetual-futures data: eligibility and free-source research (2026-11-29)

Purpose: decide where funding-rate / perp price history could come from for Phase 4D leverage research. NOTHING from these sources has been downloaded. Public data access is distinguished from trading eligibility; no geographic or contractual restriction is to be bypassed.

## Binance public data (`data.binance.vision`)
- Files: klines (spot and futures) and monthly funding-rate files from 2020-01 per [Binance's FAQ](https://www.binance.com/en-BH/support/faq/how-to-download-historical-market-data-on-binance-5810ae42176b4770b880ce1f14932262) and [binance-public-data](https://github.com/binance/binance-public-data/).
- Terms: a separate "Binance Vision Terms of Use" PDF exists ([PDF](https://data.binance.vision/Binance_Vision-Terms_of_Use.pdf)) that supplements the main Binance Terms. **I could not read it**: the PDF uses encoded fonts and the Binance terms pages are JavaScript-rendered, so the eligibility clauses (US persons, restricted locations) could not be retrieved or quoted. Puerto Rico is a US territory; whether the terms treat it as a restricted location is **UNVERIFIED**.
- Conclusion: eligibility to DOWNLOAD this public data as a Puerto Rico resident is UNRESOLVED. Do not use until you (or counsel) read the Vision terms and the main Terms and accept the result. This is a contractual question separate from trading eligibility (Binance.com trading is a different, more restrictive question and is out of scope).

## Alternatives documented as public (eligibility NOT verified for any of them)
| Source | What | Access | Gaps / risks |
|---|---|---|---|
| Kraken Futures `GET /derivatives/api/v3/historical-funding-rates?symbol=PF_BTCUSD` ([docs](https://docs.kraken.com/api-reference/historical-funding-rates/historical-funding-rates)) | funding rate + relative funding rate, ascending timestamps | documented with no security requirement | no start/end/pagination parameters, history depth unstated, no mark price; geographic availability of Kraken's derivatives venue to US/PR residents unverified; rate limit per IP unstated |
| Hyperliquid `info` endpoint, type `fundingHistory` ([ref](https://docs.chainstack.com/reference/hyperliquid-info-funding-history)) | funding history and premium per perpetual | POST, no key reported | depth reported by third parties as limited (~60 days per call, unverified); decentralised venue, own terms; mark price history not found |
| Deribit `public/get_funding_rate_history` ([docs](https://docs.deribit.com/api-reference/market-data/public-get_funding_rate_history)) | hourly funding for perpetuals | public method | Deribit restricts some jurisdictions for services (UNVERIFIED for data access) |
| OKX / Bybit | funding history | official docs not checked | UNVERIFIED |
| CoinAPI metrics | funding history across exchanges | paid key | out of budget ($0) |

Mark-price history was not found documented for any free source above; research must use funding as a scenario parameter plus last-trade candles where available.

## Recommendation
1. Phase 4D leverage simulations continue to treat funding as a scenario grid (labelled hypothetical), which needs no external data.
2. If you want real funding statistics, the least-risk path is a small, clearly bounded pull of Kraken Futures funding history (public, documented), after you confirm you are comfortable with its terms for a Puerto Rico resident; Hyperliquid is a second candidate. Both need terms review first. I will not download any until you say so.
3. Binance stays blocked until the Vision terms are read and accepted by you.
