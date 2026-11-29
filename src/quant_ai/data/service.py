"""Incremental, cached, rate-limited updates of one (instrument, timeframe) series."""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import pandas as pd

from quant_ai.config import DataConfig
from quant_ai.data.calendar import (
    NY,
    UnsupportedCalendarDate,
    bar_end_times,
    expected_bar_starts,
    latest_complete_bar_start,
)
from quant_ai.data.models import BAR_COLUMNS, AssetClass, DataClass, Timeframe, WatchlistItem
from quant_ai.data.providers.base import (
    Provider,
    ProviderError,
    RateLimiter,
    call_with_retries,
)
from quant_ai.data.store import MarketStore
from quant_ai.data.validation import (
    ValidationReport,
    grid_mask,
    row_integrity_mask,
    utc_timestamps,
    validate_ohlcv,
)


@dataclass
class UpdateResult:
    symbol: str
    timeframe: Timeframe
    status: str  # ok | skipped_fresh | unsupported | error
    new_rows: int = 0
    rejected_rows: int = 0
    total_rows: int = 0
    restated: bool = False
    shortfall_bars: int = 0  # requested history the provider could not supply
    message: str = ""
    report: ValidationReport | None = None


class DataService:
    def __init__(
        self,
        store: MarketStore,
        providers: dict[str, Provider],
        cfg: DataConfig | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.store, self.providers, self.cfg = store, providers, cfg or DataConfig()
        self._clock, self._sleep = clock, sleep
        self._limiters: dict[str, RateLimiter] = {}

    def _limiter(self, pid: str) -> RateLimiter:
        if pid not in self._limiters:
            interval = self.cfg.min_interval_s.get(pid.split(":")[0], 1.0)
            self._limiters[pid] = RateLimiter(interval, sleep=self._sleep)
        return self._limiters[pid]

    def _fetch(self, prov: Provider, symbol: str, tf: Timeframe, start, end) -> pd.DataFrame:
        limit = prov.caps.timeframes[tf]
        span = timedelta(days=limit.max_window_days) if limit.max_window_days else end - start
        frames, t = [], start
        lim = self._limiter(prov.id)
        while t < end:
            t2 = min(t + span, end)

            def call(a=t, b=t2):
                lim.wait()
                return prov.fetch_ohlcv(symbol, tf, a, b)

            if getattr(prov, "manages_requests", False):
                frames.append(prov.fetch_ohlcv(symbol, tf, t, t2))
                t = t2
                continue
            frames.append(
                call_with_retries(
                    call,
                    attempts=self.cfg.max_attempts,
                    base_delay=self.cfg.backoff_seconds,
                    sleep=self._sleep,
                )
            )
            t = t2
        frames = [f for f in frames if not f.empty]
        return pd.concat(frames, ignore_index=True) if frames else frames_empty()

    def update(
        self,
        item: WatchlistItem,
        tf: Timeframe,
        lookback_days: int | None = None,
        force: bool = False,
    ) -> UpdateResult:
        res = UpdateResult(item.symbol, tf, "ok")
        prov = self.providers.get(item.provider)
        if (
            prov is None
            or tf not in prov.caps.timeframes
            or (item.asset_class not in prov.caps.asset_classes)
        ):
            res.status, res.message = "unsupported", f"{item.provider} cannot serve {tf.value}"
            return res
        now, venue = self._clock(), prov.id
        days = lookback_days or self.cfg.default_lookback_days[tf.value]
        max_back = prov.caps.timeframes[tf].max_lookback_days
        floor = now - timedelta(days=(max_back - 1) if max_back else 36500)
        full_start = max(now - timedelta(days=days), floor)
        existing = self.store.read(venue, item.symbol, tf, now=now, asset_class=item.asset_class)
        ac = item.asset_class
        res.total_rows = len(existing)

        def fail(message: str) -> UpdateResult:
            res.status, res.message = "error", message
            self.store.log_fetch(
                venue, item.symbol, tf, now, "error", 0, res.rejected_rows, res.total_rows, message
            )
            return res

        def usable(raw: pd.DataFrame) -> pd.DataFrame:
            if raw.empty:
                return raw
            if not set(BAR_COLUMNS).issubset(raw.columns) or not utc_timestamps(raw["ts"]):
                return raw.iloc[:0]
            # Check bounds before doing calendar work. Rows with invalid OHLCV or grid
            # timestamps are quarantined instead of shifting the integrity window.
            good = raw[row_integrity_mask(raw) & (raw["ts"] < now)]
            good = good[grid_mask(good["ts"], ac, tf)]
            return good[bar_end_times(good, ac, tf) <= now]

        try:
            if ac.is_us_session:
                # Check request and cache bounds before fetching or changing the snapshot.
                expected_bar_starts(ac, tf, full_start, full_start)
            complete_cache = usable(existing)
            last = self.store.last_fetch(venue, item.symbol, tf)
            refresh = timedelta(seconds=self.cfg.refresh_seconds[tf.value])
            if not force and last and last[1] == "ok" and timedelta(0) <= now - last[0] < refresh:
                res.status = "skipped_fresh"
                return res

            overlap = complete_cache.tail(self.cfg.overlap_bars)
            start = max(floor, overlap["ts"].iloc[0]) if not overlap.empty else full_start
            raw = self._fetch(prov, item.symbol, tf, start, now)
            good = usable(raw)
            res.rejected_rows = len(raw) - len(good)

            # Equity providers report actions on daily bars. Remember what this intraday
            # snapshot was reconciled against, independently of the daily series refresh.
            action_snapshot = None
            action_changed = False
            if ac.is_us_session and tf is not Timeframe.D1 and Timeframe.D1 in prov.caps.timeframes:
                first = min(full_start, complete_cache["ts"].min()) if len(complete_cache) else full_start
                daily_start = first.astimezone(NY).replace(hour=0, minute=0, second=0, microsecond=0)
                daily = self._fetch(prov, item.symbol, Timeframe.D1, daily_start, now)
                latest_daily = latest_complete_bar_start(ac, Timeframe.D1, now)
                if daily.empty and latest_daily is not None and daily_start <= latest_daily:
                    res.report = validate_ohlcv(daily, ac, Timeframe.D1, now)
                    return fail("daily action feed returned no completed bars")
                if not daily.empty:
                    if "ts" in daily and utc_timestamps(daily["ts"]) and daily["ts"].notna().all():
                        daily = daily[bar_end_times(daily, ac, Timeframe.D1) <= now]
                    report = validate_ohlcv(daily, ac, Timeframe.D1, now)
                    if not report.ok:
                        res.report = report
                        return fail("invalid daily action feed")
                    previous = self.store.series_actions(venue, item.symbol, tf)
                    action_snapshot = self._observed_actions(previous, daily)
                    action_changed = action_snapshot != previous

            if len(existing) and (action_changed or self._restated(complete_cache, overlap, good)):
                res.restated = True
                replacement_start = min(full_start, existing["ts"].min())
                replacement = self._fetch(prov, item.symbol, tf, replacement_start, now)
                clean = usable(replacement)
                res.rejected_rows += len(replacement) - len(clean)
                res.report = validate_ohlcv(clean, ac, tf, now, self.cfg.stale_tolerance_bars)
                required = pd.Index(existing["ts"]).union(good["ts"])
                actions = self._actions(clean)
                consistent = all(actions.get(ts) == action for ts, action in self._actions(good).items())
                if (
                    len(clean) != len(replacement)
                    or not res.report.ok
                    or res.report.stale
                    or not required.isin(clean["ts"]).all()
                    or not consistent
                    or self._prices_changed(good, clean)
                ):
                    return fail("restatement refetch failed integrity or cached-span coverage")
                good = clean

            if not len(existing) and len(good):
                gap = expected_bar_starts(ac, tf, full_start, good["ts"].min())
                res.shortfall_bars = max(len(gap) - 1, 0)
            if len(raw) and good.empty:
                res.report = validate_ohlcv(raw, ac, tf, now, self.cfg.stale_tolerance_bars)
                return fail("fetch returned no usable completed bars")
            if not len(existing) and good.empty:
                res.report = validate_ohlcv(good, ac, tf, now, self.cfg.stale_tolerance_bars)
                return fail("fetch returned no usable completed bars")

            # Validate the incoming set before an upsert can hide duplicate rows.
            if not good.empty:
                res.report = validate_ohlcv(good, ac, tf, now, self.cfg.stale_tolerance_bars)
                if not res.report.ok:
                    return fail("fetch failed integrity validation")
            good = self._tag(good, prov, item, tf, now)
        except UnsupportedCalendarDate as exc:
            res.report = ValidationReport()
            res.report.add("unsupported_calendar", "error", 1, str(exc))
            return fail(str(exc))
        except ProviderError as exc:
            return fail(str(exc))

        if res.restated:
            self.store.replace(venue, item.symbol, tf, good)
            res.new_rows = len(good)
        else:
            res.new_rows = self.store.upsert(venue, item.symbol, tf, good)
        if action_snapshot is not None and len(good):
            self.store.remember_series_actions(venue, item.symbol, tf, action_snapshot)
        stored = self.store.read(venue, item.symbol, tf, now=now, asset_class=item.asset_class)
        res.total_rows = len(stored)
        res.report = validate_ohlcv(stored, item.asset_class, tf, now, self.cfg.stale_tolerance_bars)
        notes = ["restated"] if res.restated else []
        if res.shortfall_bars > self.cfg.overlap_bars:
            notes.append(f"history_shortfall={res.shortfall_bars}bars")
        res.message = ",".join(notes + sorted(res.report.codes()))
        self.store.log_fetch(
            venue,
            item.symbol,
            tf,
            now,
            "ok",
            res.new_rows,
            res.rejected_rows,
            res.total_rows,
            res.message,
        )
        return res

    def persist_segment(self, item, tf, raw, *, start, end, temporary_limit=None):
        """Validate an explicit acquisition segment and merge it into the versioned store."""
        now = self._clock()
        provider = self.providers[item.provider]
        if raw.empty:
            return self.store.series_summary(provider.id, item.symbol, tf), None
        validation_time = min(now, end)
        if "ts" in raw and utc_timestamps(raw["ts"]) and raw.ts.notna().all():
            try:
                validation_time = min(now, max(end, bar_end_times(raw, item.asset_class, tf).max()))
            except UnsupportedCalendarDate:
                validation_time = now
        report = validate_ohlcv(raw, item.asset_class, tf, validation_time, self.cfg.stale_tolerance_bars)
        if "ts" in raw and utc_timestamps(raw["ts"]) and not ((raw.ts >= start) & (raw.ts < end)).all():
            report.add("segment_bounds", "error", int((~((raw.ts >= start) & (raw.ts < end))).sum()))
        if not report.ok:
            return None, report
        if provider.id == "yahoo":
            previous = self.store.read(provider.id, item.symbol, tf, start, end, relabel=False)
            if not previous.empty:
                overlap = raw[raw.ts.between(previous.ts.min(), previous.ts.max())]
                previous_actions = self._actions(previous)
                if (
                    self._prices_changed(previous, overlap)
                    or self._observed_actions(previous_actions, overlap) != previous_actions
                ):
                    report.add("restatement_requires_reconciliation", "error", 1)
                    return None, report
        action_snapshot = None
        if provider.id == "yahoo" and tf is not Timeframe.D1:
            former = self.store.series_actions(provider.id, item.symbol, tf)
            if former:
                remembered = pd.to_datetime(list(former), utc=True)
                _, first_existing, _, _ = self.store.series_summary(provider.id, item.symbol, tf)
                incoming_day = raw.ts.min().tz_convert(NY).normalize()
                cached_day = (
                    pd.Timestamp(first_existing).tz_convert(NY).normalize()
                    if first_existing
                    else (incoming_day)
                )
                daily = self.store.read(
                    provider.id,
                    item.symbol,
                    Timeframe.D1,
                    start=min(remembered.min(), cached_day, incoming_day),
                    relabel=False,
                )
                relevant = daily[daily.ts.ge(cached_day) | daily.ts.isin(remembered)]
                if self._observed_actions(former, relevant) != former:
                    report.add("restatement_requires_reconciliation", "error", 1)
                    return None, report
                if incoming_day < cached_day:
                    # Older daily actions can enter the baseline once their
                    # sessions are covered by the newly fetched intraday span.
                    earlier = daily[daily.ts.ge(incoming_day) & daily.ts.lt(cached_day)]
                    expanded = former | self._actions(earlier)
                    if expanded != former:
                        action_snapshot = expanded
        self.store.upsert(
            provider.id,
            item.symbol,
            tf,
            self._tag(raw, provider, item, tf, now),
            temporary_limit=temporary_limit,
        )
        if action_snapshot is not None:
            self.store.remember_series_actions(provider.id, item.symbol, tf, action_snapshot)
        return self.store.series_summary(provider.id, item.symbol, tf), report

    @staticmethod
    def _actions(bars: pd.DataFrame) -> dict:
        actions = {}
        for row in bars.itertuples(index=False):
            action = {
                col: float(value)
                for col, value in (("dividend", row.dividend), ("split_ratio", row.split_ratio))
                if pd.notna(value) and math.isfinite(value) and value > 0
            }
            if action:
                actions[row.ts.isoformat()] = action
        return actions

    def _restated(self, existing: pd.DataFrame, overlap: pd.DataFrame, raw: pd.DataFrame) -> bool:
        """Compare the newest completed cache rows and look for newly reported actions."""
        old_actions = self._actions(existing)
        if self._observed_actions(old_actions, raw) != old_actions:
            return True
        return self._prices_changed(overlap, raw)

    @classmethod
    def _observed_actions(cls, previous: dict, bars: pd.DataFrame) -> dict:
        observed = {ts.isoformat() for ts in bars["ts"]}
        retained = {ts: action for ts, action in previous.items() if ts not in observed}
        return retained | cls._actions(bars)

    def _prices_changed(self, old: pd.DataFrame, raw: pd.DataFrame) -> bool:
        m = old.merge(raw, on="ts", suffixes=("_old", ""))
        prices = ["open", "high", "low", "close"]
        return any(
            ((m[col] - m[f"{col}_old"]).abs() / m[f"{col}_old"] > self.cfg.restatement_tolerance).any()
            for col in prices
        )

    @staticmethod
    def _tag(raw, prov: Provider, item: WatchlistItem, tf: Timeframe, now: datetime):
        if raw.empty:
            return raw.assign(venue=None, symbol=None, timeframe=None, data_class=None, ingested_at=None)
        df = raw.copy()
        df["venue"], df["symbol"], df["timeframe"] = prov.id, item.symbol, tf.value
        df["ingested_at"] = pd.Timestamp(now)
        age = pd.Timestamp(now) - (bar_end_times(df, item.asset_class, tf))
        df["data_class"] = [
            DataClass.HISTORICAL.value if a > pd.Timedelta(hours=24) else prov.caps.live_class.value
            for a in age
        ]
        return df


def frames_empty() -> pd.DataFrame:
    return pd.DataFrame(columns=BAR_COLUMNS).astype({"ts": "datetime64[us, UTC]"})


__all__ = ["AssetClass", "DataService", "UpdateResult"]
