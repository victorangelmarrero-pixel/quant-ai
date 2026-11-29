"""US equity session calendar (NYSE regular hours) using zoneinfo.

Rule-based holidays from 2000 plus documented ad-hoc closures. Early closes before
2010 are approximate. Validation surfaces discrepancies against the model.
Extended hours are not modelled: only 09:30-16:00 ET (13:00 on early-close days).
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from quant_ai.data.models import AssetClass, Timeframe


class UnsupportedCalendarDate(ValueError):
    pass


NYSE_START = date(2000, 1, 1)


def _require_supported(d: date) -> None:
    if d < NYSE_START:
        raise UnsupportedCalendarDate(f"NYSE calendar supports dates from {NYSE_START}, got {d}")


NY = ZoneInfo("America/New_York")
OPEN_T = time(9, 30)
CLOSE_T = time(16, 0)
EARLY_CLOSE_T = time(13, 0)
AD_HOC_CLOSURES = {
    date(2001, 9, 11): "September 11 attacks",
    date(2001, 9, 12): "September 11 attacks",
    date(2001, 9, 13): "September 11 attacks",
    date(2001, 9, 14): "September 11 attacks",
    date(2004, 6, 11): "Ronald Reagan national day of mourning",
    date(2007, 1, 2): "Gerald Ford national day of mourning",
    date(2012, 10, 29): "Hurricane Sandy",
    date(2012, 10, 30): "Hurricane Sandy",
    date(2018, 12, 5): "George H. W. Bush national day of mourning",
    date(2025, 1, 9): "Jimmy Carter national day of mourning",
}


def _easter(year: int) -> date:
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    el = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * el) // 451
    month = (h + el - 7 * m + 114) // 31
    return date(year, month, ((h + el - 7 * m + 114) % 31) + 1)


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    first = date(year, month, 1)
    return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (n - 1))


def _last_weekday(year: int, month: int, weekday: int) -> date:
    nxt = date(year + (month == 12), month % 12 + 1, 1)
    last = nxt - timedelta(days=1)
    return last - timedelta(days=(last.weekday() - weekday) % 7)


def _observed(d: date) -> date:
    return d - timedelta(days=1) if d.weekday() == 5 else d + timedelta(days=1) if d.weekday() == 6 else d


@lru_cache(maxsize=32)
def holidays(year: int) -> dict[date, str]:
    _require_supported(date(year, 1, 1))
    h: dict[date, str] = {}
    ny = date(year, 1, 1)
    if ny.weekday() != 5:  # Saturday New Year: NYSE does not close the prior Friday
        h[_observed(ny)] = "New Year's Day"
    if year >= 1998:
        h[_nth_weekday(year, 1, 0, 3)] = "Martin Luther King Jr. Day"
    h[_nth_weekday(year, 2, 0, 3)] = "Washington's Birthday"
    h[_easter(year) - timedelta(days=2)] = "Good Friday"
    h[_last_weekday(year, 5, 0)] = "Memorial Day"
    if year >= 2022:
        h[_observed(date(year, 6, 19))] = "Juneteenth"
    h[_observed(date(year, 7, 4))] = "Independence Day"
    h[_nth_weekday(year, 9, 0, 1)] = "Labor Day"
    h[_nth_weekday(year, 11, 3, 4)] = "Thanksgiving Day"
    h[_observed(date(year, 12, 25))] = "Christmas Day"
    return h


def is_session(d: date) -> bool:
    _require_supported(d)
    return d.weekday() < 5 and d not in holidays(d.year) and d not in AD_HOC_CLOSURES


def is_early_close(d: date) -> bool:
    """Regular early-close patterns, approximate before 2010."""
    if not is_session(d):
        return False
    if d == _nth_weekday(d.year, 11, 3, 4) + timedelta(days=1):
        return True
    if d.month == 12 and d.day == 24:
        return True
    if d.month == 7:
        independence = date(d.year, 7, 4)
        # July 3 is a full closure if July 4 is Saturday. Friday July 1
        # is not automatically an early close before a Monday observation.
        return d.day == 3 and independence.weekday() < 5
    return False


def session_bounds(d: date) -> tuple[datetime, datetime] | None:
    """(open, close) in UTC for a session date, or None if the market is closed."""
    if not is_session(d):
        return None
    close_t = EARLY_CLOSE_T if is_early_close(d) else CLOSE_T
    return (
        datetime.combine(d, OPEN_T, tzinfo=NY).astimezone(UTC),
        datetime.combine(d, close_t, tzinfo=NY).astimezone(UTC),
    )


def session_bar_starts(d: date, tf: Timeframe) -> list[datetime]:
    b = session_bounds(d)
    if b is None:
        return []
    if tf is Timeframe.D1:
        return [b[0]]
    step, out, t = timedelta(seconds=tf.seconds), [], b[0]
    while t < b[1]:
        out.append(t)
        t += step
    return out


def bar_end(asset_class: AssetClass, tf: Timeframe, start: datetime) -> datetime:
    step = timedelta(seconds=tf.seconds)
    if not asset_class.is_us_session:
        return start + step
    b = session_bounds(start.astimezone(NY).date())
    if b is None:
        return start + step
    return b[1] if tf is Timeframe.D1 else min(start + step, b[1])


def expected_bar_starts(
    asset_class: AssetClass, tf: Timeframe, start: datetime, end: datetime
) -> pd.DatetimeIndex:
    """All bar start times in [start, end] that should exist. Never includes gaps' fill."""
    if not asset_class.is_us_session:
        s = tf.seconds
        first = int(pd.Timestamp(start).ceil(f"{s}s").timestamp())
        secs = np.arange(first, int(end.timestamp()) + 1, s, dtype="int64")
        return pd.to_datetime(secs, unit="s", utc=True).as_unit("us")
    out: list[datetime] = []
    d, last = start.astimezone(NY).date(), end.astimezone(NY).date()
    _require_supported(d)
    _require_supported(last)
    while d <= last:
        out += [t for t in session_bar_starts(d, tf) if start <= t <= end]
        d += timedelta(days=1)
    return pd.DatetimeIndex(out, tz="UTC").as_unit("us")


def latest_complete_bar_start(asset_class: AssetClass, tf: Timeframe, now: datetime) -> datetime | None:
    """Start of the most recent bar that has fully closed by `now`."""
    if not asset_class.is_us_session:
        s = tf.seconds
        return datetime.fromtimestamp((int(now.timestamp()) // s) * s - s, tz=UTC)
    d = now.astimezone(NY).date()
    _require_supported(d)
    for back in range(0, 11):
        day = d - timedelta(days=back)
        if day < NYSE_START:
            break
        for start in reversed(session_bar_starts(day, tf)):
            if bar_end(asset_class, tf, start) <= now:
                return start
    return None


def completed_bars(df: pd.DataFrame, asset_class: AssetClass, tf: Timeframe, now: datetime):
    """Keep only bars that have fully closed at `now` (drops a still-forming bar)."""
    if df.empty:
        return df
    done = bar_end_times(df, asset_class, tf) <= now
    return df[done].reset_index(drop=True)


def bar_end_times(df: pd.DataFrame, asset_class: AssetClass, tf: Timeframe) -> pd.Series:
    """When each bar's information becomes available (its close time), as UTC timestamps."""
    if df.empty or not asset_class.is_us_session:
        return df["ts"] + pd.Timedelta(seconds=tf.seconds)
    ends = [bar_end(asset_class, tf, t) for t in df["ts"]]
    return pd.Series(pd.DatetimeIndex(ends, tz="UTC"), index=df.index)


def age_in_bars(asset_class: AssetClass, tf: Timeframe, bar_ts: datetime, now: datetime) -> int:
    """Completed bars that exist after `bar_ts` as of `now` (market-time age: closed hours and
    weekends do not age a signal)."""
    latest = latest_complete_bar_start(asset_class, tf, now)
    if asset_class.is_us_session:
        _require_supported(bar_ts.astimezone(NY).date())
    if latest is None or bar_ts >= latest:
        return 0
    if not asset_class.is_us_session:
        return (int(latest.timestamp()) // tf.seconds) - (int(bar_ts.timestamp()) // tf.seconds)
    return len(expected_bar_starts(asset_class, tf, bar_ts + timedelta(microseconds=1), latest))
