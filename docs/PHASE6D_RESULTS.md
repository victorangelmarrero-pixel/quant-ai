# Phase 6D results (collected 2026-11-30)

Source: `data/reports/phase6d-coinbase-evaluation-full/` (protocol SHA-256 d0b4396e..., snapshot ff292a9d..., code commit 609874f, 3,868 s), exposed Yahoo diagnostic, and the still-running Coinbase account study.

## Verdict: NO SUPPORTED PROFITABILITY CLAIM
270 strategy cells (15 USD pairs x day/swing/longer-term x momentum/trend/mean-reversion x fixed/trailing exits), 2,700 grid trials, 1,284 anomaly hypotheses, multiplicity family 152,910. No cell passed the frozen gates. Costs 60 bps fee + 15 half-spread + 15 slippage per side; survivorship bias present.

## Final-test net return by style (90 cells each, net of costs, unadjusted)
| Style | Mean | Median | Positive cells | Best | Worst |
|---|---|---|---|---|---|
| Day (1h, 7h hold cap) | -5.9% | -2.9% | 2 (best +0.02%) | ETH mean-reversion +0.02% | -30.2% |
| Swing (1d) | -2.5% | -2.0% | 10 | NEAR trend +11.4% (DD 6.0%) | -18.0% |
| Longer-term (1d) | -0.9% | 0.0% | 11 | NEAR trend +10.0% (DD 5.1%) | -15.8% |

Best-looking cells (NEAR, UNI trend following) are 1-of-270 selections with small trade counts; after Bonferroni they are not evidence of edge. Day strategies lose mainly to ~120 bps round-trip costs, consistent with the live Robinhood spread finding (~187 bps), which is worse still.

## Other findings
- Exposed Yahoo diagnostic (swing momentum +63.6%, 324 trades) is NON-independent: 1 of 7 null replays matched it, adjusted p = 0.20; most of it is equal-weight exposure (33 pts). Not evidence of timing skill. SPY buy-and-hold returned +75% in the historical Yahoo study; all three gated profiles held cash.
- Timing diagnostic calibration: false positives 4.25%, power 74.75% (< 80% requirement) so timing p-values are withheld.
- Position size x leverage: spot 1x only evaluated for crypto ($1-$100 grid, 10,000 configurations per symbol); crypto perps/margin excluded (terms unverified). Hypothetical leveraged-fund prices at 1x execution were evaluated for Yahoo. Leverage conclusions: unsupported.
- Coinbase account study (sizing/benchmarks per symbol): 6 of 15 symbols complete at collection time (process still running, resumable); results to be appended when finished. Drawdown/ES/liquidation and daily/weekly/monthly distributions for these remain in the account study outputs.
