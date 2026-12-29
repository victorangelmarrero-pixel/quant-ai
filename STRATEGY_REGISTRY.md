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

## BTC/USD daily SMA200 trend filter (H-TREND-200D)

[Pre-registered](docs/btc_trend_preregistration.md) on 2026-12-02 after the 12h study showed
costs (220 bps round trip) exceeding momentum's gross edge. Long $15 spot BTC while the daily
close is above its 200-day SMA, else cash; `scripts/research_btc_trend.py`. Validation passed
(4 trades, +$18.64 net, net/DD 2.08 vs buy-and-hold 1.13). Historical test failed (13 trades,
+$2.58 gross, $4.32 costs, -$1.74 net; 10 of 13 trades were whipsaws near the average).
Result: 0/1 pre-registered passes. Reserved holdout not accessed. No tuning was done; any band
or slower variant is a new hypothesis that needs its own pre-registration.

## BTC/USD 12-hour AR(3) long/short (H-AR3-LS, tutorial-video strategy)

[Pre-registered](docs/btc_ar3_preregistration.md) 2026-12-02; `scripts/research_btc_ar3.py`.
OLS on three lagged 12h log returns (train R^2 0.007; forecast dominated by the intercept, so
~78% of trades are long). Primary long+short under assumed derivative costs (20 bps round trip
+ 1.5 bps funding per 12h): validation 1,663 trades, +$14.76 gross, -$38.89 net; historical
test 1,656 trades, +$3.97 gross, -$49.44 net. Shorts hit 48% before costs. Long-only on
Robinhood costs lost $412 and $436 per window. Result: 0/1 passes. Buy-and-hold drawdown was
marked only at trade close (a spec limitation that does not change the verdict).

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

## BTC/USD low-cost exchange family (4 variants)

[Pre-registered](docs/btc_lowcost_family_preregistration.md) 2026-12-02;
`scripts/research_btc_lowcost.py`. Assumed average exchange: 25 bps fee + 5 bps slippage per
side (60 bps round trip, unverified venue). trend200 passed both windows (validation +$19.76,
historical test +$1.40 net vs buy-and-hold +$0.39); trend200_band5 failed validation on
activity (2 trades < 3) though profitable in both; momentum12h_hurdle and ar3_hurdle failed.
1/4 passes. trend200 uses the same trades already seen under Robinhood costs, so this pass is
not independent evidence; the reserved holdout is the next real test.

## BTC/USD trend rules with leverage (1x/2x/3x)

[Pre-registered](docs/btc_trend_leverage_preregistration.md) 2026-12-02;
`scripts/research_btc_trend_leverage.py`. 60 bps costs, 10%/yr financing on borrowed notional,
liquidation at hourly lows. Leverage preferred: none (1x kept for trend200 and trend200_band5).
2x/3x raised net in validation but drawdown exceeded the $15 margin and net/drawdown fell in
both windows; trend200 2x/3x earned less than 1x in the historical test after financing. No
liquidations in validation or historical test. A bad Coinbase print (open/low $0.06 at
2017-04-15 23:00 UTC, the bar already flagged by the original ratio diagnostic) causes a
spurious liquidation in the train/full-history 2x/3x runs; those rows are invalid. Ledgers
checked: no overlapping positions.

## ETF weekly Qlib Alpha158 + LightGBM top-3 (H-QLIB-ETF-W1)

[Pre-registered](docs/qlib_etf_weekly_preregistration.md) 2026-12-03 (amendments 1-4 before the run);
`scripts/research_qlib_etf_weekly.py`. FAIL: final test +84.6% net vs SPY +102.9%, max drawdown 28.7%
vs 24.1%. LightGBM stopped at round 1 in all 12 annual fits, so forecasts were constant and the tie
order selected SPY/QQQ/IWM buy-and-hold; validation "passes" are spurious. Result: 0/1. See
[result](docs/qlib_etf_weekly_result.md). Any variant is a new hypothesis.

## Crypto rules with and without a Claude veto (H-AI-SHADOW)

[Pre-registered](docs/ai_shadow_preregistration.md) 2026-12-22; `src/quant_ai/phase7/ai_shadow.py`. Forward-only
paired paper test on three $100 books (`trend_following`, `mean_reversion`, `momentum`, first fixed variant), 8 coins,
assumed 2.2% round-trip cost. Evaluated once, at 28 days and 30 closed verdicts, limit 180 days. Counts as one tested
idea whatever the result. Status: PARKED on 2026-12-22, never started (Victor chose no AI veto). Known before start: the rules alone made 33
trades and lost $11.38 net over 2026-06-01 to 2026-11-28 (technical replay, no AI).

## Crypto rules at $1,500 per trade with Binance.US costs (crypto-1500)

[Pre-registered](docs/crypto_1500_preregistration.md) 2026-12-22. Same 13 variants as `crypto-multi`, seven coins,
24 bps assumed round trip, plus an entry gate requiring net gain at target above net loss at stop. Counts as one more
tested configuration. Status: RUNNING on paper, 28 days from 2026-12-22T19:00Z.

## BTC 200-day trend with a 15% stop (trend200_stop15)

[Pre-registered](docs/btc_trend200_live_preregistration.md) 2026-12-22; `src/quant_ai/phase7/trend200.py`. One new idea,
one stop level, run once on the frozen snapshot. The stop never triggered in validation or the historical test, so both
versions were identical there: +$2,001 and +$210 net per $1,500 at 24 bps, 4 and 13 trades. At 155 bps the historical test
was -$46, and at 220 bps -$174. In train the stop triggered twice and net was $119.61 lower. Status: both STOPPED
on 2026-12-24 by Victor's decision, before any trade and without evaluation; replaced by `crypto-trend-week` (T4). This is not the reserved-holdout evaluation.

## Current algorithm on QQQ, shares and calls (H-QQQ)

[Pre-registered](docs/qqq_options_preregistration.md) 2026-12-22 (amendment 1 before the run); `scripts/research_qqq.py`,
`scripts/research_qqq_real_options.py`. $1,500 per trade, data to 2026-11-27, reserved period untouched. Result: **0/36**.
Hourly, as the system runs today (2025-2026): best +$23.56 net in two years, 1 of 2 years positive, costs above half of
gross; $1,500 simply held in QQQ made +$343.72 (yearly accounts summed, price only). Daily version since 2000 (new ideas,
not the current system): +$229 to +$607 for trend/momentum against +$4,397.62 holding; none beats holding for equal time.
Calls (estimated prices): all 12 lose. Real Robinhood prices existed for 34 of 218 trades of 2026,
which are only 15 distinct entries (13 hourly, 2 daily): the hourly ones made +$46.96 (momentum) and +$226.66 (trend) but
are too few to judge, and the model was overpriced (median 27%). Post-result check, not a criterion: with volatility x0.844 to match real prices 11 of 12 still
lose; daily momentum calls held to the share exit turn to +$7,970 (profit factor 1.11, max drawdown $14,451), below the
average of the same calls bought at random times. The options result for that daily version is therefore sensitive to the
price model; long real option history would settle it.

## Crypto shadow log and longer-hold versions (H-SHADOW-LOG)

[Pre-registered](docs/shadow_log_algorithm_preregistration.md) 2026-12-22; `scripts/shadow_log.py`,
`scripts/shadow_candidates.py`. $10,000 books, $1,500 per trade, 0.24% round trip (assumed spread and slippage).
Design data to 2024-06-30: 8 versions (T1-T4, M1-M4), 3 leverage levels and 360 exploratory combinations, all counted.
T3 and every leverage level failed in design. Elected M2 (momentum, 1.5x stop, no target, 168h, 1x) got one comparison
on 2024-07-01 to 2026-11-28: **FAIL**. Net $2,088, profit factor 1.19, max drawdown $5,107, halted April 2025. The three
current books also lost money there (-$2,923, -$933, -$2,795). That window is now spent for this family.

### Forward paper of T4 (H-TREND-WEEK)

[Pre-registered](docs/crypto_trend_week_preregistration.md) 2026-12-22; `scripts/paper_trend_week.py`. T4 without LTC,
180 days, one evaluation at the end, the three current books alongside. T4 was picked after M2 failed, so it counts as
one more choice, and it must not be run on 2024-07 to 2026-11. Status: PREPARED, NOT STARTED, needs Victor's approval.

## Live crypto-multi bot, with and without costs (measurement only)

[Pre-registered](docs/bot_costs_study_preregistration.md) 2026-12-22; [result](docs/bot_costs_study_result.md);
`scripts/research_bot_costs.py`. The 13 existing versions, fresh $10,000 account each year 2015-2026, up to $1,500 per trade.
**0/12 trading versions pass** at Robinhood (2.20%), average exchange (1.55%) or Binance.US (0.24%, spread assumed);
11/12 pass at zero cost, with gross per trade near zero since 2021 (post-result check). No new strategy ideas were added.

## Crypto shorts on the current signals (H-SHORTS)

[Pre-registered](docs/shorts_preregistration.md) 2026-12-22, Amendment 1 (exchange outages) 2026-12-23 before any result;
[result](docs/shorts_result.md); `scripts/research_shorts.py`. 10 ideas: 5 bases long+short (C) and shorts only (D), simulated
perpetual, 0.40% round trip plus funding, 2015-07 to 2024-06. **0/5 long+short versions pass; all 5 shorts-only versions
lose.** Best C (momentum, 7 days) made $18,119 against $25,674 for the same long-only rule in spot. The out-of-sample window was not
opened for shorts.

### No entry after a jump, and a rising stop (H-ENTRY-EXIT, 2026-12-24)

8 versions tried on design data (to 2024-06-30), **0 passed**. Skipping or delaying entries after a 6-hour jump lowered net on
all three bases; a trailing stop cut T4 from $28,036 to $474 (2 ATR) and $7,787 (4 ATR). T4 stays unchanged.
Rules and results: [docs/entry_exit_preregistration.md](docs/entry_exit_preregistration.md).

### Bigger positions for T4 (H-POSITION-SIZE, 2026-12-24)

10 versions on design data, **0 improve T4**: 6 earn more only by risking more, 4 halt. Growth/drawdown: T4 1.42, best other 1.34.
[Rules and results](docs/position_size_preregistration.md).

### When to exit T4, and entering earlier (H-EXIT-TIMING, 2026-12-24)

14 versions (holds, volatility, liquidity, earlier entry, 6 market-behaviour exits), chosen on 2015-2019 and checked on 2020-2024:
**0 confirmed**. The elected one (no average filter) failed the check. T4 stays unchanged.
[Rules and results](docs/exit_timing_preregistration.md).

### Other markets and idle money (H-OTHER-MARKETS, 2026-12-24)

10 ideas counted, **0 passed**. Trend and weekly rotation on 21 ETFs (6 versions, 1997-2014 and one look at 2014 to 2026-11), rotation mixed
with T4 (2), and SPY with a 15% stop while crypto has no signal (2, 2015-07 to 2024-06). Moving money to SPY made $21,336 against $22,105 for T4 alone
(without LTC), because 38 T4 trades were lost during transfers. [Rules](docs/crypto_spy_idle_preregistration.md),
[result](docs/crypto_spy_idle_result.md); `scripts/paper_spy_idle.py` is ready but **not installed and not started**.

### Acting at once instead of once per hour (H-TRIGGER, 2026-12-24)

Same 4 rules checked every 5 minutes on trailing full hours against checking at the hour close, 2021-01-15 to 2024-06-30, 7 coins,
0.24% round trip. **FAIL**: better in 0 of 4 rules, clearly worse in mean reversion. T4 made $3,508 against $3,976; the four rules
together lost $17,327 against $10,267. The minute of the hourly check moves T4 between $1,240 and $4,464. One idea, 0 passed.
Rules and result: `docs/trigger_entry_preregistration.md`. Its paper version (`docs/trigger_live_preregistration.md`,
`scripts/paper_trigger.py`) is prepared and not started.

### Strategy Lab: ORB, IFVG, failed auction, nine daily families (H-LAB, 2026-12-25)

206,597 distinct configurations counted, **0 passed**; holdout not opened. ORB on NQ/MNQ (100,000 each), nine families on five ETFs (813 valid),
liquidity sweep + IFVG long and short (2,700 each), failed auction long and short (192 each, estimated profile). Eight filters and a
22-feature model on the IFVG added nothing. IFVG with its original settings (long, 1,309 trades to 2022-07) grossed $14,731 and paid $15,207 in costs.
Rules: `docs/strategy_lab_preregistration.md`, `docs/ifvg_preregistration.md`. Results: `docs/strategy_lab_informe.md`.

**IFVG (hueco invertido) largos con 1 contrato NQ (2026-12-25, recálculo pedido por Victor, 1 idea contada, posterior a ver resultados).** Mismas
1,749 operaciones, sin parámetros nuevos ni reserva. La prueba original arriesgaba hasta $200 por operación con MNQ (mediana 2, máximo 20) a $2.74.
Con 1 NQ fijo a $14.50: 2016 a 2022-07, bruto $41,950, costo $18,980, neto $22,970, PF 1.05, caída $25,638; 2022-07 a 2024-09, bruto $37,550,
costo $6,380, neto $31,170, PF 1.13, caída $32,496. No es comparable solo por costo: también cambia el tamaño (10 MNQ fijos a $2.22 dan $12,890 y
$27,782). No cambia el rechazo: t de 0.66 y 1.10.

### IFVG (hueco invertido): longer exits (H-IFVG-EXITS, 2026-12-25)

Victor asked whether it sells too early. 3,494 exits re-walked on separately imported candles: **0 differ**. After a long 2R exit (345), price was
higher at 15:55 in 55% and lower in 45%, +0.15R on average. Four longer exits (3R, close, 1R trailing, swing trailing) × 2 sides = 8 versions,
**0 passed**. Closest: long held to the close, net $1,752 (PF 1.02, costs 90% of gross, p 0.31 against 2R) to 2022-07, then $7,693 (PF 1.21).
Same entries, $200 risk in MNQ at $2.74, holdout closed. `docs/ifvg_exits_preregistration.md`, `scripts/ifvg_exit_study.py`.

### Four-hour breakouts on eight coins, Hyperliquid (H-HYPER-BREAKOUT, 2026-12-25)

2,938 versions counted (2,880 grid, 58 single changes). Fixed base **met its written criteria** (2020-03 to 2024-08 net $15,998, PF 1.28; single
validation 2024-10 to 2025-12-23 net $3,579, PF 1.35) and then **lost $879** (PF 0.90, drawdown 32%) from 2025-12-24 to 2026-12-23, all on $10,000.
All Hyperliquid data together: net $2,476, one-sided p 0.25. The selected version **failed** (PBO 0.52, Reality Check 0.24, DSR 0.94). With coins
later removed: $5,437 instead of $15,998. Not a candidate for real money. The three windows are now seen.
`docs/hyper_breakout_preregistration.md`, `docs/hyper_breakout_informe.md`.

### Order-flow edge and signal decay (H-FLOW-EDGE, 2026-12-25)

45 signals on every order of NQ (design 2024-06-04, test 06-05, reserve 06-06 opened once) and 32 on QQQ quotes (10 days of Nov 2026, repetition only).
1,232 trade versions plus 159 models and ablations counted; **0 passed**. Top-of-book imbalance predicts the next 100 ms (69% of moves, repeated on the
reserve) but is worth $1.69 a contract against $13.85 of cost, and halves in 86 ms, our measured delay. OFI explains 72% of the same second and
predicts nothing after it. 9 NQ versions won clearly on the test day; none repeated. Trees, forest and a small network did not beat ridge.
Coins (100 min of public book, measurement only, 396 tests each): best move 0.49 bps against 24 bps of assumed cost.
Rules: `docs/orderflow_edge_preregistration.md`. Result: `docs/orderflow_edge_informe.md`. All three NQ days are now seen.
