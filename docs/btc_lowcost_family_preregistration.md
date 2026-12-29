# BTC/USD low-cost exchange family: pre-registration

Written 2026-12-02 (UTC) before any code for these variants was written or run. The user asked
to keep crypto but assume an average-fee exchange instead of Robinhood, to add a buffer band to
the 200-day trend rule, and to trade predictions only when they exceed costs. Four variants are
tested together as one family; all four results are reported, and with four tries a single
pass is weak evidence. Nothing below may be changed after results are seen.

## Data, windows, holdout

Same snapshot (SHA-256 `ae0b0c7c0f67a1a98122f02d47cc23b122bb4fa613617aea6931c440a00d91a9`)
and windows as `docs/btc_12h_preregistration.md`: train (fit/informational), validation,
historical test (already viewed; retrospective). The future holdout from 2026-11-29 21:00 UTC
is not loaded, scored or downloaded.

## Instrument and costs ("average exchange", ASSUMPTION, not a verified venue)

Spot BTC/USD, long-only, $15 fixed notional per entry, no compounding, no leverage, at most one
position per variant. Per side on raw executed notional: 25 bps taker fee + 5 bps slippage,
no spread charge, $0 fixed commission: 60 bps round trip (r = exit/entry: fee = 15(1+r)(0.0025),
slippage = 15(1+r)(0.0005)). This matches the repository's existing 60 bps crypto round-trip
ranking assumption and sits between low-tier taker fees of common US exchanges. Not verified for
any account.

## Variants

1. **trend200** - exactly `docs/btc_trend_preregistration.md` (daily close at the 23:00 UTC bar,
   SMA of 200 complete daily closes, decide at daily close, execute at next-day 00:00 open with
   the 6-hour skip rule, forced close at window end), only the cost model changes.
2. **trend200_band5** - same as trend200, but with hysteresis: from CASH enter only if
   close > 1.05 x SMA200; from LONG exit only if close < 0.95 x SMA200; otherwise keep state.
3. **momentum12h_hurdle** - the 12h simple momentum rule of `docs/btc_12h_preregistration.md`
   (forecast = trailing 12h log close-to-close return, decided at each eligible hourly close,
   enter at t+1h open, exit at t+13h open, overlap blocked), but the long signal requires
   expm1(forecast) > 0.0060 (the 60 bps round trip) instead of 220 bps.
4. **ar3_hurdle** - the AR(3) model of `docs/btc_ar3_preregistration.md` (12h bars anchored at
   00:00/12:00 UTC, OLS with intercept on three lagged 12h log returns, fitted once on train,
   same coefficients), long-only: go long for bar k only if expm1(f_k) > 0.0060, else cash.

## Benchmarks

Cash ($0) and buy-and-hold BTC: $15 long from the first hourly open on/after each window's start
to the last hourly open inside the window, same 60 bps costs, drawdown marked hourly.

## Drawdown

USD from running peak of cumulative net P&L starting at $0, marking any open position at every
hourly open as a hypothetical liquidation with the same costs (for 12h-bar variants too).

## Success criteria (per variant, BOTH validation and historical test)

1. Minimum activity: >= 3 trades (variants 1-2), >= 30 trades (variants 3-4).
2. Net P&L > $0.
3. Max drawdown <= $15.
4. Net P&L / max drawdown > buy-and-hold's in the same window (if buy-and-hold net <= 0,
   requires ratio > 0).

Report per variant and window: trades, gross, fees, slippage, net, cost % of |gross|, max
drawdown, net/drawdown, exposure, trades per year, and the reason counts for cash decisions.
A pass would only justify holdout evaluation and isolated paper trading after the fee schedule
of a real venue is verified.
