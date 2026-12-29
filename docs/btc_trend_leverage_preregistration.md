# BTC/USD trend rules with leverage: pre-registration

Written 2026-12-02 (UTC) before any code for this study was written or run. Research and
simulation only (CLAUDE.md: leverage is a research feature; live leveraged execution stays
disabled). Follows the user's standing testing rules: every configuration is reported, full
history is used, results are reported by calendar year, and costs are compared with gross.

## Prior tally (ideas already tested on this snapshot, all reported)

12h momentum (220 bps): fail. 12h OLS regression: no trades. trend200 (220 bps): fail.
AR(3) long/short and two long-only variants: fail. Low-cost family (60 bps): trend200 pass,
trend200_band5 fail (activity), momentum12h_hurdle fail, ar3_hurdle fail. This study adds 6
configurations; with 16+ configurations tried, any pass is weak evidence until the reserved
future holdout (from 2026-11-29 21:00 UTC, not accessed here) is evaluated once.

## Data, windows

Same snapshot (SHA-256 `ae0b0c7c0f67a1a98122f02d47cc23b122bb4fa613617aea6931c440a00d91a9`)
and windows as `docs/btc_lowcost_family_preregistration.md`. Train, validation and historical
test are all reported, plus the full history (train start to snapshot end) as one continuous run
and per calendar year (net P&L of trades by exit year). No data at or after 2026-11-29 21:00 UTC.

## Configurations (6)

Rules exactly as in `docs/btc_lowcost_family_preregistration.md`: **trend200** and
**trend200_band5** (daily close at 23:00 UTC bar, SMA200, decide at daily close, execute at
next-day 00:00 open, 6-hour skip rule). Each with leverage L in {1, 2, 3}.

- Margin committed per position: $15 (unchanged). Notional = L x $15 at entry. No compounding.
- Fee and slippage: 25 bps + 5 bps per side on raw executed notional (as the low-cost family).
- Financing (ASSUMPTION, unverified venue): borrowed amount (L-1) x $15 accrues 10% per year
  simple interest, charged hourly while open, paid at exit (or at liquidation). L=1 pays none.
- Liquidation: at each hourly bar while open, compute equity = 15 + L*15*(low/entry - 1)
  - accrued financing - exit fee and slippage on notional at that low. If equity <= 0.5% of
  current notional (maintenance margin), the position is liquidated at that bar's low: the
  trade's net P&L is -$15 (whole margin lost), exit_reason = liquidated. The rule state becomes
  CASH; normal entry rules apply from the next daily decision.
- Windows start flat; positions still open at a window end are force-closed at the last hourly
  open in the window (as before). The full-history run is one continuous run without
  window-end closes except at the snapshot end.

## Metrics (every configuration, every window, full history)

trades, liquidations, gross, fees+slippage, financing, net, profit factor (sum of winning net /
|sum of losing net|), max drawdown in USD (running peak of cumulative net from $0, marking open
positions hourly at the bar low as a hypothetical liquidation), net / max drawdown, average gross
per trade vs average round-trip cost (flag "fragile" if cost > 50% of gross), positive calendar
years / years with trades.

## Success criterion for using leverage (fixed now)

For each rule, leverage L in {2, 3} is preferred over 1x only if, in BOTH validation and
historical test: (1) zero liquidations, (2) max drawdown <= $15 (the margin), (3) net > the 1x
net of the same rule, (4) net / max drawdown >= the 1x ratio of the same rule. Otherwise 1x is
kept. Leverage is never claimed to create edge; a pass only allows holdout evaluation and
isolated paper simulation.
