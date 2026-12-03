# OpenBB integration

OpenBB is an optional, free data source for research. The bridge runs in the Python 3.12
`.venv-openbb` environment built from [the pinned requirements](../integrations/openbb/requirements.lock).
The main `.venv` reads the cache through `quant_ai.data.external`. Refreshes use public
endpoints without credentials. The bridge uses a temporary home for its OpenBB settings and caches.

| Dataset | Provider | Cadence | Availability in UTC | Refresh TTL | Reliability |
| --- | --- | --- | --- | --- | --- |
| `effr` | Federal Reserve | Daily | Observation date + 1 day at 18:00 | 1 day | Reliable |
| `cpi_us` | OECD | Monthly | Observation date + 60 days | 30 days | Reliable |
| `cot_btc` | CFTC | Weekly | Tuesday observation + 3 days at 21:30 (normally Friday) | 7 days | Reliable |
| `deribit_btc_curve` | Deribit | Snapshot | Fetch time | 1 hour | Reliable |
| `deribit_eth_curve` | Deribit | Snapshot | Fetch time | 1 hour | Reliable |
| `cboe_vx_curve` | CBOE | Snapshot | Fetch time | 1 day | Unreliable |

From the repository root, use the main environment for refresh and status.

```sh
.venv/bin/python -m quant_ai.data external refresh
.venv/bin/python -m quant_ai.data external refresh --dataset effr --force
.venv/bin/python -m quant_ai.data external status
```

Successes are timestamped under `data/external/openbb/<dataset>/`. A failed refresh
preserves earlier versions, records the provider error, and returns a nonzero CLI exit
status. Status marks a dataset stale when it has no success or its latest success is
older than twice its TTL.

`load_point_in_time(name, as_of, root=...)` filters series rows by `available_at` and
uses the latest archived version fetched by the cutoff. For cutoffs before the first
series fetch, it applies the table's lags to the oldest archived history. That history
can contain provider revisions, and fixed lags do not capture atypical release delays.
Use archived versions for revision-sensitive analysis. Snapshots are available only
from their fetch time, irrespective of contract expiration. Date-only and naive
cutoffs are interpreted as UTC.

Paid providers and API keys are outside the integration's scope. CBOE `VX_EOD` currently
returns HTTP 403. Its dataset is registered so status can report the provider error.
