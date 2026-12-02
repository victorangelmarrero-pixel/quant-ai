# BTC/USD 12-hour research comparison

This protocol was written after reproducing the existing experiment and before running the
three-rule comparison. The original regression results, including the final historical block,
were already seen. That block is contaminated and remains useful only for retrospective
comparison. These screens cannot establish independent evidence of profitability.

## Data and chronological splits

Use only the existing Coinbase BTC/USD hourly parquet referenced by
`scripts/research_btc_12h.py`, with SHA-256
`ae0b0c7c0f67a1a98122f02d47cc23b122bb4fa613617aea6931c440a00d91a9`.
The 99,855 source bars have open timestamps from 2015-07-08 09:00 UTC through
2026-11-29 20:00 UTC. Keep the original continuity filter and prices, including the one bar
flagged by the original open-to-close ratio diagnostic. No price corrections or exclusions
based on the comparison outcomes.

| Window | UTC start, inclusive | UTC end, exclusive | Purpose |
|---|---|---|---|
| Train | 2015-07-08 09:00 | 2022-05-10 05:00 | Fit OLS and its feature scaling once |
| Validation | 2022-05-10 05:00 | 2024-08-19 08:00 | Evaluate the frozen rules |
| Historical test (contaminated) | 2024-08-19 08:00 | 2026-11-29 21:00 | Evaluate the same frozen rules retrospectively |
| Future holdout (reserved) | 2026-11-29 21:00 | 2027-11-29 21:00 | Independent future evaluation when complete |

A row belongs to a window only when the decision and exit timestamps both fall inside it.
Historical feature lookback may cross a boundary and uses only completed bars. Labels that
would reach a later window are excluded. The future holdout starts at the end of the last
snapshot bar. Do not acquire, open, score, or tune on any bars from the future holdout in
this task. Keep all newer data out of this rerun. Validation and historical test start flat.

## Rules and execution

Evaluate at each eligible hourly bar close `t`. The original filter requires a contiguous
24-hour lookback and the full execution horizon. Enter at the hourly open at `t + 1h`, exit at
the open at `t + 13h`, and hold for 12 hours. Use a fixed $15 USD entry notional, long-only
spot, and at most one position at a time. Entry exactly at the previous exit is allowed.
There is no compounding or leverage.

1. **Zero prediction.** Forecast zero. Always stay in cash.
2. **Simple momentum.** Use the trailing 12-hour log close-to-close return as the next
   12-hour log-return forecast. There are no fitted parameters.
3. **Current regression.** Use the existing OLS specification with six-hour and 24-hour log
   close returns, 24-hour sample standard deviation of hourly log returns, and log1p volume
   minus its trailing 24-hour mean. Standardize with training means and sample standard
   deviations and fit centered training log execution returns with ordinary least squares.
   Add the training mean target to each forecast. Do not refit after training. Reproduce the
   script's original short proxy in the baseline output only.

Convert forecasts to simple returns with `expm1`. A long signal requires a forecast strictly
above the 220 bps flat-price round-trip hurdle. Count signals even when the intended entry
would overlap a position. Record each eligible decision as entry scheduled, blocked by an
existing position, below or equal to the hurdle, or always-cash baseline. Overlap is checked
only for qualifying signals. The gap/warmup/label filter can remove decision hours entirely.

Use the original Phase 7 spot cost assumptions per execution. Commission is $0 and the
proportional fee is 0 bps. Slippage is 15 bps and half-spread is 95 bps on each side, charged
against raw executed notional on that side. For raw price ratio `r = exit / entry`, a closed
trade has gross P&L `15 × (r − 1)`, slippage `15 × (1 + r) × 0.0015`, spread
`15 × (1 + r) × 0.0095`, and total cost equal to their sum. At an unchanged price that is
$0.0225 slippage plus $0.1425 spread per side, or $0.33 total per round trip. This is a modeled
fill assumption, with no market impact or liquidity sizing.

Measure maximum drawdown in USD from the running peak of cumulative net P&L starting at
$0. While open, mark at each hourly open using net P&L from a hypothetical liquidation with
the same costs. Include the entry timestamp and use the actual modeled exit at the last mark
of each trade. Gross P&L, costs and net P&L in the summary sum completed trades.

## Pass criteria fixed before the comparison

A rule passes the retrospective screen only if it closes at least 30 trades, exceeds the
always-cash net P&L of $0, and has maximum drawdown of at most $15 (one entry notional),
separately in both validation and historical test. Thirty trades is a minimum activity check,
without a statistical significance interpretation. Report every failed gate and keep a
zero-pass result as-is. A retrospective pass would still require independent evaluation on
the reserved holdout before any research promotion. There is no tuning or strategy selection
using these results.
