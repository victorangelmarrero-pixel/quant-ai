"""Resumable local acquisition for public historical data tiers."""

from __future__ import annotations

import errno
import fcntl
import json
import os
import time
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from math import ceil, isfinite
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock

import pandas as pd

from quant_ai.config import DataConfig
from quant_ai.data.calendar import NY, NYSE_START, expected_bar_starts
from quant_ai.data.models import Timeframe, WatchlistItem
from quant_ai.data.providers import coinbase, yahoo
from quant_ai.data.providers.base import ProviderError, RateLimiter, RateLimitError, call_with_retries
from quant_ai.data.service import DataService
from quant_ai.data.store import MarketStore, StorageBudgetExceeded

LICENSE_NOTES = {
    "yahoo": "Yahoo Finance via yfinance. Unofficial personal-use data, subject to Yahoo terms.",
    "coinbase": "Coinbase Exchange public spot candles. Review Coinbase terms before redistribution.",
}
SOURCES = {"yahoo": "Yahoo Finance through yfinance", "coinbase": coinbase.ENDPOINT}
TIERS = {"yahoo": "0", "coinbase": "1"}
CAPS = {"yahoo": yahoo.CAPS, "coinbase": coinbase.CAPS}
ESTIMATED_BYTES_PER_ROW = 40
HARD_STOP_FRACTION = 0.8
MANIFEST_MARGIN = 16_384
_ACQUIRE_TFS = {Timeframe.D1, Timeframe.H1, Timeframe.M5, Timeframe.M1}


@dataclass(frozen=True)
class SeriesPlan:
    item: WatchlistItem
    tf: Timeframe
    start: datetime
    end: datetime
    span: timedelta
    discover_earliest: bool = False

    @property
    def key(self):
        return f"{self.item.provider}|{self.item.symbol}|{self.tf.value}"

    @property
    def estimates(self):
        clocks = expected_count(self.item, self.tf, self.start, self.end)
        return {
            "requests": ceil((self.end - self.start) / self.span),
            "rows": clocks,
            "bytes": clocks * ESTIMATED_BYTES_PER_ROW,
        }


def expected_count(item, tf, start, end):
    """Count potential starts in a half-open interval without building a crypto index."""
    if end <= start:
        return 0
    if item.asset_class.is_us_session:
        return len(expected_bar_starts(item.asset_class, tf, start, end - timedelta(microseconds=1)))
    return max(0, ceil(end.timestamp() / tf.seconds) - ceil(start.timestamp() / tf.seconds))


def create_plan(items, *, tier="all", start: date | None = None, now: datetime):
    if tier not in {"0", "1", "all"} or now.utcoffset() is None:
        raise ValueError("choose a tier and a timezone-aware acquisition cutoff")
    if start is not None and start < NYSE_START:
        raise ValueError(f"start must be on or after {NYSE_START}")
    now = now.astimezone(UTC)
    plan = []
    for item in items:
        provider_tier = TIERS.get(item.provider)
        if provider_tier is None or tier not in {"all", provider_tier}:
            continue
        caps = CAPS[item.provider]
        if item.asset_class not in caps.asset_classes:
            raise ValueError(f"{item.provider} cannot serve {item.asset_class.value}")
        for tf in item.timeframes:
            if tf not in _ACQUIRE_TFS:
                continue
            limit = (
                yahoo.ACQUISITION_LIMITS.get(tf) if item.provider == "yahoo" else None
            ) or caps.timeframes[tf]
            latest = now
            zone = NY if item.asset_class.is_us_session else UTC
            earliest = datetime.combine(start or NYSE_START, datetime.min.time(), tzinfo=zone).astimezone(UTC)
            if item.provider == "coinbase":
                latest = pd.Timestamp(now).floor(f"{tf.seconds}s").to_pydatetime()
                if start is None and tf is Timeframe.M5:
                    earliest = (pd.Timestamp(latest) - pd.DateOffset(years=3)).to_pydatetime()
                if start is None and tf is Timeframe.M1:
                    earliest = latest - timedelta(days=90)
            if limit.max_lookback_days:
                earliest = max(earliest, now - timedelta(days=limit.max_lookback_days))
            if earliest >= latest:
                continue
            if limit.max_bars is not None:
                span = timedelta(seconds=limit.max_bars * tf.seconds)
            elif limit.max_window_days is not None:
                span = timedelta(days=limit.max_window_days)
            else:
                span = latest - earliest
            plan.append(
                SeriesPlan(
                    item,
                    tf,
                    earliest,
                    latest,
                    span,
                    discover_earliest=item.provider == "coinbase" and tf in {Timeframe.D1, Timeframe.H1},
                )
            )
    if len({entry.key for entry in plan}) != len(plan):
        raise ValueError("duplicate acquisition series")
    return plan


def plan_summary(plan):
    totals = Counter()
    by_provider = {}
    for entry in plan:
        identifier = entry.item.provider
        estimates = entry.estimates
        by_provider.setdefault(identifier, Counter()).update(estimates | {"series": 1})
        totals.update(estimates | {"series": 1})
    return {"totals": dict(totals), "providers": {key: dict(value) for key, value in by_provider.items()}}


class RequestLimitReached(Exception):
    pass


class RequestMeter:
    def __init__(self, maximum):
        if maximum is not None and (type(maximum) is not int or maximum < 1):
            raise ValueError("max requests must be a positive integer")
        self.maximum, self._count = maximum, 0
        self._lock = Lock()

    @property
    def count(self):
        with self._lock:
            return self._count

    @property
    def remaining(self):
        with self._lock:
            return None if self.maximum is None else self.maximum - self._count

    def check(self):
        if self.remaining == 0:
            raise RequestLimitReached("maximum acquisition requests reached")

    def take(self):
        with self._lock:
            if self.maximum is not None and self._count >= self.maximum:
                raise RequestLimitReached("maximum acquisition requests reached")
            self._count += 1


class DiskBudget:
    def __init__(self, root, budget_gb):
        if not isfinite(budget_gb) or budget_gb <= 0:
            raise ValueError("budget must be a finite positive number of GB")
        self.root = Path(root)
        self.hard_cap = int(budget_gb * 1_000_000_000 * HARD_STOP_FRACTION)

    @property
    def used(self):
        return sum(
            entry.stat().st_size
            for entry in self.root.rglob("*")
            if not entry.is_symlink() and entry.is_file()
        )

    def remaining(self, reserve=0):
        amount = self.hard_cap - self.used - reserve
        if amount <= 0:
            raise StorageBudgetExceeded(f"80% disk hard stop ({self.hard_cap:,} bytes)")
        return amount


def read_manifest(root):
    path = Path(root) / "manifest.json"
    if not path.exists():
        return {"version": 1, "series": {}}
    state = json.loads(path.read_text())
    if not isinstance(state, dict) or state.get("version") != 1 or not isinstance(state.get("series"), dict):
        raise ValueError("unrecognized acquisition manifest")
    return state


def _manifest_bytes(state):
    return (json.dumps(state, indent=2, sort_keys=True, allow_nan=False) + "\n").encode()


def _save_manifest(root, state, budget):
    payload = _manifest_bytes(state)
    if len(payload) > budget.remaining():
        raise StorageBudgetExceeded("80% disk hard stop leaves insufficient manifest space")
    with NamedTemporaryFile(dir=root, prefix="manifest.", suffix=".tmp", delete=False) as handle:
        temporary = Path(handle.name)
        try:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
            handle.close()
            os.replace(temporary, root / "manifest.json")
        finally:
            temporary.unlink(missing_ok=True)


def _new_record(entry):
    item = entry.item
    return {
        "provider": item.provider,
        "symbol": item.symbol,
        "timeframe": entry.tf.value,
        "asset_class": item.asset_class.value,
        "source": (
            f"{coinbase.ENDPOINT}/{coinbase.product_id(item.symbol)}/candles"
            if item.provider == "coinbase"
            else SOURCES[item.provider]
        ),
        "plan_start": entry.start.isoformat(),
        "plan_end": entry.end.isoformat(),
        "cursor": entry.end.isoformat(),
        "status": "pending",
        "rows": 0,
        "bytes": 0,
        "first_timestamp": None,
        "last_timestamp": None,
        "request_count": 0,
        "segments": 0,
        "empty_streak": 0,
        "gaps": {"missing_bars": 0, "empty_segments": 0, "requested_missing_bars": 0},
        "validation": {"errors": {}, "warnings": {}},
        "first_retrieved_at": None,
        "last_retrieved_at": None,
        "errors": [],
    }


def _record_coverage(record, entry, summary):
    rows, first, last, byte_count = summary
    record.update(
        rows=rows,
        bytes=byte_count,
        first_timestamp=first.isoformat() if first else None,
        last_timestamp=last.isoformat() if last else None,
    )
    if rows:
        expected = expected_count(entry.item, entry.tf, first, last + timedelta(microseconds=1))
        record["gaps"]["missing_bars"] = max(0, expected - rows)


def acquire(
    root,
    plan,
    providers,
    meter,
    *,
    budget_gb=2,
    resume=False,
    config=None,
    clock=lambda: datetime.now(UTC),
    sleep=time.sleep,
):
    """Persist each validated segment before moving the manifest cursor backward."""
    root = Path(root)
    budget = DiskBudget(root, budget_gb)
    try:
        budget.remaining()
    except StorageBudgetExceeded as exc:
        return {
            "status": "budget_stop",
            "reason": str(exc),
            "requests": 0,
            "bytes_on_disk": budget.used,
            "hard_stop_bytes": budget.hard_cap,
            "errors": [],
        }
    root.mkdir(parents=True, exist_ok=True)
    with (root / ".acquire.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return _run(root, plan, providers, meter, budget, resume, config or DataConfig(), clock, sleep)


def _run(root, plan, providers, meter, budget, resume, config, clock, sleep):
    manifest = read_manifest(root)
    series = manifest["series"]
    store = MarketStore(root, initialize_catalog=False)
    service = DataService(store, providers, config, clock=clock, sleep=sleep)
    limiters = {
        provider.id: RateLimiter(config.min_interval_s.get(provider.id, 1), sleep=sleep)
        for provider in providers.values()
    }
    status, reason = "complete", ""
    errors = []
    current = None
    run_started = clock()
    try:
        for entry in plan:
            previous = series.get(entry.key)
            record = previous if resume and previous is not None else _new_record(entry)
            series[entry.key] = record
            if record["status"] == "complete":
                continue
            current = entry.key, record
            provider = providers[entry.item.provider]
            try:
                _run_series(
                    entry,
                    record,
                    provider,
                    service,
                    meter,
                    budget,
                    manifest,
                    limiters[provider.id],
                    config,
                    clock,
                    sleep,
                    run_started,
                )
            except RateLimitError:
                raise
            except ProviderError as exc:
                record["status"] = "failed"
                errors.append(_record_error(entry.key, record, "failed", str(exc), clock))
                _save_manifest(root, manifest, budget)
            current = None
        if errors:
            status, reason = "partial", "one or more series failed"
    except RequestLimitReached as exc:
        status, reason = "request_stop", str(exc)
    except StorageBudgetExceeded as exc:
        status, reason = "budget_stop", str(exc)
    except RateLimitError as exc:
        status, reason = "rate_limit_stop", str(exc)
    except KeyboardInterrupt:
        status, reason = "interrupted", "acquisition interrupted"
    except OSError as exc:
        status = "budget_stop" if exc.errno in {errno.ENOSPC, errno.EDQUOT, errno.EFBIG} else "error"
        reason = str(exc)
    except Exception as exc:
        status, reason = "error", f"{type(exc).__name__}: {exc}"

    if current is not None:
        key, record = current
        record["status"] = "pending"
        errors.append(_record_error(key, record, status, reason, clock))
        try:
            _save_manifest(root, manifest, budget)
        except OSError:
            pass  # The previous atomic manifest is available; the final report carries the stop reason.
    return {
        "status": status,
        "reason": reason,
        "errors": errors,
        "requests": meter.count,
        "bytes_on_disk": budget.used,
        "hard_stop_bytes": budget.hard_cap,
    }


def _record_error(key, record, status, reason, clock):
    error = {"at": clock().isoformat(), "status": status, "detail": reason[:300]}
    record["errors"] = [*record["errors"][-19:], error]
    return {"series": key, **error}


def _run_series(
    entry, record, provider, service, meter, budget, manifest, limiter, config, clock, sleep, run_started
):
    if record.pop("retry_empty", False):
        record["cursor"] = record["plan_end"]
        record["segments"] = record["empty_streak"] = 0
        record["gaps"].update(empty_segments=0, requested_missing_bars=0)
    record["status"] = "pending"
    cursor = datetime.fromisoformat(record["cursor"])
    floor = datetime.fromisoformat(record["plan_start"])
    span = entry.span
    safe = yahoo.ACQUISITION_LIMITS.get(entry.tf) if provider.id == "yahoo" else None
    if safe is not None:
        floor = max(floor, run_started - timedelta(days=safe.max_lookback_days))
        span = min(span, timedelta(days=safe.max_window_days))
    record["effective_start"] = floor.isoformat()
    _record_coverage(record, entry, service.store.series_summary(provider.id, entry.item.symbol, entry.tf))
    if cursor <= floor and not record["segments"]:
        raise ProviderError("no remaining request window within provider retention")

    buffered = {}
    while cursor > floor:
        if cursor not in buffered:
            meter.check()
        # Leave space for the replacement manifest and its temporary file.
        budget.remaining(reserve=len(_manifest_bytes(manifest)) + MANIFEST_MARGIN)
        lower = max(floor, cursor - span)
        before = meter.count
        record["first_retrieved_at"] = record["first_retrieved_at"] or clock().isoformat()

        def request(provider=provider, symbol=entry.item.symbol, tf=entry.tf, lower=lower, cursor=cursor):
            meter.take()
            limiter.wait()
            return provider.fetch_ohlcv(symbol, tf, lower, cursor)

        try:
            if isinstance(provider, coinbase.CoinbaseProvider):
                candle_page = timedelta(seconds=entry.tf.seconds * coinbase.MAX_CANDLES)
                if span != candle_page or provider.workers == 1:
                    bars = provider.fetch_metered(entry.item.symbol, entry.tf, lower, cursor, meter.take)
                else:
                    if not buffered:
                        remaining = meter.remaining
                        batch_size = (
                            provider.workers if remaining is None else min(provider.workers, remaining)
                        )
                        if entry.discover_earliest and record["empty_streak"]:
                            batch_size = 1
                        windows = []
                        right = cursor
                        for _ in range(batch_size):
                            if right <= floor:
                                break
                            left = max(floor, right - span)
                            windows.append((left, right))
                            right = left
                        frames = provider.fetch_segments_metered(
                            entry.item.symbol, entry.tf, windows, meter.take
                        )
                        buffered = {end: frame for (_, end), frame in zip(windows, frames, strict=True)}
                    bars = buffered.pop(cursor)
            elif getattr(provider, "manages_requests", False):
                raise ValueError("self-paginating provider does not expose request metering")
            else:
                bars = call_with_retries(
                    request,
                    attempts=config.max_attempts,
                    base_delay=config.backoff_seconds,
                    sleep=sleep,
                )
        finally:
            record["request_count"] += meter.count - before
            record["last_retrieved_at"] = clock().isoformat()

        summary, report = service.persist_segment(
            entry.item,
            entry.tf,
            bars,
            start=lower,
            end=cursor,
            temporary_limit=budget.remaining(reserve=len(_manifest_bytes(manifest)) + MANIFEST_MARGIN),
        )
        if report is not None:
            for issue in report.issues:
                bucket = record["validation"]["errors" if issue.severity == "error" else "warnings"]
                bucket[issue.code] = bucket.get(issue.code, 0) + issue.count
        if summary is None:
            codes = ", ".join(issue.code for issue in report.errors)
            if "unsupported_calendar" in report.codes():
                raise ValueError(f"segment calendar validation failed ({codes})")
            raise ProviderError(f"segment failed validation ({codes}); previous data kept")
        _record_coverage(record, entry, summary)
        record["segments"] += 1
        record["gaps"]["requested_missing_bars"] += max(
            0, expected_count(entry.item, entry.tf, lower, cursor) - len(bars)
        )
        record["empty_streak"] = record["empty_streak"] + 1 if bars.empty else 0
        if bars.empty:
            record["gaps"]["empty_segments"] += 1
        cursor = lower
        record["cursor"] = cursor.isoformat()
        if entry.discover_earliest and record["empty_streak"] >= 2:
            break
        if cursor > floor:
            _save_manifest(budget.root, manifest, budget)

    if record["segments"] == record["gaps"]["empty_segments"] and record["gaps"]["requested_missing_bars"]:
        # There was no usable history anywhere in the attempted span. Resume
        # needs to retry from the newest window, where data is most likely.
        record["retry_empty"] = True
        raise ProviderError("provider returned no completed bars in requested windows")
    record["status"] = "complete"
    record["completion_reason"] = "two empty windows" if cursor > floor else "requested floor"
    _save_manifest(budget.root, manifest, budget)


def coverage(root):
    return [(key, value) for key, value in sorted(read_manifest(root)["series"].items())]
