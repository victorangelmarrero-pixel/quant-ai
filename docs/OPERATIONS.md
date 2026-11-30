# Phase 7 paper worker operations

Run commands from the repository root with the project’s `.venv`. The worker uses Python, local files, the public Coinbase Exchange API and the allowlisted Robinhood market-data GET client. The `phase7` extra provides Robinhood signing and the collector reads its credentials from macOS Keychain. The worker runs without Ollama, Claude or Codex.

## Prepare and check

```sh
ROOT=data/paper/phase7
FEED=data/paper/phase7-feed
.venv/bin/python -m quant_ai.phase7 feed --feed "$FEED"
.venv/bin/python -m quant_ai.phase7 readiness --root "$ROOT" --feed "$FEED"
```

The feed refresh checks both symbols before publishing either file. Each Parquet replacement is atomic. If a process stops between replacements, the next refresh can finish publishing the pair. Consumers require both files to cover the same completed hour. Coinbase revisions, gaps and failed requests leave the previously accepted data in place. The feed starts with the required warm-up plus 24 hours and caps each file at 720 rows. Use a fresh directory for a later experiment. Keep the original feed with the original checkpoint for reporting and audit.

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

The LaunchAgent wraps the Python worker with `caffeinate -i` to prevent idle system sleep while the worker runs. Keep the machine powered, awake, connected and logged in for the window. Display sleep is fine. Lid closure, manual sleep, logout, reboot, network loss and loss of power can interrupt sampling. The agent starts on login. Keychain must be unlocked and available to the agent for unattended Robinhood GETs. A persistent Robinhood authorization or rate-limit stop requires operator review and a worker restart after the underlying issue is resolved.
