# Architecture

Src layout, one package `src/quant_ai`, added only when a phase needs it.

| Module | Phase | Role |
|---|---|---|
| `config` | 1 | Immutable pydantic settings, safe defaults |
| `modes` | 1 | Trading modes + guarded transitions (live needs explicit token) |
| `data/` | 2 | Providers, validation, cache (Parquet/DuckDB) |
| `strategies/`, `indicators/` | 3 | Baseline strategies (trend, mean reversion, momentum) |
| `research/` | 4 | Backtest, walk-forward, Monte Carlo |
| `risk/`, `portfolio/` | 5 | Fail-closed risk engine, sizing, optimization |
| `broker/` | 5-7 | PaperBroker, RobinhoodReadOnlyBroker, RobinhoodExecutionBroker (disabled) |
| `dashboard/` | 6 | Streamlit + Plotly |
| `ai/` | 8 | Optional local Ollama explanations (never authoritative) |

## Principles
- Deterministic core; zero AI tokens by default (ECO mode).
- Risk engine is independent of any model and fails closed.
- No mode transitions into live-capable operation without explicit confirmation; no autonomous live trading exists.
- Data is never fabricated; live/delayed/historical/simulated are labelled.
- No Docker, Redis, or servers in v1. Embedded DuckDB + Parquet files.

## Decisions
- D1: Python 3.12 venv; pandas 3 / numpy 2 / pydantic 2.
- D2: Foundation installs only numpy, pandas, pydantic, pytest, ruff. DuckDB, pyarrow, Streamlit, Plotly, SciPy, scikit-learn, CCXT arrive with the phase that needs them.
- D3: TA-Lib deferred: needs a C library; decide in Phase 3 (pure pandas/numpy indicators are likely sufficient and easier to audit).
