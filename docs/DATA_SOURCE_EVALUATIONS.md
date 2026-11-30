# Optional data source evaluations (2026-11-30)

Neither source is a launch dependency. Neither is wired into the paper workers.

## Defeat Beta API (defeatbeta-api 0.0.63, Apache-2.0)
Method: installed in an isolated venv (scratchpad, not the project venv), read-only queries, no credentials.
- Source: a Hugging Face dataset literally named `defeatbeta/yahoo-finance-data`. **It is NOT independent of Yahoo Finance.** It is a Yahoo-derived, periodically refreshed parquet mirror queried through DuckDB.
- Price check: SPY daily history 1996-01-24 to 2026-11-27 (7,762 rows). Last three sessions match our Yahoo snapshot (`yahoo-20261129T223957Z`) to the cent on OHLC and exactly on volume (e.g. 2026-11-27 close 728.32). Agreement is expected, not a validation: same upstream.
- Coverage: daily bars only (no intraday), dividends (SPY 124 rows, latest 2026-09-18), splits (none for SPY), company info, quarterly/annual statements, earnings-call transcripts, news objects. Refresh is periodic (data update stamp 2026-11-30T04:51Z).
- Uses: fundamentals and event-driven research ideas, earnings transcripts as text for the local intelligence layer. Required safeguards before any use: point-in-time handling (statement `report_date` is not necessarily the public filing/availability date; use filing-date + lag), survivorship (delisted names unverified), no intraday.
- Verdict: useful as a free research supplement for daily/fundamental work; keep out of execution and out of the forward paper path. Fundamental/event-driven strategies remain unbuilt, so they are listed as NOT started in the traceability matrix.

## Robin Stocks (jmfernandes/robin_stocks)
- Unofficial wrapper over reverse-engineered, undocumented Robinhood endpoints. Requires account username/password + MFA, which this project must not hold; it also includes order-placement functions, which are forbidden here. Robinhood changes private endpoints without notice and unofficial automated access can conflict with account terms.
- Decision: NOT installed, NOT run, no credentials supplied. Equity and options quotes from Robinhood therefore stay unavailable; the official Robinhood Crypto API (already read-only, GET allowlist) remains the only Robinhood integration. Equity quotes use Yahoo (unofficial, indicative) with ASSUMED fills.
- Revisit only if an official Robinhood equities API with read-only scopes appears.
