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
Status and next steps: `PROJECT_STATE.md`. Design: `ARCHITECTURE.md`.
