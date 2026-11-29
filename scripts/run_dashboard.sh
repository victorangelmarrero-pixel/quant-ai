#!/usr/bin/env bash
# Launch the local dashboard (read-only over research outputs). Opens http://localhost:8501
cd "$(dirname "$0")/.." || exit 1
exec .venv/bin/python -m streamlit run src/quant_ai/dashboard/app.py \
  --server.address 127.0.0.1 --server.headless true --browser.gatherUsageStats false "$@"
