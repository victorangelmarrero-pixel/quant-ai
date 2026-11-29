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
