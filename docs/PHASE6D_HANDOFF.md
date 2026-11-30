# Phase 6D handoff

## Completed locally

- The acquisition manifest showed all 60 Coinbase series complete across 15 pairs and four timeframes. The System warning list includes historical errors for completed series. Its two records are Yahoo NVDA daily (failed validation preserved previous data) and hourly (request outside Yahoo's 730-day window). Coinbase had zero recorded errors and required no acquisition work.
- Snapshot `data/snapshots/coinbase-phase6d` contains 60 isolated Parquet files. Snapshot manifest SHA-256 `ff292a9dc6e5019f0e1991c40f6a0a7b4223c68385863620a9c315a1d71a73e9`. See `data/reports/phase6d-validation/validation.json` and `validation.md`. All 60 had caveats. The validation found zero invalid, duplicate, unordered or off-grid timestamps, zero OHLC integrity errors and zero invalid volumes.
- A positive finer candle confirms a missing coarser candle. A covering zero-volume candle corroborates no trades absent conflicting finer candles. Both use the same provider. Other empty buckets remain unresolved and the engine receives the original gaps. Acquisition completion describes the downloader's stopping policy, including two empty windows, and does not establish coverage beyond first and last stored timestamps.

| Timeframe | Rows | Confirmed missing | Corroborated no-trade | Unresolved gaps | Longest gap in bars |
| --- | ---: | ---: | ---: | ---: | ---: |
| 1m | 1,848,338 | 0 | 138 | 95,524 | 14 |
| 5m | 4,723,203 | 152 | 192 | 11,173 | 79 |
| 1h | 876,958 | 0 | 300 | 1,874 | 300 |
| 1d | 36,796 | 0 | 0 | 7 | 4 |

## Frozen evaluation and audit

- The protocol was frozen before running crypto strategy results. `docs/PHASE6D_PROTOCOL.json` SHA-256 is `d0b4396e24210f548731237976f3b70f07535bad61bb134d48c0d4573e3f451a`. The frozen Yahoo diagnostic line misidentifies the +63.6% row as swing. The archived report uniquely identifies it as ordinary **longer-term** momentum (324 trades), the selector used for the diagnostic. This correction has no effect on the crypto protocol.
- The existing randomized-entry procedure fixes **submitted signal counts** per symbol and replays the same constraints. Cash, concentration, brackets, reward gate, liquidity and overlapping signals can change realized trades, holding periods and exposure. There was no discard-and-rematch loop. One of seven replays met or exceeded +63.57%, so the fixed-budget raw p lower bound was (2/1800), adjusted to **0.20** at family size 180. The run stopped for futility. Its best possible raw p was (1/1800), adjusted **0.10**, so only zero exceedances could pass. The +63.57% return, 13.54% drawdown, 324 trades and +57.41% replay at 4× costs remain exposed historical findings.
- The shift diagnostic holds the commitment sequence fixed and tests its alignment with benchmark returns. Synthetic circular moving-average noise gave **4.25%** false positives and **74.75%** power over 400 replicates each. The frozen requirement was at least 80% power, so timing p-values remain withheld for both venues. Yahoo's non-independent price-only attribution assigns 33.31 percentage points of additive return to equal-weight exposure (20.59 points versus SPY); the corresponding price timing proxies were 1.65 and 1.43 points. These are descriptive decompositions, not estimates of causal alpha. The legacy random-entry gate remains active. Full Coinbase gate-eligible replays request enough draws to resolve the combined family and stop only for mathematical futility. An unusually competitive frozen candidate can require a long null run. The historical Yahoo account budget remains unchanged.
- BTC swing quick replay (trend following) returned **−3.01%** with 22 trades. Quick all-in $100 sizing was a descriptive scenario and returned **−16.79%** with 19 trades and 31.24% maximum drawdown. Development selected no eligible size. For the same window, dividends-reinvested SPY was **+32.59%**, BTC **+2.62%**, ETH **−32.76%**, equal-weight crypto **−30.36%** and cash **0%**. Both quick modes reported no supported profitability claim. Evaluation resumed successfully from a completed quick checkpoint, and the Coinbase account CLI wrote a resumable symbol checkpoint. Quick outputs are under `data/reports/phase6d-coinbase-final-quick/` and `data/reports/phase6d-coinbase-account-checkpoint-quick/`.
- Registered full runs cover hourly day, daily swing and daily longer-term momentum, trend and mean reversion with fixed and trailing ATR exits, plus the existing anomaly family. There is no standalone breakout strategy. Shorter intraday candles were validated for data quality. Costs assume 60 bps fee, 15 bps half-spread and 15 bps slippage per side. Crypto sizing evaluates every integer dollar request and allocation from 1–100 at 1×. The existing Yahoo full account study evaluated 500 configurations, including actual leveraged fund prices at 1× execution. All three gated profiles held cash, and SPY buy-and-hold returned +75.15% in that historical study under its original benchmark assumptions. Crypto perps and margin have unverified terms and are excluded.

## Verification and checkpoint

`.venv/bin/pytest -W ignore` reported 518 passed, 2 network tests deselected and 8 API setup errors. The full log is `data/logs/phase6d-checkpoint-final-verified.log`. All eight occurred at `tests/test_api.py:26`: the sandbox denied binding to 127.0.0.1. Run the full suite outside this sandbox before committing. `.venv/bin/ruff check .` and `.venv/bin/ruff format --check .` passed at the Phase 6D checkpoint. The shell sandbox also denies process enumeration through both `ps` and `pgrep`. The filesystem sandbox also denies creation of `.git/index.lock`. A verified local commit remains blocked. The unrelated terminal mode and generated package metadata changes were reverted. No push.

## Long-run commands

Run from `~/Projects/quant-ai` on the supervisor host. Output files and logs stay local. An evaluation restart uses completed cell checkpoints and the same source, protocol and snapshot. Account sizing is sharded by symbol, so reruns need only incomplete shards. Run at most one launcher for each job.

```bash
cd ~/Projects/quant-ai
bash scripts/run_phase6d.sh evaluation
bash scripts/run_phase6d.sh yahoo
bash scripts/run_phase6d.sh account
```

Phase 7 is a separate paper-only preparation task. See `docs/PHASE7_PLAN.md`. The official experiment has not started.

The sandbox launch returned PIDs 5444, 5448 and 5452. Subsequent process checks could not reach those PIDs and all three logs remained empty. Treat the full runs as pending.

| Job | Log | Output and restart granularity |
| --- | --- | --- |
| Coinbase evaluation | `data/logs/phase6d-coinbase-evaluation-full.log` | `data/reports/phase6d-coinbase-evaluation-full/`, completed style/symbol/exit cells and anomaly stage |
| Yahoo exposed diagnostic | `data/logs/phase6d-yahoo-diagnostic-full.log` | `data/reports/phase6d-yahoo-diagnostic-full/`, short fixed-seed replay |
| Coinbase sizing | `data/logs/phase6d-coinbase-account-full.log` | `data/reports/phase6d-coinbase-account-full/`, completed symbols |

The launcher writes a neighboring `.pid` file for each job. On the host, verify with `pgrep -fl 'quant_ai.research'` and `tail -F data/logs/phase6d-*-full.log`. A single account shard can be launched with `bash scripts/run_phase6d.sh account BTC/USD`. Its output and log names end in `-full-BTC`. The whole account and its separately launched shards repeat work, so choose one route. Keep the checkpoint's code and snapshots fixed. The runner skips jobs with completed results, and restarting an unfinished job reuses the checkpoint where one exists.

Before the local checkpoint commit on the supervisor host:

```bash
cd ~/Projects/quant-ai
.venv/bin/pytest -W ignore && .venv/bin/ruff check . && .venv/bin/ruff format --check .
git status --short
git add PROJECT_STATE.md REVIEW_LOG.md docs/PHASE6D_HANDOFF.md docs/PHASE6D_PROTOCOL.json docs/PHASE7_PLAN.md scripts/run_phase6d.sh scripts/run_phase7.sh src/quant_ai/backtest/validation.py src/quant_ai/research src/quant_ai/phase7 tests/test_backtest_validation.py tests/test_research.py tests/test_phase7.py
git commit -m "Implement Phase 6D research and prepare Phase 7 paper simulation"
```
