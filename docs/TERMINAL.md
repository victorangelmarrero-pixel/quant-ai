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
`src/quant_ai/api/` (FastAPI, reason translations) · `frontend/src/` (`pages/Terminal|StrategyLab|Portfolio|Risk|System|PaperLab`, `components/`, `state.tsx`).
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
