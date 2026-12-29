# Quant AI

A local research platform that tries to answer one question honestly: **does this trading rule still make money after realistic costs, on data it has never seen?**

It covers data collection, backtesting, a risk engine, paper-trading bots that run around the clock, and a live dashboard. Every idea gets written rules before it is tested, and every result is kept, including the losers.

> **Status, 29 December 2026.** After more than one million rule variations, **three strategies were profitable in backtests after costs**. They are now in a live test with paper money that runs through late June 2027. None has traded yet, so there are no live results to report. Nothing here is financial advice.

![Backtest replay of the calm and breakout strategy](docs/media/backtest-replay.gif)

*Backtest of "Calm and breakout" from July 2015 to November 2026, with simulated money and 0.24% round-trip costs included. It replays every trade in the saved log, in the dashboard's style. The shaded years are the one-shot test on later data.*

## The three that made money in backtests

All figures are simulated, after costs, with $1,500 per trade.

| | 200-day trend | Calm and breakout | Noise zone |
|---|---|---|---|
| Market | 7 cryptocurrencies | 7 cryptocurrencies | QQQ (Nasdaq-100 ETF) |
| Idea | Hourly trend entry, only above the 200-day average | Buy the breakout after an unusually quiet period | Trade intraday moves outside the normal range, long or short |
| Period | Jul 2015 to Jun 2024 | Jul 2015 to Jun 2024 | 2016 to Nov 2026 |
| Net profit | $22,295 | $19,079 | $1,403 |
| Trades | 962 | 472 | 2,329 |
| Profit factor | 1.75 | 2.70 | 1.25 |
| Maximum drawdown | $2,343 | $1,328 | $164 |
| Positive years | 9 of 9 | 10 of 10 | 10 of 11 |
| One-shot test on later data | Not run | $2,652, profit factor 1.47 | Not blind |
| Live on paper | Day 5 of 180, no trades yet | Day 4 of 180, no trades yet | Day 2 of 180, no trades yet |

Rules and full results: [200-day trend](docs/crypto_trend_week_preregistration.md) · [Calm and breakout](research/crypto-lab/resultado.md) · [Noise zone](research/nasdaq-noise-zone/resultado.md)

## Everything that was tested

| Study | Variations | Outcome |
|---|---|---|
| [Gold, oil, SPY and VOO](research/gold-oil-spy/resultado.md) | 810,080 | 0 passed |
| [Nasdaq futures: opening range, IFVG, failed auction, order flow](docs/strategy_lab_informe.md) | 206,597 | 0 passed |
| [Crypto lab](research/crypto-lab/resultado.md) | 94,320 | 1 selected: calm and breakout |
| [4-hour crypto breakouts](docs/hyper_breakout_informe.md) | 2,938 | Fixed rules met their criteria, then lost $879 in the latest year; the best version from the search failed |
| [Order-flow prediction](docs/orderflow_edge_informe.md) | 1,232 | 0 passed; the signal is far smaller than the cost |
| [Strongest coins and wider 200-day trend](research/strongest-coins/resultado.md) | 20 | 0 passed |
| [High-frequency trading](research/hft/resultado.md) | 19 | 0 of 5 on QQQ; no clear edge in 14 crypto versions |
| [Reddit signals](research/reddit-signals/resultado.md) | 11 | 0 passed |
| [QQQ day-trading ideas](research/qqq-day-trading-ideas/resultado.md) | 10 | 0 passed |
| [ETF trend and rotation](research/etf-trend/resultado.md) | 8 | 0 passed |
| [Bitcoin day trading](research/btc-day-trading/resultado.md) | 6 | 0 passed |
| [Short selling](docs/shorts_result.md) | 10 | 0 passed |
| [Ideas from AI trading bots](research/nasdaq-ai-ideas/resultado.md) | 2 | 1 passed alone, but did not replace the noise zone |
| [Weekly ETF machine learning (Qlib)](docs/qlib_etf_weekly_result.md) | 1 | Failed |

**Earlier live paper test:** the project's first crypto rules, run on 13 paper accounts, are down $1,210.64 (0.93%) after 132 trades, on day 7 of 28.

More studies on costs, exits, leverage and position size are in the [strategy registry](STRATEGY_REGISTRY.md), [`docs/`](docs) and [`research/`](research). Study write-ups are mostly in Spanish.

## How ideas are tested

1. Write the rule, the costs and the pass criteria **before** seeing results.
2. Count every variation tried, so a lucky winner is judged against the size of the search.
3. Charge fees and slippage, and report net profit, profit factor, drawdown and positive years.
4. Open the reserved period once. No adjustments afterwards.
5. Check the trade log for overlapping positions, and re-implement key results separately.
6. Run survivors live on paper with frozen rules before trusting them.

![Monte Carlo simulation](docs/media/monte-carlo.png)

*10,000 resampled years for the best opening-range version. It looks profitable here, and **it still failed** its test on later data.*

![3D parameter map](docs/media/parameter-map-3d.png)

*Average profit across similar opening-range settings. A good strategy should show a wide profitable area, and this one doesn't.*

## How I stress-tested the results

- **200-day trend:** also tested with more coins and at higher fees. It works on its original 7 coins and needs low trading costs.
- **Calm and breakout:** picked from 94,320 combinations, then checked on later data, where it stayed profitable. A few big trades drive most of the profit.
- **Noise zone:** based on published research. Profitable after costs over almost 11 years, with a maximum drawdown of $164.

The live test through June 2027 is the final check. Full numbers, statistical checks and comparisons are in [Stress tests and limits](docs/STRESS_TESTS.md).

## The live dashboard

![Live page of the 200-day trend strategy](docs/media/trend-200-live.png)

*Live paper test of the 200-day trend, day 5 of 180. It shows how far each coin is from its 200-day average. The rule only buys above it, so it is waiting. The dashboard is in Spanish.*

![What the bot is thinking](docs/media/decision-board.png)

*The decision board of an earlier paper test: which entry conditions each coin meets, and why the bot is waiting.*

More screens: [calm and breakout](docs/media/calm-breakout-live.png) · [decision log](docs/media/decision-log.png) · [lab results](docs/media/strategy-lab-results.png) · [crypto breakouts](docs/media/crypto-breakouts.png)

## How it is built

- **Research and bots:** Python 3.12, with deterministic calculations. No language model computes prices, sizes or risk.
- **Dashboard:** FastAPI, React and TypeScript, with Vela, Lightweight Charts and Plotly.
- **Safety:** real-money trading is disabled. The risk engine blocks trades on stale data, wide spreads or an active kill switch. The dashboard only listens on the local computer.

| Folder | Contents |
|---|---|
| [`src/quant_ai`](src/quant_ai) | Data, backtesting, risk, strategies, paper engine and API |
| [`frontend`](frontend) | Dashboard |
| [`nasdaq-vivo`](nasdaq-vivo) | Noise-zone bot for an Alpaca paper account |
| [`research`](research) | Rules, results and code of standalone studies |
| [`docs`](docs) | Preregistrations, reports and design notes |
| [`tests`](tests) | Automated tests |

Setup steps are in [docs/SETUP.md](docs/SETUP.md). Market data is not included because the providers' terms may not allow sharing it, so tests that need the sample price files will fail until you supply your own data.

Built with the help of AI coding tools; reviews of critical modules are logged in [REVIEW_LOG.md](REVIEW_LOG.md). Third-party notices are in [NOTICE](NOTICE).
