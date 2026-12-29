# Quant AI Trading Terminal (Phase 6C)

A local, original-identity trading terminal: React + TypeScript + Vite + Tailwind, TradingView Lightweight Charts for
price charts, Plotly for quantitative analytics, and a small FastAPI service in front of the existing Python engine.
The Streamlit dashboard (`scripts/run_dashboard.sh`) is kept unchanged as an internal diagnostic tool.

## Start it
```bash
pip install -e ".[terminal]"        # fastapi + uvicorn (free)
scripts/run_terminal.sh             # builds the frontend on first run (needs Node once), serves http://127.0.0.1:8765
```
Dev mode with hot reload: `scripts/run_terminal.sh` in one terminal (API on 8765), `cd frontend && npm run dev` in another (port 5173, proxies `/api`).
The terminal keeps working with no Claude or Codex session running.

Screenshot/demo workspace (never touches real data; labelled DEMONSTRATION DATA):
```bash
.venv/bin/python scripts/make_demo_workspace.py /tmp/qa-demo
QUANT_AI_DATA_DIR=/tmp/qa-demo scripts/run_terminal.sh
```

## Safety properties (tested in `tests/test_api.py`)
- API binds to 127.0.0.1, rejects foreign `Host` headers (DNS rebinding) and writes without `X-Quant-Local: 1`.
- There is no live, broker, withdrawal or transfer route. `paper.LIVE_ENABLED` is a constant `False`; the Live mode shows a locked state.
- Research outputs, snapshots, the acquisition manifest and the risk journal are opened read-only. `quant.duckdb` is never opened.
- Only the isolated simulated account (`data/paper/`) is written, and only by explicit user actions. Deposits are recorded, never initiated.
- Orders fail closed (stale/unavailable data, engaged kill switch, shorts, leverage, insufficient cash, bad stops). Refusals show plain-language reasons with the original code in expandable details.
- Missing metrics render as "—" (unavailable), never as zero. Demo data is labelled.
- S&P 500 total return: computed by the API from Yahoo-recorded dividends reinvested at the ex-date close (close-to-close, no taxes) and labelled as such;
  the research run's own SPY benchmark is price-only and is labelled "price only".

## Layout
`src/quant_ai/api/` (FastAPI, reason translations) · `frontend/src/` (`pages/Terminal|StrategyLab|Portfolio|Risk|System|PaperLab|TradeTracker`, `components/`, `state.tsx`).
Design tokens live in `frontend/tailwind.config.js` and `src/index.css` (flat panels, 1px borders, 12.5px base type, tabular numerals, one accent colour).
Panels: bottom panel and right column are draggable (sizes persist in localStorage) and collapsible.

## Licences and attribution (all free for this local use)
| Component | Licence |
|---|---|
| React, react-dom, Vite, Tailwind CSS, Plotly.js (`plotly.js-dist-min`), FastAPI | MIT |
| TypeScript, **TradingView Lightweight Charts™** | Apache-2.0 (Lightweight Charts requires the attribution notice and link to tradingview.com; shown in the chart corner, the status bar and `NOTICE`) |
| Uvicorn | BSD-3-Clause |
| Streamlit (diagnostic dashboard only) | Apache-2.0 |
Inter/JetBrains Mono are only *named* in the font stack; no font files are bundled (system fonts are used if absent).
Inspiration from TradingView, Robinhood Legend and Interactive Brokers is limited to general layout principles; no proprietary assets, names or interfaces are copied.

## Known limitations
- Per-trade backtest ledgers and per-strategy equity curves are not exported by the research engine yet, so those views show honest empty states.
- Free Yahoo quotes are unofficial and ~15 minutes delayed; Coinbase intraday history comes from the live acquisition store (read-only parquet).
- Equity intraday times are shown in US/Eastern, crypto in UTC. No news, earnings or order-book data.
- No frontend unit-test runner is configured; verification is `npm run build` (strict TypeScript), the Python API tests, and headless-Chrome screenshots in `docs/screenshots/`.


## Paper Lab

Paper Lab reads Phase 7 portfolios, equity curves, fill reasons and quote sources, benchmarks, quote comparisons and heartbeat through GET endpoints under `/api/phase7/`. It reads the official paper directory by default. Set `QUANT_AI_PHASE7_ROOT` to an isolated rehearsal directory to view **SIMULATED REHEARSAL** results. Use `phase7 report --save` with the existing report arguments to publish benchmarks for the current checkpoint. If the checkpoint advances, the comparison stays unavailable until a matching report is saved.

The separate collector uses the read-only Keychain credential with a GET-only market-data allowlist. The Terminal reads its local cache. For supervisor verification, run `python -m quant_ai.phase7 quotes --once` from the repo with the project environment active. Successful stdout contains only symbols and bid/ask prices. See [Phase 7 plan](PHASE7_PLAN.md) for credential setup and live verification limits.

## En vivo

The default page (`#live`) follows every paper test in one place: net and gross results, Vela charts with simulated fills and discarded signals, each strategy's conditions per coin, decisions by hour, a month and day calendar, and a comparison of versions. It refreshes itself and is read-only: `/api/follow` opens no journal and writes nothing.

- Any `data/paper/<folder>` with a `schedule.json` or `state.json` appears by itself. `config/live_tests.toml` only gives it a name, description and position. A run with a new state format needs an adapter like `api/live_trend.py`.
- Hourly runs save only cumulative rejection counts, so `api/live_replay.py` replays the engine for the last completed hour in a low-priority process while the page is open. The page says whether the replay matches the saved fills and counts. The replay needs the same rules that started the run, and gets slower as the run grows.
- Each panel says whether its figures were saved by the run (`Guardado por el bot`), rebuilt by the replay (`Reconstruido`) or simulated. `/api/follow/studies/{id}` serves the discard reasons of a study's `signals.parquet`, without any signal that starts or ends on or after `history_visible_until`.
- The simulated-history calendar hides every trade closed on or after `history_visible_until`. Keep that date until the one-time comparison is finished.

## Gráficas (prueba)

This trial page (`#coin-charts`) charts each coin of the crypto paper run with [Vela](https://velacharts.dev) and marks the simulated fills on the hourly candles. It names the bot variant and account of every fill, and filters by both. It reads `state.json` and the feed files through `/api/coin-charts`, takes no journal lock and writes nothing. Times are in `America/Puerto_Rico`. Vela's license requires its on-chart mark to stay visible.

## Trade Tracker

Open **Trade Tracker** from the Terminal watchlist sidebar or the top navigation. The table shows open and closed simulated trades with equal visibility for wins and losses. Search by trade ID, asset, or reason. Filter by portfolio, starting capital, strategy, asset, direction, outcome, source, and UTC entry date. Click a column header to sort all matches, and expand a row to inspect entry and exit fills, quote provenance, itemized costs, balances, configuration and the linked journal records with their hashes. UTC is the default display zone. The Puerto Rico option uses `America/Puerto_Rico` and applies to the timestamps in the tracker. Entry date filters and exports always use UTC.

Forward paper, simulated rehearsal and historical backtest each have their own summary over all matching rows. Net P&L and win rate use closed trades. Recorded costs include costs already incurred on open trades. A completed worker checkpoint supplies the source for existing Phase 7 records. Standalone journals need explicit `source` values on fills and unique trade IDs across sources. The research engine does not currently emit historical per-trade journal records, so the backtest view is empty unless a labeled journal supplies them.

On an intraday Terminal chart, choose a source and portfolio under **Phase 7 executions**. BUY and SELL symbols show simulated execution prices and timestamps. Stop and take-profit fills have distinct markers, with entry and exit points joined when both fall within the loaded chart data. Hover for execution details or click to pin the tooltip and open that trade in the tracker. The daily chart offers a switch to 1H for exact intraday placement. For bar-based exits, the plotted time is the recorded simulation timestamp.

The tracker and chart use read-only GET endpoints under `/api/phase7/`.

| Path | Result |
|---|---|
| `/trades` | Filtered rows, pagination, filter options and totals per source. Query keys are `portfolio`, `capital`, `strategy`, `asset`, `start`, `end`, `direction`, `outcome`, `source`, `q`, `sort`, `order`, `page`, and `limit`. Dates are inclusive, and timestamp bounds require an explicit offset. |
| `/trades/{trade_id}` | Linked opening accounting, signals and observations, orders, fills, tick accounting and recorded adaptive bracket updates. A protective exit may have no separate strategy signal. |
| `/trades/export?format=csv\|json` | All matching trade rows in the selected sort order, with source labels. JSON also includes per-source totals and the journal head. |
| `/trades/markers?asset=BTC%2FUSD` | Exact simulated executions, optionally narrowed by `portfolio` and `source`. |
| `/verify` | Journal hash-chain and anchor status, plus reconciliation against the worker checkpoint and portfolio mirrors when available. The tracker compares the verified head to its current list. |

For relocated journals or anchors, set `QUANT_AI_PHASE7_JOURNAL_DIR` and `QUANT_AI_PHASE7_ANCHORS_DIR` to match the worker's paths. The default journal is in the `journal/` subdirectory of `QUANT_AI_PHASE7_ROOT` or the default Phase 7 root. The API refuses trade reads when a verified chain has a pending or inconsistent worker checkpoint.
