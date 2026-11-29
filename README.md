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
Status and next steps: `PROJECT_STATE.md`. Design: `ARCHITECTURE.md`.
