# Phase 7 paper audit integrity

The local paper worker records each committed hourly tick in an append-only JSONL journal.
The default file is `data/paper/phase7/journal/journal.jsonl`. Use `--journal-dir DIR` to
relocate it. With `--root ROOT` alone, the journal lives under `ROOT/journal/`. The autonomous runner anchors every committed head and reuses an existing matching anchor on restart. Use the same
paths for the worker and audit commands. These audit commands operate on local files.

## What the journal records

- **Observation** records preserve the quote snapshots the simulator selected, including
  the original bid, ask, source, receipt timestamp and quote age at the simulated event. They also preserve any paired Coinbase live bid/ask and its receipt-time skew as diagnostics. They also preserve completed
  hourly candle references, OHLCV, and when the worker observed the candle. Missing or
  ineligible quotes leave the quote fields empty. The worker keeps the selected observations
  for its replay. The quote collector's full input stream and warmup bars remain outside
  this journal.
- **Signal** records capture strategy entry and exit intent and adaptive bracket updates
  from the backtest audit. **Order** records describe simulated filled orders.
  A protective bracket can trigger directly from a candle without a separate strategy
  signal. Its recorded trigger, submission, and fill timestamps are simulation events.
  The worker's `health.json` reports blocked ticks, including stale feeds. A blocked tick
  commits no new simulation events.
- **Fill** records identify the portfolio, strategy variant, config version and digest,
  and simulated order and trade. An opening fill and its closing fill share a trade ID.
  Each fill includes prices and their provenance, size, leverage, brackets, itemized
  costs, and cash before and after. The exit adds entry linkage, both gross and net
  realized PnL, and holding duration. `QUOTE_BACKED` uses the recorded quote midpoint
  as reference and simulates execution at the appropriate quote side plus 15 bps slippage.
  `ASSUMED` uses the bar or bracket reference with 95 bps half-spread and 15 bps slippage.
  Both carry `FEE_SCHEDULE_UNVERIFIED` and record an explicit fee of zero.
  Capital allocated is the position's entry notional at the simulated price before fees.
- **Accounting** records establish opening capital and capture each tick's before and
  after cash, positions, realized PnL, and equity.

Phase 7 simulates long-only spot trades at 1×. Each order fills once for its modeled
quantity, and an exit closes the full lot. Partial fills, shorts, leverage, and external
cash flows after opening are unsupported. Commission is included in the fee field.
Funding and borrow costs are recorded as zero for the current spot portfolios.
Bar-based fills have hourly event timestamps, including simulated intrabar stop and
target fills recorded at the completed bar boundary.

## Commit and recovery

The worker validates the journal and any existing anchors while holding an exclusive
`fcntl` lock. It commits the tick by atomically replacing `state.json`, which includes the
prior journal head and a pending batch. It then appends the batch, syncs it, clears the
pending flag, and publishes the portfolio mirrors. A same-slot restart verifies the
committed prefix and appends any missing complete records in the pending batch. If the
batch already reached disk, the worker confirms it without appending it again. A later
tick also finishes an outstanding batch before committing a new one. The worker
rejects duplicate event IDs and unexpected changes to the committed prefix.

A torn JSON line blocks verification and the worker. Preserve the damaged journal and
use a verified backup and its associated checkpoint for recovery. A complete journal
tail removed after confirmation also blocks the worker. Older checkpoints created
before journaling require a fresh experiment root because they lack committed audit
batches.

## Anchors and verification

A record's SHA-256 covers the canonical UTF-8 JSON of its kind, event ID, payload, and
previous hash. Canonical serialization sorts keys, removes insignificant whitespace,
and rejects nonfinite values. The first record uses 64 zeroes as its previous hash.
Anchoring appends the head, count, and UTC timestamp to a separate file whose name
is derived from the absolute journal path. The default anchor directory is
`~/Library/Application Support/QuantAI/anchors/`. Use `--anchors-dir DIR` if you
need to put it elsewhere. Keep the same journal path and anchor directory when verifying.

Hash chains are **tamper-evident**, not tamper-proof. Verification detects a broken
chain, duplicate event IDs, and changes at or before an intact anchor, including
truncation below its count. A valid suffix can be removed after the last anchor without
breaking the remaining chain. Anyone who can rewrite all records can recompute their
hashes. Protection against that depends on preserving a trusted anchor. Record the
printed head and count outside the worker's control. To compare a historical external
anchor, inspect the hash at its one-based record count in a verified export. Moving a
journal changes the anchor filename lookup, so preserve the original path or consult
the original anchor file. Filesystem locks coordinate cooperating processes. They
do not prevent an operator with filesystem access from deleting or replacing files.

## Commands

```sh
python -m quant_ai.phase7 journal verify
python -m quant_ai.phase7 journal anchor
python -m quant_ai.phase7 journal export --format json
python -m quant_ai.phase7 journal export --format csv
python -m quant_ai.phase7 reconcile --root ROOT
```

The commands accept `--root`, `--journal-dir`, and `--anchors-dir` after the subcommand.
JSON export is an array of records. CSV export has one row per record with a JSON
payload column. Export and reconciliation check the chain and available anchors.

Reconciliation starts with the journal's opening balances, reconstructs cash and open
lots from simulated fills and their costs, then values those lots using the journal's
recorded closes. It calculates gross and net realized PnL from the entry and exit fills.
Accounting snapshots are checked against the reconstruction. The tool compares each
portfolio's balances, open lots, fills, realized trades, and equity history against
both `state.json` and `portfolios/*.json`, reports discrepancies to stderr, and exits
nonzero if it finds any. Reconciliation checks the accounting from recorded input.
It cannot establish that the quotes were authentic, that all market activity was observed,
or that a simulated price could have executed in the market.
