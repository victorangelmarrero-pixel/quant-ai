# BTC/USD low-turnover trend filter: pre-registration

Written 2026-12-02 (UTC) after reproducing `scripts/compare_btc_12h.py` byte-for-byte and
before any code for this rule was written or run. Nothing below may be changed after results
are seen. A failed result is reported as-is.

## Motivation (from the 12h study evidence)

Simple momentum at a 12-hour horizon had near-zero gross edge (+$10.92 validation,
-$0.32 historical test) but paid ~$0.33 per round trip on $15 (220 bps), i.e. $102.75 and
$87.12 of costs over 311 and 264 trades. All modeled costs are proportional; there is no fixed
commission, so account size does not change the cost rate. The only levers are fewer trades
and larger captured moves. Hypothesis: a slow, canonical trend filter that trades rarely keeps
cost drag small enough that a long-only BTC trend exposure survives costs, and that it limits
drawdown compared with holding BTC.

## Hypothesis H-TREND-200D

Holding spot BTC only while its daily close is above its 200-day simple moving average, and
cash otherwise, produces positive net-of-cost P&L with a better net P&L / max drawdown ratio
than buy-and-hold BTC, in both the validation and the historical-test windows.

## Data and windows

Same snapshot, hash, continuity rules and windows as `docs/btc_12h_preregistration.md`:
Coinbase BTC/USD 1h parquet, SHA-256
`ae0b0c7c0f67a1a98122f02d47cc23b122bb4fa613617aea6931c440a00d91a9`.

| Window | UTC start (incl.) | UTC end (excl.) | Use |
|---|---|---|---|
| Train | 2015-07-08 09:00 | 2022-05-10 05:00 | Informational only (no parameters are fitted) |
| Validation | 2022-05-10 05:00 | 2024-08-19 08:00 | Primary screen |
| Historical test (data already seen) | 2024-08-19 08:00 | 2026-11-29 21:00 | Secondary screen |
| Future holdout (reserved) | 2026-11-29 21:00 | 2027-11-29 21:00 | NOT accessed, scored, or downloaded |

No data newer than the snapshot is loaded. Each window starts flat. A trade belongs to a window
only if its entry and exit are inside it. A position still open at the window's last decision
is force-closed at the open of the last hourly bar inside the window (charged normal costs) and
flagged `forced_window_close`. SMA lookback may use bars before the window start.

## Rule (no fitted parameters, no tuning)

- Daily close for UTC day D = close of the hourly bar opening at D 23:00 UTC. If that bar is
  missing, day D has no close and no decision.
- SMA200(D) = mean of the 200 daily closes for days D-199..D. If any of those 200 days lacks a
  close, there is no decision on D (state carries over; flagged `insufficient_history`).
- Decision at the close of D (timestamp D 23:00 bar open, as in the 12h script convention):
  target = LONG if close(D) > SMA200(D), else CASH.
- If target differs from the current state: execute at the open of the first available hourly
  bar at or after D+1 00:00 UTC. If that bar is more than 6 hours late, skip the action and
  flag `execution_bar_missing`.
- Every daily decision is logged with: date, close, SMA200, distance in %, current state,
  target, action (enter / exit / hold long / stay cash) and reason.

## Instrument, sizing, costs

Spot BTC/USD, long-only, no leverage, no shorting, at most one position. Each entry uses a fixed
$15 notional (same as the 12h study), no compounding. Costs identical to the 12h study and to
Phase 7 `ASSUMED`: commission $0, fee 0 bps, slippage 15 bps and half-spread 95 bps per side on
raw executed notional. For r = exit/entry: gross = 15(r-1), slippage = 15(1+r)(0.0015),
spread = 15(1+r)(0.0095). Drawdown: USD from the running peak of cumulative net P&L starting at
$0, marking open positions at every hourly open as a hypothetical liquidation with costs.

## Benchmarks

1. Cash: $0 net, 0 drawdown.
2. Buy-and-hold: buy $15 of BTC at the first hourly open of the window's first decision day + 1
   (same execution convention), sell at the same final bar as the forced close, same costs,
   same drawdown marking.

## Success criteria (fixed now; must hold in BOTH validation and historical test)

1. At least 3 completed trades (activity sanity; no statistical meaning).
2. Net P&L > $0 (beats cash).
3. Max drawdown <= $15.
4. Net P&L / max drawdown strictly greater than buy-and-hold's in the same window
   (if buy-and-hold net <= 0, criterion 4 requires only strategy ratio > 0).

Also reported, not gated: gross, costs, cost as % of gross, exposure (% of hours long), trade
count per year, and the train window. Passing would only justify forward evaluation on the
reserved holdout and isolated paper trading; it is not evidence of profitability. The
historical-test window has been viewed before, so a pass there is retrospective only.
