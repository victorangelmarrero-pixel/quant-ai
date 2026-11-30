# Quant AI

Local-first quantitative trading research platform. Deterministic Python does all
calculation; the default runtime uses zero external AI tokens. Research and paper
trading only until separately authorized. Not financial advice.

## Setup
```bash
/opt/homebrew/bin/python3.12 -m venv .venv
.venv/bin/pip install -e '.[dev]'
.venv/bin/pytest && .venv/bin/ruff check .
```
Market data (free, keyless; small defaults):
```bash
.venv/bin/python -m quant_ai.data update --days 5   # watchlist in config/watchlist.toml
.venv/bin/python -m quant_ai.data status
.venv/bin/pytest -m live                            # optional live smoke test (network)
```
Scan the cached market (no network, no AI; add `--refresh` to update data first):
```bash
.venv/bin/python -m quant_ai.scanner scan --top 10      # ranked research candidates (heuristic)
.venv/bin/python -m quant_ai.scanner scan --all --dry-run --timeframes 1h,1d
```
## Offline backtesting

```bash
.venv/bin/python -m quant_ai.backtest run --symbols SPY QQQ --timeframe 1d --position-usd 15
.venv/bin/python -m quant_ai.backtest validate --symbols SPY --timeframe 1d
.venv/bin/python -m quant_ai.backtest anomalies --timeframe all
.venv/bin/python -m quant_ai.backtest smallaccount --symbols BTC/USD --timeframe 1h --json
.venv/bin/python -m quant_ai.backtest leverage --symbols SPY BTC/USD --timeframe 1d --profile all
```

The default account starts at $100. Use `--as-of` for an ISO 8601 cutoff, `--data-dir` for an
alternate cache, and `--json` for audit rows and statistics. Each report states data provenance,
coverage and survivorship bias. The short cache is suitable for exercising research mechanics.
The default verdict is **NO SUPPORTED PROFITABILITY CLAIM**.

Status and next steps: `PROJECT_STATE.md`. Design: `ARCHITECTURE.md`.

### Phase 5 offline portfolio research

```bash
python -m quant_ai.portfolio plan --capital 100 --profile aggressive --as-of 2026-11-27T18:00:00Z
python -m quant_ai.portfolio plan --capital 100 --assume-edge-bps day_trading=250 --json
python -m quant_ai.backtest adaptive-exits --symbols SPY --timeframe 1d --json
python -m quant_ai.risk kill-switch status
python -m quant_ai.risk kill-switch engage
python -m quant_ai.risk kill-switch reset --confirm RESET-RISK-KILL-SWITCH
```

These commands use cached data and simulated costs. The planner defaults to 1× and
keeps the full allocation in cash when no candidate has a positive validated edge.
The style assumption is an explicit hypothetical gross-return input. Risk decisions
and the kill switch persist in the selected data directory.

## Dashboard (Phase 6B)
Local, dark-themed Streamlit + Plotly terminal over read-only research outputs and an isolated simulated paper account.

```bash
pip install -e ".[dashboard]"      # streamlit + plotly (free, local)
scripts/run_dashboard.sh           # http://127.0.0.1:8501 ; stop with Ctrl-C
```
- Modes: **Backtest** (historical research outputs), **Paper** (simulated account in `data/paper/`, no broker), **Live** (visibly locked; `paper.LIVE_ENABLED` is a constant `False`).
- Pages: Overview, Paper Trading, Strategy Lab, Opportunities (scanner + candlestick asset detail), Trade History, Capital (deposits, TWR/MWR, hypothetical projections), Risk Center, System Health.
- It reads `data/reports/*/results.json`, `data/manifest.json`, research snapshots and the risk journal **read-only**; it never opens `quant.duckdb`, never writes research data, and never changes the kill switch.
- Optional delayed Yahoo quotes (free) refresh every 60 s in Paper mode and can be toggled off. Free data is never labelled real-time.
- Paper v1 limits: long-only, 1x, manual orders, assumed 8 bps/side costs, fail-closed on stale data / kill switch / insufficient cash. Quant AI does not auto-trade (no validated edge). Phase 7 wires validated engine decisions and broker verification.

## Trading terminal (Phase 6C)
Professional React/TypeScript terminal (Vite, Tailwind, TradingView Lightweight Charts, Plotly) on a local FastAPI service.
```bash
pip install -e ".[terminal]" && scripts/run_terminal.sh     # http://127.0.0.1:8765
```
Terminal (candlesticks, watchlist, order ticket, positions/orders/activity), Strategy Lab, Portfolio, Risk, System. Paper mode uses the
isolated simulated account; Live is locked; research data is read-only. Details, licences and limits: `docs/TERMINAL.md`; screenshots: `docs/screenshots/`.
The Streamlit dashboard remains as an internal diagnostic tool (`scripts/run_dashboard.sh`).
