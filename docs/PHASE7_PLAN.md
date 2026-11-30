# Phase 7 paper experiment preparation

The official seven-day experiment requires a separately authorized start. The local worker is an offline simulator with no broker, deposits, leverage, LLM or paid API.

- Freeze the strategy variants, snapshot identity, observed-bar cadence, costs, date boundaries and configuration digest before starting. Give every variant independent $100, $250, $500, $1,000 and $5,000 portfolios on one shared completed market-data clock. Mark unvalidated sleeves EXPERIMENTAL. The validated sleeve holds cash when it has no qualifying evidence.
- Run one deterministic Python scheduler. Evaluate strategy features from the prefix visible at each decision, use a later bar for simulated execution and preserve per-portfolio sizing, cash and liquidity constraints. Reject stale or incomplete inputs, kill-switch states other than clear and any risk denial or exception.
- Persist paper-compatible isolated JSON ledgers, equity and trade reasons with a last-processed timestamp and health heartbeat under `data/paper/phase7/`. Use atomic checkpoints and deterministic event identities to permit restart without double fills. Validate processing order and trade accounting in simulated time.
- Report each sleeve against same-window cash, dividend-reinvested SPY and eligible crypto buy-and-hold. Require matching completed benchmark timestamps and expose coverage failures. Treat seven days as operational evidence.

Never run the official experiment as part of Phase 6D. Deleting a checkpoint is unnecessary for a rehearsal. Use a separate simulation directory.

## Implemented rehearsal surface

- The shared cadence is hourly UTC on local BTC/USD and ETH/USD. The worker covers two parameter candidates for each of momentum, trend following and mean reversion with fixed and trailing-ATR exits. Twelve variants × five capitals plus five validated cash books give 65 portfolios. Longer-term and daily strategies require a separate registered paper experiment. Each experimental book requests 15% of its starting capital per position and runs the existing aggressive risk engine, using the explicit 500 bps hypothetical edge input for these sleeves. Existing loss, liquidity, spread, participation, order-minimum and cost gates still apply. Pricing uses modeled 60 bps fees, 15 bps half-spread, 15 bps slippage and $0.05 fixed friction per side.
- The feed producer is external to the worker. Place `BTC-USD.parquet` and `ETH-USD.parquet` in a local feed directory with the repository's UTC OHLCV schema. Supply a fixed warm-up prefix covering at least 30 hourly bars and the longest registered strategy lookback before the start, whichever is larger. Append or atomically replace each file while preserving every previously accepted bar. The worker requires each completed hourly bucket on both instruments and verifies the accepted prefix digest on every tick. Engine fills are queued from causal signals and recorded from the next simulated open or bracket event once that bar is visible. These are simulated fills.
- Official scheduling requires an explicit future, UTC-hour-aligned start, `--authorize-paper`, local `data/paper/phase7/kill_switch.json` with state `clear`, and an independently clear repository risk kill switch. Any unavailable input pauses all portfolios. An unprocessed hourly slot outside its ten-minute arrival window blocks the run and cannot be replayed later as a fresh observation. Same-slot restart is idempotent, and the worker lock prevents concurrent writers.
- `state.json` is authoritative for all portfolios. The worker exports separate `portfolios/<id>.json` ledgers and `health.json`. Every book records fills, reasons, current positions, closed trades and completed equity. The report computes cash-flow-free net return, drawdown, trade count, modeled execution costs and comparison excess returns. SPY uses completed close marks and dividend reinvestment. BTC, ETH and equal-weight use price-only marks over the exact simulated window.

The following rehearsal accepts historical Parquet files in a scratch location. It never creates or updates official state:

```bash
bash scripts/run_phase7.sh --dry-run --root /tmp/phase7-rehearsal/book \
  --feed /tmp/phase7-rehearsal/feed --start 2026-11-25T20:00:00Z \
  --as-of 2026-11-25T21:00:00Z --as-of 2026-11-25T22:00:00Z
.venv/bin/python -m quant_ai.phase7 report --root /tmp/phase7-rehearsal/book \
  --feed /tmp/phase7-rehearsal/feed --spy-snapshot data/snapshots/yahoo-20261129T223957Z
```

The scratch book requires its own `kill_switch.json` with state `clear`. With an authorized future start and prepared feed, `scripts/run_phase7.sh --detach` passes the run arguments to the nohup worker and appends to `data/logs/phase7-paper.log`. The Phase 7 checkpoint ships without an official schedule or switch file.

A real-data rehearsal covered both simulated ticks, exported 65 separate portfolios, and returned a matched SPY total-return comparison. Controlled synthetic tests also exercised next-open entry, bracket exit, ledger reconciliation, idempotent resume, revised data, stale data, kill switch and a risk-engine exception. No official files or schedules were created. The current validated books implement the no-qualifying-evidence state. Any future validated strategy needs a versioned evidence import that matches its parameters, instruments, timeframe, cost assumptions and availability cutoff.
