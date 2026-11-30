#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

snapshot=data/snapshots/coinbase-phase6d
yahoo=data/snapshots/yahoo-20261129T223957Z
python=.venv/bin/python
job=${1:-}
case "$job" in
  evaluation)
    name=phase6d-coinbase-evaluation-full
    command=(evaluate --snapshot "$snapshot")
    ;;
  yahoo)
    name=phase6d-yahoo-diagnostic-full
    command=(yahoo-diagnostic --snapshot "$yahoo" --prior data/reports/yahoo-evaluation)
    ;;
  account)
    pair=${2:-}
    name=phase6d-coinbase-account-full
    command=(account --snapshot "$snapshot" --spy-snapshot "$yahoo" --resume)
    if [[ -n "$pair" ]]; then
      [[ "$pair" =~ ^[A-Z0-9]+/USD$ ]] || exit 2
      name+="-${pair%/USD}"
      command+=(--symbol "$pair")
    fi
    ;;
  *)
    echo "Usage: $0 {evaluation|yahoo|account [SYMBOL/USD]}" >&2
    exit 2
    ;;
esac
out="data/reports/$name"
log="data/logs/$name.log"
pidfile="data/logs/$name.pid"
mkdir -p data/logs data/reports
if [[ -s "$out/results.json" ]]; then
  echo "Complete: $out/results.json"
  exit 0
fi
if [[ -s "$pidfile" ]]; then
  read -r previous_pid < "$pidfile"
  if [[ "$previous_pid" =~ ^[0-9]+$ ]] && kill -0 "$previous_pid" 2>/dev/null; then
    if ps -p "$previous_pid" -o command= 2>/dev/null | grep -Fq -- "$out"; then
      echo "Already running: $previous_pid ($log)"
      exit 0
    fi
    if ! ps -p "$previous_pid" -o command= >/dev/null 2>&1; then
      echo "Cannot inspect existing PID $previous_pid; verify it on the host before resuming." >&2
      exit 1
    fi
  fi
fi
nohup "$python" -u -m quant_ai.research "${command[@]}" --out "$out" </dev/null >>"$log" 2>&1 &
pid=$!
printf '%s\n' "$pid" > "$pidfile"
echo "Launched $name as PID $pid. Log: $log"
