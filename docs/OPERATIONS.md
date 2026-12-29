# Phase 7 paper worker operations

Run commands from the repository root with the project’s `.venv`. The worker uses Python, local files, the public Coinbase Exchange API and the allowlisted Robinhood market-data GET client. The `phase7` extra provides Robinhood signing and the collector reads its credentials from macOS Keychain. The worker runs without Ollama, Claude or Codex.

## Prepare and check

```sh
ROOT=data/paper/phase7
FEED=data/paper/phase7-feed
.venv/bin/python -m quant_ai.phase7 feed --feed "$FEED"
.venv/bin/python -m quant_ai.phase7 readiness --root "$ROOT" --feed "$FEED"
```

The feed refresh checks both symbols before publishing either file. Each Parquet replacement is atomic. If a process stops between replacements, the next refresh can finish publishing the pair. Consumers require both files to cover the same completed hour. The feed starts with the required warm-up plus 24 hours and caps each file at 720 rows. Use a fresh directory for a later experiment. Keep the original feed with the original checkpoint for reporting and audit.

Coinbase hourly and Yahoo hourly and daily refreshes keep accepted bars immutable. Re-fetched bars may differ from accepted values by up to 25 bps for open and close, 100 bps for high and low, and 50% for volume, measured against the accepted value. Accepted zero volume requires zero on re-fetch. Larger changes, corporate-action changes, missing accepted timestamps and failed requests block publication. A tolerated revision emits a warning and appends a per-series record to `revisions.jsonl` in the feed directory.

Readiness emits JSON and exits 0 when all required checks pass or 1 otherwise. Check within ten minutes of a UTC hour boundary. The gate expects the latest completed hour in both files, Robinhood receipts for both assets within 60 seconds, verifiable journal and reconciled portfolios, both kill switches clear, an intact risk database, at least 256 MiB free on each destination filesystem, and an available worker lock. A dashboard failure is a warning. Use `--skip-robinhood-probe` to skip the authenticated GET. The quote freshness check still applies. A fresh experiment has no journal or portfolio mirrors until its first commit. A running worker holds the lock and will cause the duplicate-worker check to fail.

## Start, stop and restart

Set the official `START` to a separately authorized future UTC hour in `YYYY-MM-DDTHH:00:00Z` format. The local kill switch at `$ROOT/kill_switch.json` must explicitly contain `{"state":"clear"}`. The repository risk switch and risk database must also pass their checks.

```sh
.venv/bin/python -m quant_ai.phase7 run --root "$ROOT" --feed "$FEED" \
  --authorize-paper --start "${START:?Set the authorized UTC start}"
```

For an isolated paper root, omit `--authorize-paper`. Omitting `--start` there schedules the next UTC hour as the start, with the first tick one hour later. An official restart uses the same root and feed with `--authorize-paper`. The persisted schedule supplies the start. If you specify it again, it must match. Older checkpoints require a fresh experiment root for the new cost model and schedule.

Stop a foreground worker with Ctrl-C or send SIGTERM to that worker's PID. To use the LaunchAgent after authorization, call the following commands from a logged-in macOS user session.

```sh
scripts/launchd/install "${START:?Set the authorized UTC start}"
scripts/launchd/status
/bin/launchctl kickstart -k "gui/$(id -u)/com.quantai.phase7"
scripts/launchd/uninstall
```

`kickstart -k` restarts a loaded agent. `uninstall` stops it and removes the installed plist. Reinstall with the persisted start to resume a stopped schedule. The worker remains idle after the final tick and continues to publish a `complete` heartbeat. Use `scripts/launchd/install --render "$START" /tmp/quantai-phase7.plist` to render and lint a plist for inspection without installing it.

During the window the worker refreshes hourly, polls quotes roughly every 25 seconds and retries failures within the tick's ten-minute arrival window. A quote outage allows `ASSUMED` pricing when the feed and risk gates pass. A missed hour blocks subsequent ticks in that experiment. Restart repairs a pending journal commit and missing portfolio mirrors, and leaves existing event IDs and anchors intact. Preserve the blocked run for audit and use a separately authorized fresh schedule for a new experiment.

## Monitor and audit

```sh
cat "$ROOT/health.json"
tail -f data/logs/phase7-worker.log
.venv/bin/python -m quant_ai.phase7 journal verify --root "$ROOT"
.venv/bin/python -m quant_ai.phase7 reconcile --root "$ROOT"
.venv/bin/python -m quant_ai.phase7 journal export --root "$ROOT" --format json
```

Use the same custom `--journal-dir` and `--anchors-dir` on run and audit commands if you override either default. Health timestamps are UTC. A heartbeat can be delayed while a request or tick is in progress. If the host wakes after the arrival window, check the last committed `as_of` and the block reason. The operational log rotates at 1 MiB with three backups. The LaunchAgent keeps a backup of each bootstrap stream and rotates it on launch at 1 MiB. Official quote JSONL lives in `data/quotes/` and rolls by UTC date, retaining the current day and nine prior dates. Isolated runners log under their own `ROOT/logs` and `ROOT/quotes`. The journal and anchors remain append-only. [Audit integrity and recovery](AUDIT_INTEGRITY.md)

## macOS availability

The LaunchAgent wraps the Python worker with `caffeinate -i` to prevent idle system sleep while the worker runs. Keep the machine powered, awake, connected and logged in for the window. Display sleep is fine. Lid closure, manual sleep, logout, reboot, network loss and loss of power can interrupt sampling. The agent starts on login. Keychain must be unlocked and available to the agent for unattended Robinhood GETs. A 401 gets one fresh signed attempt. A persistent 401 or a 429 starts a 1, 5, 15 or 60 minute cooldown, escalating on repeated failures and resetting on success. A 403 stops Robinhood polling requests until the client is restarted.

## Resilient crypto paper experiment

`crypto-multi` runs for 28 days on BTC, ETH, SOL, XRP, DOGE, ADA, LINK and LTC against USD. It uses the same paper costs and portfolio policy as the original crypto run. Its root is `data/paper/phase7-multi` and its Coinbase feed is `data/paper/phase7-multi-feed`. Quotes, logs, journal and anchors live under the new root. Create its `kill_switch.json` with `{"state":"clear"}` and check the repository risk switch and database before starting. Set `START` to an authorized future UTC hour for the first run.

```sh
.venv/bin/python -m quant_ai.phase7 feed --market crypto-multi
.venv/bin/python -m quant_ai.phase7 readiness --market crypto-multi
.venv/bin/python -m quant_ai.phase7 run --market crypto-multi \
  --authorize-paper --start "${START:?Set the authorized UTC start}"
.venv/bin/python -m quant_ai.phase7 journal verify --market crypto-multi
.venv/bin/python -m quant_ai.phase7 reconcile --market crypto-multi
.venv/bin/python -m quant_ai.phase7 report --market crypto-multi --spy-snapshot "$SPY_SNAPSHOT" --save
```

After an outage, the worker commits each completed hour in sequence with bars visible through that hour. A tick admitted more than ten minutes after its boundary uses `ASSUMED` execution prices. The checkpoint lists those hours and health and reports count them under `late_hours`. The kill switches, risk database, disk space and hourly coverage are checked for each commit.

The feed keeps accepted bars immutable and audits changes within 100 bps for open and close, 300 bps for high and low, and 50% for volume. When a later Coinbase bar confirms an interior gap of up to three hours, the feed publishes flat bars at the preceding close with zero volume and records them in `gaps.jsonl`. It waits for the latest completed candle or for a later candle to confirm the gap. Larger interior gaps block publication.

The LaunchAgent commands accept `--multi` for `com.quantai.phase7multi`. Use `scripts/launchd/install --multi --render "$START" /tmp/quantai-phase7multi.plist` to render an inspection copy. An authorized installation uses `scripts/launchd/install --multi "$START"`. Use `scripts/launchd/status --multi` and `scripts/launchd/uninstall --multi` for that agent.

## Crypto $1,500 paper experiment

`crypto-1500` runs the `crypto-multi` Coinbase USD pairs except LTC for 28 days and catches up one completed hour at a time. Each strategy starts with a simulated $10,000 balance and may size a position up to $1,500. Executions use completed hourly bars and assumed costs. The entry gate requires net target gain to exceed net stop loss after round-trip costs.

The model charges 12 bps per side (Binance.US 2 fee, plus assumed 5 half spread and 5 slippage). The abnormal-spread screen keeps the 190 bps reference of `crypto-multi`. Rules are fixed in `docs/crypto_1500_preregistration.md`. The `EXCHANGE_COST_UNCONFIRMED` flag in `phase7/profiles.py` makes the worker refuse an authorized run. Readiness checks the Coinbase feed and existing risk controls. This worker has no quote collector.

The root is `data/paper/phase7-1500` and the feed is `data/paper/phase7-1500-feed`. The worker keeps its own paper switch, logs, journal and anchors under its root. Pass `--market crypto-1500` to `feed`, `readiness`, `run`, `journal`, `reconcile` and `report`. For rehearsal, pass `--dry-run` with a separate root, `--start` and the simulated `--as-of` hours.

Render the LaunchAgent with `scripts/launchd/install --1500 --render "$START" /tmp/quantai-phase7-1500.plist`. Set an authorized future UTC start and use `scripts/launchd/install --1500 "$START"`. The `status` and `uninstall` scripts also accept `--1500`.

## BTC 200-day trend paper runs

`phase7/trend200.py` keeps two $1,500 paper books, the preregistered 200-day rule and the same rule with a 15% stop, in `data/paper/btc-trend200`. Rules are fixed in `docs/btc_trend200_live_preregistration.md`. LaunchAgent `com.quantai.btctrend200` starts `python -m quant_ai.phase7.trend200 run-if-due` every hour at minute 15. It does its work twice a day, after 00:00 and 12:00 UTC, retries hourly after a failure, and otherwise exits at once. It rebuilds the ledger from accepted hourly bars, so missed days are recovered. It has no broker, quote or order code and no kill switch: unload the agent to stop it.

## Equity and ETF worker

Use a separate, explicitly authorized NYSE start date. The equity worker uses free,
unofficial Yahoo data. It needs no broker connection or credentials. Only the worker's
local paper switch and a healthy, clear repository risk database authorize simulation.

```sh
EQUITY_FEED=data/paper/phase7-equity-feed
export PYTHONPATH=src
.venv/bin/python -m quant_ai.phase7 equity-feed --feed "$EQUITY_FEED"
.venv/bin/python -m quant_ai.phase7 readiness --market equity --feed "$EQUITY_FEED"
.venv/bin/python -m quant_ai.phase7 run --market equity --feed "$EQUITY_FEED" \
  --authorize-paper --start "${START_DATE:?Set an authorized NYSE date as YYYY-MM-DD}"
```

The default root is `data/paper/phase7-equity`. Before activation, create its
`kill_switch.json` with `{"state":"clear"}` and check the repository risk switch
and database. Readiness checks the NYSE calendar, the Yahoo batch, the journal and
reconciled books, both kill switches, disk space and the worker lock. An empty equity
experiment passes the journal and reconciliation checks. Standalone readiness expects
the session to be open. The runner checks readiness within the first 30 seconds of
the 09:30 ET open (10:30 in Puerto Rico during Eastern standard time and 09:30 during
Eastern daylight time). A holiday, late wake-up or failed opening check defers the
start to the next eligible open. The first successful activation records the actual
UTC start. A restart uses the persisted date and settings. Use `--whole-shares` on
the initial run and its restarts if you want integer sizing. The default is fractional
sizing and fraction access is unverified.

The producer publishes one atomic `yahoo-equity.parquet` containing all nine hourly
series and daily SPY. It stores the UTC receipt time of each newly accepted batch.
The warm-up requires at least 30 consecutive completed
NYSE hourly buckets, including partial final bars. At each decision boundary the
worker requires the exact latest completed regular-session bar for all nine symbols,
observed within 20 minutes of its end. At the opening check it expects the last
completed bar of the preceding session, even across holidays and weekends. Yahoo
receipt time records local availability. Yahoo prices and publication latency remain
indicative and unverified. The runner requests a refresh when an active slot lacks
a timely batch. Refreshing the feed later can restore benchmark or feed coverage.
The official decision history only uses candles admitted by the worker on time.

The worker idles on holidays, weekends and outside regular hours. It can finalize
the closing slot within its 20-minute arrival window. It records each missed slot
as skipped in the hash-chained journal, including gaps discovered on restart.
Skipped candles never affect trades or decisions. If the closing candle is missing,
the simulator flattens at the last accepted same-session close with modeled costs
and flags the fill `STALE_CLOSE_FALLBACK`. That fallback is an accounting assumption.
The window ends seven calendar days after activation in New York time. The report
shows completed NYSE sessions, sessions with observations and accepted/skipped slots.

```sh
.venv/bin/python -m quant_ai.phase7 journal verify --market equity
.venv/bin/python -m quant_ai.phase7 reconcile --market equity
.venv/bin/python -m quant_ai.phase7 report --market equity --feed "$EQUITY_FEED" --save
scripts/launchd/render-equity "$START_DATE" /tmp/com.quantai.phase7equity.plist
```

The journal lives under `journal-equity/` in the equity root. Its anchors live in
`~/Library/Application Support/QuantAI/anchors-equity/`. Use the same paths for
audit commands if you override them. The report uses the stored, dividend-reinvested
daily SPY series from the last completed close at inception to the last completed
close at its endpoint. Equal-weight buy-and-hold uses the first regular-session open
and ending hourly close, when both marks were admitted on time. Missing benchmark
marks are reported as unavailable. If the final daily SPY price is delayed, refresh
the feed and regenerate the report. The LaunchAgent renderer writes and lints an
inspection copy for `com.quantai.phase7equity`.

## Recovery after a reboot and alerts

- `com.quantai.dashboard` keeps port 8765 served: it checks every minute and at login, and does nothing while another process holds the port. To reload the dashboard after a code change, stop the process on 8765 and wait up to a minute.
- `com.quantai.vigia` runs `scripts/vigia.py` every 5 minutes. It only reads: health files, launchd jobs, the dashboard and the battery. It opens a window after three failed checks in a row, at once for 50% and 20% battery without a charger, and repeats after 12 hours. State and logs: `data/vigia/`. When a test ends or is replaced, update `BOTS` in the script, or it will report that bot as stopped.
- Phone alerts are on since 2026-12-25 (Victor agreed). They need `data/vigia/telefono.json` with `{"tema": "<long random topic>"}`. They use ntfy.sh, need no account, and include a delayed message that arrives only if the Mac stops renewing it for 45 minutes. Anyone who knows the topic can read it: treat it as a password.
- FileVault is on, so after a reboot nothing starts until someone logs in to the Mac.
