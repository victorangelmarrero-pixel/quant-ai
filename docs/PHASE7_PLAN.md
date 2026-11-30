# Phase 7 paper experiment preparation

The official seven-day experiment requires a separately authorized start. The scheduler collects public Coinbase candles and read-only Robinhood quotes into local files. Historical rehearsals use local data. It simulates spot fills with virtual capital.

- Freeze the strategy variants, snapshot identity, observed-bar cadence, costs, date boundaries and configuration digest before starting. Give every variant independent $100, $250, $500, $1,000 and $5,000 portfolios on one shared completed market-data clock. Mark unvalidated sleeves EXPERIMENTAL. The validated sleeve holds cash when it has no qualifying evidence.
- Run one deterministic Python scheduler. Evaluate strategy features from the prefix visible at each decision, use a later bar for simulated execution and preserve per-portfolio sizing, cash and liquidity constraints. Reject stale or incomplete inputs, kill-switch states other than clear and any risk denial or exception.
- Persist paper-compatible isolated JSON ledgers, equity and trade reasons with a last-processed timestamp and health heartbeat under `data/paper/phase7/`. Use atomic checkpoints and deterministic event identities to permit restart without double fills. Validate processing order and trade accounting in simulated time.
- Report each sleeve against same-window cash, dividend-reinvested SPY and eligible crypto buy-and-hold. Require matching completed benchmark timestamps and expose coverage failures. Treat seven days as operational evidence.

Never run the official experiment as part of Phase 6D. Deleting a checkpoint is unnecessary for a rehearsal. Use a separate simulation directory.

## Implemented rehearsal surface

- The shared cadence is hourly UTC on local BTC/USD and ETH/USD. The worker covers two parameter candidates for each of momentum, trend following and mean reversion with fixed and trailing-ATR exits. Twelve variants × five capitals plus five validated cash books give 65 portfolios. Longer-term and daily strategies require a separate registered paper experiment. Each experimental book requests 15% of its starting capital per position and runs the existing aggressive risk engine, using the explicit 500 bps hypothetical edge input for these sleeves. Existing loss, liquidity, spread, participation, order-minimum and cost gates still apply. Quote-backed pricing crosses the indicative bid or ask with 15 bps slippage. The assumed model uses 95 bps half-spread plus 15 bps slippage per side. Both use zero explicit fees, with `FEE_SCHEDULE_UNVERIFIED` recorded on each fill.
- The `feed` command and autonomous runner fetch completed Coinbase BTC/USD and ETH/USD hourly candles. They atomically publish `BTC-USD.parquet` and `ETH-USD.parquet` using the repository UTC OHLCV schema and reject revisions to accepted bars. Historical inputs must provide a fixed warm-up prefix covering at least 30 hourly bars and the longest registered strategy lookback before the start, whichever is larger. The worker requires each completed hourly bucket on both instruments and verifies the accepted prefix digest on every tick. Engine fills are queued from causal signals and recorded from the next simulated open or bracket event once that bar is visible. These are simulated fills.
- Official scheduling requires an explicit future, UTC-hour-aligned start, `--authorize-paper`, local `data/paper/phase7/kill_switch.json` with state `clear`, and an independently clear repository risk kill switch. Any unavailable input pauses all portfolios. An unprocessed hourly slot outside its ten-minute arrival window blocks the run and cannot be replayed later as a fresh observation. Same-slot restart is idempotent, and the worker lock prevents concurrent writers.
- `state.json` is authoritative for all portfolios. The worker exports separate `portfolios/<id>.json` ledgers and `health.json`. Every book records fills, reasons, current positions, closed trades and completed equity. The report computes cash-flow-free net return, drawdown, trade count, modeled execution costs and comparison excess returns. SPY uses completed close marks and dividend reinvestment. BTC, ETH and equal-weight use price-only marks over the exact simulated window.

The following rehearsal accepts historical Parquet files in a scratch location. It never creates or updates official state:

```bash
bash scripts/run_phase7.sh --dry-run --root /tmp/phase7-rehearsal/book \
  --feed /tmp/phase7-rehearsal/feed --start 2026-11-25T20:00:00Z \
  --as-of 2026-11-25T21:00:00Z --as-of 2026-11-25T22:00:00Z
.venv/bin/python -m quant_ai.phase7 report --root /tmp/phase7-rehearsal/book \
  --feed /tmp/phase7-rehearsal/feed --spy-snapshot data/snapshots/yahoo-20261129T223957Z --save
```

The scratch book requires its own `kill_switch.json` with state `clear`. See [Operations](OPERATIONS.md) for scheduling, readiness, recovery and the user LaunchAgent.

A real-data rehearsal covered both simulated ticks, exported 65 separate portfolios, and returned a matched SPY total-return comparison. Controlled synthetic tests also exercised next-open entry, bracket exit, ledger reconciliation, idempotent resume, revised data, stale data, kill switch and a risk-engine exception. No official files or schedules were created. The current validated books implement the no-qualifying-evidence state. Any future validated strategy needs a versioned evidence import that matches its parameters, instruments, timeframe, cost assumptions and availability cutoff.


## Read-only quote collection

Robinhood uses the macOS Keychain service `QuantAI-Robinhood` and the `api_key` and `private_key` accounts. The client invokes `security` with an argument list and uses `cryptography` for Ed25519 (install the `phase7` extra if needed). Tests can inject a credential loader backed by a test environment. The CLI reads credentials from Keychain only. Credentials and signatures stay in memory.

The client permits GET to three exact paths at `trading.robinhood.com`: `/api/v1/crypto/marketdata/best_bid_ask/`, `/api/v1/crypto/marketdata/estimated_price/` and `/api/v1/crypto/trading/trading_pairs/`. It limits requests to 30 per minute, uses a five-second socket timeout, retries eligible failures once and stops on 429, 401 or 403. **UNVERIFIED live:** key encoding, request-target signing including query serialization, route availability, parameter and response schemas, and exchange permissions. Quote age uses local response receipt time. Provider-side quote timestamps and freshness are **UNVERIFIED**.

Supervisor verification from the repo with the project environment active:

```bash
python -m quant_ai.phase7 quotes --once
```

Successful stdout contains only symbols and bid/ask prices. The collector writes UTC-dated JSONL under `data/quotes/`. It pairs indicative Robinhood bid/ask with Coinbase’s public live ticker. Both are timed by local receipt. The collector records the receipt-time difference and calculates a mid-price difference only when receipts are within ten seconds. Omit `--once` to poll roughly every 25 seconds.

The worker freezes the newest quote received at or before each simulated execution timestamp, up to 60 seconds old. It buys at the ask and sells at the bid, then applies 15 bps slippage. The selected quote and available comparison are recorded in the tick journal. Bracket exits detected from completed OHLC use the close timestamp as the execution proxy because the intrabar trigger time is unknown. Missing or stale quotes use the assumed price model and carry the `ASSUMED` fill label when the completed candle feed passes its freshness and integrity gates. Stale or incomplete candles block the tick. Each committed fill identifies its quote source and records the receipt timestamp when one was used.

## T4 equity and ETF forward paper experiment

- The equity profile uses SPY, QQQ, IWM, DIA, AAPL, MSFT, NVDA, AMZN and TSLA. It
  uses Yahoo instrument metadata from the watchlist where available and fixes the
  remaining symbols and asset classes in the profile. Each of the twelve fixed or
  trailing intraday variants runs at five capital levels. Five validated cash books
  bring the total to 65 independent long-only, 1× portfolios.
- Decisions use completed 60-minute regular-session bars anchored at 09:30 ET and
  capped by the NYSE close, including early closes. A signal first becomes eligible
  at the following strictly later opening print, one hour after the signal bar close.
  This leaves room for the 20-minute receipt window. An order cannot carry to the next
  day's open. Standing brackets and the session close use modeled execution.
- `equity-v1` assumes zero commission, 3 bps half-spread on ETFs, 8 bps on stocks
  and 5 bps slippage per side. The existing edge and bracket economics gates apply.
  Every fill carries assumed-price and share-sizing flags, records spread and
  slippage, marks fractional access unverified and flags omitted SEC/TAF fees.
- The authorized start is a NYSE date. The worker records the actual opening
  activation time and runs for seven New York calendar days. Warm-up is frozen on
  activation and missed observations remain skipped. The equity checkpoint, journal
  and anchors have separate paths. Benchmarks are cash, completed SPY daily total
  return and equal-weight buy-and-hold of the nine instruments. See [Operations](OPERATIONS.md)
  for readiness, timing, data assumptions and LaunchAgent rendering.
