#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

if [[ "${1:-}" == "--detach" ]]; then
  shift
  if [[ " $* " != *" --authorize-paper "* || " $* " == *" --dry-run "* ]]; then
    echo "Detached mode needs explicit --authorize-paper. Run dry simulations in the foreground." >&2
    exit 2
  fi
  mkdir -p data/logs
  nohup .venv/bin/python -u -m quant_ai.phase7 run "$@" </dev/null >>data/logs/phase7-paper.log 2>&1 &
  pid=$!
  echo "Paper scheduler PID $pid. Log: data/logs/phase7-paper.log"
else
  exec .venv/bin/python -u -m quant_ai.phase7 run "$@"
fi
