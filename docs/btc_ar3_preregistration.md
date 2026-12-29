# BTC/USD 12-hour AR(3) long/short (video strategy): pre-registration

Written 2026-12-02 (UTC) before any code for this rule was written or run. Source idea: a
tutorial video supplied by the user (linear autoregressive model on 12h BTC log returns with
three lags, sign of the forecast sets direction, fixed-time entry and exit, taker fees). Nothing
below may be changed after results are seen. Failures are reported as-is.

## Hypothesis H-AR3-LS

A linear model of the next 12-hour log return on the three previous 12-hour log returns,
fitted once on the train window, has enough directional edge that trading its sign every
12 hours (long if forecast > 0, short if forecast < 0) is profitable after modeled derivative
costs and beats buy-and-hold on net P&L / max drawdown, in both validation and historical test.

## Data and windows

Same snapshot, SHA-256 and windows as `docs/btc_12h_preregistration.md`
(`ae0b0c7c0f67a1a98122f02d47cc23b122bb4fa613617aea6931c440a00d91a9`). Train
2015-07-08 09:00 to 2022-05-10 05:00 (fit only), validation 2022-05-10 05:00 to
2024-08-19 08:00, historical test 2024-08-19 08:00 to 2026-11-29 21:00 (already viewed,
retrospective only). Future holdout from 2026-11-29 21:00 is reserved: not loaded, scored or
downloaded. The video's "newest 25% as test" split is replaced by these fixed windows so the
holdout stays untouched and the comparison matches earlier studies.

## 12-hour bars

Non-overlapping bars anchored at 00:00 and 12:00 UTC, built from the hourly snapshot. A
12h bar exists only if all 12 hourly bars are present: open = first hourly open, close = last
hourly close. Log return r_k = ln(close_k / open_k). (Close-to-open gaps are not part of r_k.)

## Model

Features for bar k: r_{k-1}, r_{k-2}, r_{k-3}; all three bars must exist and be consecutive.
Target r_k. Plain OLS with intercept, no scaling, fitted once on all train rows whose bar k
ends inside train. No refitting, no regularization. Forecast f_k uses only bars that closed
before bar k opens. Coefficients are logged.

## Trading rule and variants

At the open of each eligible bar k: position for exactly that bar, entering at its open and
exiting at its close (fixed time, no stops). Fixed $15 notional per trade, no compounding,
1x leverage, one position at a time. Windows start flat; a trade belongs to a window only if
its entry and exit are inside it. If f_k == 0 or the bar/lags are missing: no trade (logged).

| Variant | Direction | Cost scenario | Role |
|---|---|---|---|
| `ar3_long_short_futures` | long if f>0, short if f<0 | Derivative | **Primary (gated)** |
| `ar3_long_only_futures` | long if f>0, else cash | Derivative | Informational |
| `ar3_long_only_robinhood` | long if f>0, else cash | Robinhood spot | Informational (the only one executable on Robinhood) |

## Costs (per side, on raw executed notional)

- **Robinhood spot** (as in prior studies): 95 bps half-spread + 15 bps slippage, $0 commission.
  Shorting is not available on Robinhood spot, so no short variant uses this scenario.
- **Derivative (assumption, UNVERIFIED for any specific US-accessible venue)**: 5 bps taker fee
  + 5 bps slippage per side (20 bps round trip), plus a funding charge of 1.5 bps of entry
  notional per 12h trade, charged as a cost for both long and short (conservative; real
  funding can be paid or received). No margin interest, liquidation not reachable at 1x.
- Long P&L gross = 15(exit/entry - 1); short gross = 15(1 - exit/entry).

## Benchmarks

Cash ($0) and buy-and-hold: $15 long from the first eligible bar open in the window to the last
eligible bar close, charged once with the same scenario's costs (derivative benchmark for the
primary; funding charged per 12h held for the derivative benchmark).

## Success criteria (primary variant, BOTH validation and historical test)

1. At least 30 trades.
2. Net P&L > $0.
3. Max drawdown <= $15 (USD from running peak of cumulative net P&L from $0, marked at each
   trade close; intra-bar marks are not available at 12h granularity).
4. Net P&L / max drawdown > buy-and-hold's (if buy-and-hold net <= 0, requires ratio > 0).

Also reported for every variant/window: trades, longs, shorts, directional hit rate, gross,
costs, net, max drawdown, cost as % of |gross|, and the train window (in-sample, informational).
A pass would only justify holdout evaluation and isolated paper trading on a verified
instrument. Leverage is not tested here: at fixed size it scales P&L and drawdown together
and cannot create edge.
