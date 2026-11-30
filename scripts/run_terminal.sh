#!/usr/bin/env bash
# Launch the Quant AI trading terminal (React frontend + local FastAPI). Opens http://127.0.0.1:8765
# Bound to localhost only. Read-only over research outputs; paper account is simulated; live trading is disabled.
#   scripts/run_terminal.sh            build the frontend if needed, then serve
#   scripts/run_terminal.sh --rebuild  force a frontend rebuild
#   PORT=9000 scripts/run_terminal.sh  choose another port
cd "$(dirname "$0")/.." || exit 1
PORT="${PORT:-8765}"
if [ "$1" = "--rebuild" ] || [ ! -f frontend/dist/index.html ]; then
  command -v npm >/dev/null || { echo "npm is required once to build the frontend (brew install node)"; exit 1; }
  (cd frontend && { [ -d node_modules ] || npm install --no-audit --no-fund; } && npm run build) || exit 1
fi
echo "Quant AI terminal: http://127.0.0.1:${PORT}   (Ctrl-C to stop)"
exec .venv/bin/python -W ignore -m uvicorn quant_ai.api.app:app --host 127.0.0.1 --port "$PORT" --log-level warning
