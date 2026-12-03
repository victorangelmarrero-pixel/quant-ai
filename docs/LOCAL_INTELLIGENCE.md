# Local intelligence for paper research

The optional `quant_ai.intel` package uses the Ollama daemon at
`http://127.0.0.1:11434`. Start the daemon and provision its models separately.
The package uses the three installed model tags below, without pulling models or
calling external services. Keep this Ollama instance exclusive to the scheduler
during inference. Its lock coordinates intelligence clients sharing
`data/intel/`. A model already resident when a cold run starts causes the
scheduler to decline the run.

| Installed tag | Default routing | Valid JSON | Correct labels | Resident memory |
| --- | --- | ---: | ---: | ---: |
| `qwen3.5:2b` | Classification, sentiment, simple extraction | 8/9 | 8/9 | 3.5 GB |
| `qwen3.5:4b` | Financial analysis, signal interpretation, anomaly explanation, ranking | 8/9 | 8/9 | 5.0 GB |
| `qwen3.5:9b` | Occasional complex analysis, strategy performance, daily portfolio summaries | 9/9 | 9/9 | 8.6 GB |

These are the supplied `scripts/intel/ollama_bench.py` results with
`think=false` and JSON mode. Median latency was approximately 0.5–0.7 s across
models. With nine labelled headlines this is a smoke test, not accuracy evidence.
The package's benchmark uses the same examples with strict schema validation and
an explicit unload after each inference, so expect different timings.

## Running it

```sh
.venv/bin/python -m quant_ai.intel status
.venv/bin/python -m quant_ai.intel bench --model qwen3.5:2b
.venv/bin/python -m quant_ai.intel classify "Company raises full-year guidance"
.venv/bin/python -m quant_ai.intel daily-summary --root /path/to/aggregate-export
```

For Python callers, construct `Tasks(Scheduler())` and supply `as_of` and
`Source` metadata with every request. The source availability time is when the
specific revision became usable. The cutoff check requires
`observed_at <= available_at <= as_of`. Use public market text for text tasks
and allowlisted deterministic features for quantitative tasks. Supply only
de-identified synthetic paper-study aggregate statistics to the two report
tasks. Credentials, account data, raw journals, raw reconcile payloads and
broker records are outside the model input contract. Text sanitization is a
secondary filter, so callers must establish that source text is public before
submission. Source IDs and timestamps are saved locally with provenance and
omitted from the model prompt.

For `daily-summary`, the caller creates a reconciled aggregate export named
`intel-summary.json` inside `--root`. For example:

```json
{
  "kind": "synthetic_paper_metrics",
  "as_of": "2026-11-30T16:05:00+00:00",
  "sources": [
    {
      "source_id": "paper-reconcile-aggregate",
      "observed_at": "2026-11-30T16:00:00+00:00",
      "available_at": "2026-11-30T16:04:00+00:00"
    }
  ],
  "metrics": {"return_pct": 0.25, "trade_count": 3}
}
```

The reports return categorical assessments and observations that copy each
selected metric's exact JSON number. The ranking task returns a permutation of
the supplied symbols. These reports and rankings are informational. Only the
bounded `advice` object is eligible for the cohort contract below.

The macOS scheduler uses strictly free pages from `vm_stat` and requires at
least 3 GB free after the estimated load. It tries the preferred installed model
and progressively smaller models before declining. Inference requires a fresh
real paper-worker heartbeat (at most 60 seconds old), a committed current-hour
tick or a current-hour waiting heartbeat, enough time before the next hourly
boundary and power above 20% when on battery. Missing or unreadable resource
signals block inference. Inference has a shared rolling budget of 32 attempts
per hour by default, including retries. Validated results have a five-minute
in-memory cache keyed by model and prompt hash, with the model digest rechecked
on hits. Repeated CLI processes share the budget. A single process shares its
cache with its own subsequent calls.

Each HTTP helper runs at increased niceness. Model computation remains under the
already running Ollama daemon's process priority. Ctrl-C or a Python caller's
cancellation event stops the helper and suppresses advice. If a request could
have reached the daemon and its completion cannot be verified, the scheduler
leaves a pending marker in `data/intel/scheduler.json` and declines later calls.
With all intelligence clients stopped, an operator can confirm Ollama is idle
and clear the `pending` field to JSON `null`, preserving `calls`. The short
keep-alive limits normal idle residency, and confirmed requests explicitly
unload their model.

`data/intel/provenance.jsonl` stores model tags and digests, prompt hashes,
cutoffs, source references, latency, raw outputs, validated outputs and
decisions. Keep the directory private. The chain detects edited or reordered
records. Store `Provenance.verify()`'s count and head in a separate trusted
location and pass them as `expected=` when checking for truncation or full
rewrites of that checkpointed log.

## Signed advice contract for a future cohort

Register two paper-only cohorts before their first common evaluation window.
Use a dedicated experimental root such as `data/paper/ai-assisted/` and a
separate quant-only control root or the predesignated immutable control run.
Record each cohort's ID, root, UTC start, benchmark definitions, strategy and
risk configuration, initial capital, universe, costs, and evaluation window.
Match these settings across cohorts and compare only committed observations
over their common window. The quant-only control never reads advice files.

A trusted local producer would sign and atomically publish one JSON file per
registered cohort decision in `data/intel/advice/`. The consumer should obtain
its trusted key and expected decision IDs from local configuration. The signing
key stays outside prompts, advice files and provenance. Use HMAC-SHA-256 over
the canonical UTF-8 JSON payload (sorted keys, compact separators, ASCII
escapes, finite JSON numbers). The envelope contains exactly `payload` and the
lowercase hexadecimal `signature`. The version-one payload has these required
fields:

| Field | Meaning |
| --- | --- |
| `version` | Integer `1` |
| `cohort_id`, `decision_id` | Registered experimental cohort and an existing deterministic decision, scoped to its exact tick |
| `as_of` | UTC information cutoff for that decision |
| `issued_at`, `expires_at` | UTC issuance and exclusive expiry |
| `provenance_hash` | Hash of the validated inference record with the same cutoff and advice |
| `advice` | Exactly boolean `veto` and finite numeric `confidence` in `[0, 1]` |

The consumer should reject unknown fields, duplicate keys, invalid timestamps
or types, and signatures that fail constant-time comparison. Verify the
provenance chain and that the signed advice matches its validated advice.
Require `cohort_start <= as_of <= provenance.recorded_at <= issued_at <= decision_time < expires_at`
and bind the cutoff and decision ID to the exact eligible decision. Enforce an
expiry window registered with the experiment and reject replay in a different
tick or cohort. Apply a valid veto only to suppress its matching candidate.
Use confidence for recording or a preregistered threshold that can only
suppress an otherwise eligible candidate. The deterministic risk engine has
final say. The model cannot create orders or prices or modify either journal.

A timeout, rejection, invalid/missing signature, expired file, Ollama
unavailability or other failure means advice is absent and the deterministic
engine proceeds unchanged. Signing and consumption are a contract for a
future integration.

## Bull/bear debate

The debate is a local research filter for an existing deterministic candidate.
The technical analyst interprets allowlisted signal features, the sentiment
analyst classifies supplied public headlines, and the fundamental analyst
summarizes supplied public text. An analyst with no input reports why it is
unavailable. Bull argues first, Bear rebuts Bull, Bull responds once, and Judge
returns `support` or `no_trade`. Confidence and uncertainty are categorical.
Each cited key must correspond to an input actually supplied to the debate.
The judge's invalidation labels name a supplied numeric feature and direction
only. The candidate's deterministic stop is the sole numeric invalidation.

Calls run sequentially through the existing local scheduler. All roles use
`qwen3.5:4b` by default. You can select `qwen3.5:9b` for Judge. If a scheduled
model or another required part of the debate is unavailable, advice is absent.

```sh
.venv/bin/python -m quant_ai.intel debate --features-json features.json \
  --headlines-json headlines.json --judge-model qwen3.5:9b --dry-run
```

The feature file includes a symbol, UTC cutoff, deterministic feature map and
sources covering every input, including any optional headlines and fundamentals.
For each source, use the availability time of the supplied revision.

```json
{
  "symbol": "BTC/USD",
  "as_of": "2026-11-30T16:05:00+00:00",
  "sources": [
    {
      "source_id": "public-research-snapshot",
      "observed_at": "2026-11-30T16:00:00+00:00",
      "available_at": "2026-11-30T16:04:00+00:00"
    }
  ],
  "features": {"signal_score": 0.25},
  "macro_features": {"effr": 4.0},
  "fundamental": "The issuer reported higher assets in its public filing."
}
```

`macro_features` and `fundamental` are optional. The macro allowlist contains
`effr` and `cot_net_positioning`. The optional headline file is a JSON array
of up to eight public headline strings, cited as `headline_1`, `headline_2`,
and so on. The combined evidence has a bounded prompt budget. Dry runs print
the prompts, schemas and placeholders for earlier rounds without inference or
archive writes. Completed debates have a 24-hour disk cache keyed by canonical
inputs, source metadata, cutoff and model tags. Each run, including a cache
hit or a failed debate, archives its result under
`data/intel/debates/<UTC recording date>.jsonl`. Cache files are under
`data/intel/debate_cache/`. Use `--root` to set the parent of both directories.
The scheduler keeps its usual shared lock and provenance location.

Python callers can run `Debate(Scheduler()).run(...)` and pass the result to
`apply_debate` for the same symbol and candidate evaluation. With no candidate,
the adapter returns `no_deterministic_signal`. A valid judge veto suppresses
the candidate before risk evaluation. A support result, missing advice or a
failed debate passes the identical proposal to the deterministic RiskEngine.
The adapter records `advice_absent` for the latter paths. It uses risk preview
by default and returns the risk decision when risk runs. Only deterministic
risk can approve, reduce or reject a candidate that reaches it. This adapter
is for standalone research. The signed cohort contract above governs future
worker integration.

LLM backtests over pre-training history are contaminated by look-ahead because
the model can already know later events. Only a pre-registered forward paper
comparison can validate the filter. Compare the same deterministic strategy
with and without debate over a common forward window, with identical costs,
risk settings and the other cohort settings listed above.
