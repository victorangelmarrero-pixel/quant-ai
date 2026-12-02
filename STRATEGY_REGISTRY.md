# Strategy and detector registry

Everything below is an **unproven research hypothesis**. Parameters are untuned defaults.
The backtester defaults to **NO SUPPORTED PROFITABILITY CLAIM**. Preliminary strategy
evidence requires the chronological test window to pass every claim gate. Signals are computed on the close of a
completed bar `t` and only exist from that bar's close; assumed execution (next-bar open,
costs, slippage) is modelled in Phase 4. Short signals are research-only.

## Strategies (`quant_ai/strategies/`)
| Name | Entry (long; short mirrors) | Stop / target | Exit | Invalidation | Regime | Known limits |
|---|---|---|---|---|---|---|
| `trend_following` | EMA20 > EMA50, close > EMA20, ADX14 >= 25, +DI > -DI | 2 ATR / 2R | close < EMA20 | close beyond EMA50 | trending | whipsaws in ranges; lagging |
| `mean_reversion` | close < lower Bollinger(20,2), RSI14 <= 30, ADX14 < 25 | 2 ATR / band midpoint | close >= midpoint | ADX >= 25 | ranges | fails in trends; AVOID when extreme occurs with ADX >= 25 |
| `momentum` | vol-scaled 20-bar log ROC >= 1.0 and MACD line > 0 | 2.5 ATR / 2R | MACD line < 0 | stop | persistent moves | reversal crashes; MACD histogram deliberately unused (decays in steady trends) |

Classifications are LONG CANDIDATE, SHORT CANDIDATE (research-only), WAIT, AVOID, and INSUFFICIENT DATA. Entry indicators must be defined, and candidate stops and targets must be finite, positive, and ordered around the reference price. RSI, ATR, and ADX use SMA-seeded Wilder smoothing. Flat bars yield zero DI, DX, and ADX after warmup.
Multi-timeframe: a higher-timeframe trend (EMA20/50) enters only from bars whose close time
<= the lower-timeframe bar's close time (`strategies/mtf.py`); opposing trend is reported as conflicting evidence.

## BTC/USD 12-hour snapshot experiment

The offline [registered comparison](docs/btc_12h_preregistration.md) covered always-cash,
simple momentum and the existing OLS forecast. Zero of three rules passed the retrospective
screen. The historical test block was already seen, and the reserved future holdout has not
been evaluated. The experiment remains an unproven research hypothesis.

## Anomaly detectors (`quant_ai/anomaly/`), OHLCV only
| Detector | Statistic (all use bars before the move for scale) | Bias semantics |
|---|---|---|
| `abnormal_move` | robust z of 1-bar log return (median/MAD, 100 bars) >= 4 | none (watch) |
| `flash_crash_candidate` | 3-bar drop >= 6 robust sigma and >= 1.5%; wick-only fully-recovered spikes emitted as REJECTED `possible_bad_print` | +1 = rebound hypothesis |
| `unusual_volume` | relative volume >= 3 (same time-of-day median for intraday equities) and log-volume robust z >= 3 | none |
| `price_deviation` | close vs prior 50-bar mean/std, \|z\| >= 3 | toward the mean |
| `volatility_spike` | 12-bar vol / preceding 100-bar vol >= 2.5 | none |
| `potential_overreaction` | move z >= 4 within last 6 contiguous bars, first 40-100% retrace | against the move |
| `regime_transition` | ADX/DI trend vs range with hysteresis, confirmed on 3 consecutive bars | none |
| `correlation_breakdown` (pairs) | Scaled Fisher-transform correlation drop score >= 3 (20-bar vs prior 100-bar, prior corr >= 0.6, actual paired counts) | none |
| `relative_strength` (vs benchmark) | 20-bar cumulative paired return difference minus prior median drift, scaled by prior robust sigma and paired count, \|z\| >= 3 | with the outperformance |

Artefact handling: quality gate (errors, stale, <150 bars => series skipped); gaps and
session-open gaps excluded from 1-bar statistics; split days rejected, ex-dividend days
flagged. Action checks cover both legs and the source windows of cross-series events, using
daily actions available at the scan cutoff. Early-close volume events are rejected for
baseline mismatch, and early-close observations do not enter normal-session baselines.
Closing-bar, zero-volume, and thin-volume observations are flagged. Rejected events stay visible.

Each episode emits at its first trigger. Cross-series windows keep missing slots in the coverage
denominator and require the configured minimum paired fraction (default 80%) in both windows.
Event evidence reports paired counts. The live scanner uses overlapping screening scores with
serial dependence. Its `multiple_testing: not controlled` caveat applies to scanner rankings.

Offline validation replays each first trigger over all cached completed history. It measures
directional returns from the first eligible open after the event is known to the last held close
and separates artefacts. For unbiased events it tests continuation and reversal by move direction.
When the event lacks a move direction, it uses that bar's open-to-close move. Flat moves stay
unscored. Pair hypotheses measure the first leg, and short-direction returns are research
observations. Event windows within a hypothesis are spaced by at least the holding horizon.

Discovery uses the first chronological half. Labels that cross the boundary are purged.
The matched null draws non-overlapping same-series windows within entry time-of-day and
prior-volatility terciles. The discovery configuration fixes the tercile boundaries.
Benjamini–Yekutieli controls the declared family under arbitrary dependence among valid
p-values. Benjamini–Hochberg is reported alongside it. The report gives the nominal and
realized p-value resolution. Selected hypotheses must separately meet the holdout
sample minimum, corrected significance and positive net return. Exchangeability within
strata and the OHLCV cost model remain assumptions.

The leverage report can replay candidate holdout triggers with the selected instrument,
strategy brackets, next-open timed exits and simulated costs. These are descriptive
research outcomes.

## Not available (no data yet; they never emit events)
cross_exchange_arbitrage, etf_dislocation, funding_rate_anomaly, order_book_imbalance, lead_lag.

## Ranking (`scanner/ranking.py`): heuristic ordering, not a probability
Weighted mean (configurable) of: magnitude .25, trend alignment .15, momentum .10, volume .15,
volatility stability .05, data quality .10, freshness .10, assumed costs .05, conflicts .05.
Rejected when quality gate fails, evidence is a possible bad print, conflicts >= 3, or score < 35.
A missing volatility ratio earns 0.5. Each conflict source counts once. Ranking uses completed-bar
age at `evaluated_at`, which may be later than the primary event's `known_at`. The assumed
round-trip costs remain 3 bps for ETFs, 5 bps for equities, and 60 bps for crypto.
