#!/usr/bin/env bash
# Resumable Tier 1 (Coinbase) acquisition. Safe to re-run after any interruption:
# completed series are skipped via data/manifest.json; partial segments are re-fetched.
cd "$(dirname "$0")/.." || exit 1
LOG=data/logs/tier1.log
mkdir -p data/logs
for tf in 1d 1h 5m 1m; do
  echo "$(date -u +%FT%TZ) == $tf start" >> "$LOG"
  .venv/bin/python -W ignore -m quant_ai.data acquire --tier 1 --timeframe "$tf" \
    --budget-gb 2 --max-requests 40000 --resume 2>&1 \
    | grep -E '^\{"bytes_on_disk|Error|Traceback' >> "$LOG"
done
echo "$(date -u +%FT%TZ) == ALL DONE" >> "$LOG"
