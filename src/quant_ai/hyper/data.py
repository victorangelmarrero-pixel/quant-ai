"""History: Hyperliquid candles and funding, plus Binance's public futures archive for the years before.

Hyperliquid serves only the last 5000 four-hour candles (about 27 months). Earlier years come from another exchange
(https://data.binance.vision, USDT-margined perpetuals) and every row says which one, in `source`.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import httpx
import numpy as np
import pandas as pd

from quant_ai.hyper.client import InfoClient

ROOT = Path("data/hyper")
BAR = 4 * 3_600_000
COINS = ("ETH", "SOL", "XRP", "DOGE", "HYPE", "AVAX", "LINK", "SUI")
ALL = ("BTC", *COINS)
ARCHIVE = "https://data.binance.vision/data/futures/um/monthly"
LISTING = "https://s3-ap-northeast-1.amazonaws.com/data.binance.vision"
COLUMNS = ["time", "open", "high", "low", "close", "volume", "taker_buy"]


def ms(day: str) -> int:
    return int(pd.Timestamp(day, tz="UTC").timestamp() * 1000)


def write(frame: pd.DataFrame, path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    frame.to_parquet(tmp, index=False)
    tmp.replace(path)


def merge(old: pd.DataFrame | None, new: pd.DataFrame) -> pd.DataFrame:
    """Rows already stored win: history that was used once does not change under a finished study."""
    frame = new if old is None else pd.concat([old, new])
    return frame.drop_duplicates("time", keep="first").sort_values("time", ignore_index=True)


# ---------------------------------------------------------------- Hyperliquid
def fetch_hyperliquid(client: InfoClient, coins=ALL, *, root=ROOT, now=None, funding_from="2024-09-01"):
    now = now or int(time.time() * 1000)
    for coin in coins:
        path = root / "hyperliquid" / f"{coin}-4h.parquet"
        rows = client.candles(coin, "4h", 0, now)
        # The candle that is still open is dropped: only finished ones are ever stored.
        frame = pd.DataFrame([[r["t"], *(float(r[k]) for k in "ohlcv"), np.nan] for r in rows if r["t"] + BAR <= now],
                             columns=COLUMNS)  # fmt: skip
        write(merge(pd.read_parquet(path) if path.exists() else None, frame), path)
        path = root / "hyperliquid" / f"{coin}-funding.parquet"
        old = pd.read_parquet(path) if path.exists() else None
        start = int(old["time"].iloc[-1]) + 1 if old is not None and len(old) else ms(funding_from)
        rows = client.funding(coin, start, now)
        frame = pd.DataFrame([[r["time"], float(r["fundingRate"])] for r in rows], columns=["time", "rate"])
        write(merge(old, frame), path)


# ---------------------------------------------------------------- Binance archive
def _rows(content: bytes) -> list[list[str]]:
    with zipfile.ZipFile(io.BytesIO(content)) as z:
        rows = list(csv.reader(io.TextIOWrapper(z.open(z.namelist()[0]))))
    return rows[1:] if rows and not rows[0][0].isdigit() else rows


def _get(http: httpx.Client, url: str) -> bytes | None:
    for attempt in range(4):
        try:
            r = http.get(url)
            if r.status_code == 404:
                return None
            r.raise_for_status()
            return r.content
        except httpx.HTTPError:
            if attempt == 3:
                raise
            time.sleep(2**attempt)


def archive_symbols(http: httpx.Client) -> list[str]:
    """Every USDT perpetual that ever had 4-hour files, including the ones later removed."""
    out, marker = [], ""
    while True:
        r = http.get(LISTING, params={"delimiter": "/", "prefix": "data/futures/um/monthly/klines/", "marker": marker})
        r.raise_for_status()
        out += re.findall(r"<Prefix>data/futures/um/monthly/klines/([^/<]+)/</Prefix>", r.text)
        found = re.search(r"<NextMarker>([^<]+)</NextMarker>", r.text)
        if not found:
            return [s for s in out if re.fullmatch(r"[A-Z0-9]+USDT", s)]
        marker = found[1]


def fetch_archive(symbols, first: str, last: str, *, root=ROOT, workers=12, funding=True):
    """Monthly files. A month that does not exist (not listed yet, or already removed) is simply absent."""
    months = [str(m) for m in pd.period_range(first, last, freq="M")]
    with httpx.Client(timeout=30, limits=httpx.Limits(max_connections=workers)) as http, ThreadPoolExecutor(workers) as ex:
        for s in symbols:
            path = root / "binance" / f"{s}-4h.parquet"
            if not path.exists():
                urls = [f"{ARCHIVE}/klines/{s}/4h/{s}-4h-{m}.zip" for m in months]
                rows = [r for c in ex.map(lambda u: _get(http, u), urls) if c for r in _rows(c)]
                # quote volume (column 7) is not needed: dollars are close × volume, the same as on Hyperliquid
                frame = pd.DataFrame([[int(r[0]), *(float(v) for v in r[1:6]), float(r[9])] for r in rows], columns=COLUMNS)
                write(merge(None, frame), path)
            path = root / "binance" / f"{s}-funding.parquet"
            if funding and not path.exists():
                urls = [f"{ARCHIVE}/fundingRate/{s}/{s}-fundingRate-{m}.zip" for m in months]
                rows = [r for c in ex.map(lambda u: _get(http, u), urls) if c for r in _rows(c)]
                write(merge(None, pd.DataFrame([[int(r[0]), float(r[2])] for r in rows], columns=["time", "rate"])), path)


# ---------------------------------------------------------------- checks
def check_candles(f: pd.DataFrame) -> dict:
    """Problems are counted and located, never repaired silently."""
    t = f["time"].to_numpy()
    p = f[["open", "high", "low", "close"]].to_numpy(float)
    bad = (~np.isfinite(p)).any(1) | (p <= 0).any(1) | (p[:, 1] < p.max(1)) | (p[:, 2] > p.min(1)) | (f["volume"] < 0)
    step = np.diff(t)
    jump = np.abs(np.log(np.where(p[1:, 0] > 0, p[1:, 0], np.nan) / np.where(p[:-1, 3] > 0, p[:-1, 3], np.nan)))
    return {
        "rows": len(f), "first": _iso(t[0]) if len(t) else None, "last": _iso(t[-1]) if len(t) else None,
        "missing": int((step[step > BAR] // BAR - 1).sum()), "gaps_at": [_iso(x) for x in t[1:][step > BAR][:20]],
        "duplicated_or_unordered": int((step <= 0).sum()), "off_grid": int((t % BAR != 0).sum()), "invalid": int(bad.sum()),
        "open_jumps_over_20pct": int((jump > 0.2).sum()), "no_volume": int((f["volume"] == 0).sum()),
    }  # fmt: skip


def _iso(t) -> str:
    return pd.Timestamp(int(t), unit="ms", tz="UTC").strftime("%Y-%m-%d %H:%M")


# ---------------------------------------------------------------- panel
@dataclass
class Panel:
    """Aligned matrices (coins × bars). A coin that did not exist, or a missing candle, is NaN."""

    coins: tuple[str, ...]
    time: np.ndarray
    open: np.ndarray
    high: np.ndarray
    low: np.ndarray
    close: np.ndarray
    volume: np.ndarray
    taker_buy: np.ndarray
    paid: np.ndarray  # sum of the funding rates charged while each bar was open
    rate8h: np.ndarray  # latest rate known at the close of each bar, scaled to eight hours
    funding_ok: np.ndarray  # False where a payment is missing for that bar
    source: np.ndarray  # 1 Hyperliquid, 0 Binance, per bar

    def row(self, coin: str) -> int:
        return self.coins.index(coin)

    def at(self, day: str) -> int:
        return int(np.searchsorted(self.time, ms(day)))

    def cut(self, end: int) -> Panel:
        """Only the bars before `end`, for tests that check nothing looks ahead."""
        part = {k: (v[..., :end] if isinstance(v, np.ndarray) else v) for k, v in self.__dict__.items()}
        return Panel(**part)

    def fingerprint(self) -> str:
        h = hashlib.sha256()
        for k, v in self.__dict__.items():
            h.update(k.encode() + (v.tobytes() if isinstance(v, np.ndarray) else repr(v).encode()))
        return h.hexdigest()[:16]


def funding_per_bar(times: np.ndarray, frame: pd.DataFrame, hours: np.ndarray):
    """Payments grouped by the bar in which they are charged.

    A payment stamped at the exact start of a bar belongs to the bar before: a position opened at that same moment
    was not there when it was charged. Stamps arrive a few milliseconds late, so one minute of slack is given.
    """
    paid, rate8h = np.zeros(len(times)), np.full(len(times), np.nan)
    count = np.zeros(len(times))
    t, r = frame["time"].to_numpy(np.int64), frame["rate"].to_numpy(float)
    if len(t):
        at = np.searchsorted(times, t - 60_000, "right") - 1
        inside = (at >= 0) & (t - 60_000 < times[np.maximum(at, 0)] + BAR)
        np.add.at(paid, at[inside], r[inside])
        np.add.at(count, at[inside], 1)
        # Known at the close of bar i: stamped no later than that close (plus the same slack), and not stale.
        last = np.searchsorted(t, times + BAR + 60_000, "right") - 1
        fresh = (last >= 0) & (times + BAR - t[np.maximum(last, 0)] <= 9 * 3_600_000)
        rate8h[fresh] = r[last[fresh]] * 8 / hours[fresh]
    return paid, rate8h, count


def load_panel(coins=ALL, *, root=ROOT, end: str | None = None, switch=True) -> Panel:
    """Binance until Hyperliquid's first candle of each coin, Hyperliquid afterwards."""
    frames = {}
    for c in coins:
        parts = []
        hl = root / "hyperliquid" / f"{c}-4h.parquet"
        h = pd.read_parquet(hl) if switch and hl.exists() else None
        old = root / "binance" / f"{c}USDT-4h.parquet"
        # HYPE traded on Hyperliquid first, so its Binance history adds nothing.
        if old.exists():
            b = pd.read_parquet(old)
            parts.append(b[b["time"] < h["time"].iloc[0]].assign(source=0) if h is not None else b.assign(source=0))
        if h is not None:
            parts.append(h.assign(source=1))
        if not parts:
            if not end or c != "HYPE" or ms(end) > ms("2024-12-05"):
                raise FileNotFoundError(f"faltan las velas de {c}")
            parts.append(pd.DataFrame(columns=[*COLUMNS, "source"], dtype=float))  # it did not exist yet
        frames[c] = pd.concat(parts).set_index("time")
    live = [f for f in frames.values() if len(f)]
    grid = np.arange(min(f.index[0] for f in live), max(f.index[-1] for f in live) + BAR, BAR, dtype=np.int64)
    if end:
        grid = grid[grid < ms(end)]
    out = {k: np.full((len(coins), len(grid)), np.nan) for k in COLUMNS[1:]}
    source = np.zeros((len(coins), len(grid)), np.int8)
    paid, rate, ok = np.zeros(source.shape), np.full(source.shape, np.nan), np.zeros(source.shape, bool)
    for i, c in enumerate(coins):
        f = frames[c].reindex(grid)
        for k in out:
            out[k][i] = f[k]
        source[i] = f["source"].ffill().fillna(0)
        for venue, name in ((0, f"binance/{c}USDT-funding.parquet"), (1, f"hyperliquid/{c}-funding.parquet")):
            path = root / name
            mask = source[i] == venue
            if not path.exists() or not mask.any():
                continue
            x = pd.read_parquet(path)
            hours = np.full(len(grid), 8.0 if venue == 0 else 1.0)
            p, r, n = funding_per_bar(grid, x, hours)
            paid[i, mask], rate[i, mask] = p[mask], r[mask]
            # Hyperliquid charges four times per bar. Binance charges every eight hours, so a day must have three.
            enough = n >= 4 if venue else pd.Series(n).rolling(2, min_periods=1).sum().to_numpy() >= 1
            ok[i, mask] = enough[mask]
    return Panel(tuple(coins), grid, *(out[k] for k in COLUMNS[1:]), paid, rate, ok, source)


def coverage(root=ROOT) -> dict:
    out = {}
    for venue in ("hyperliquid", "binance"):
        for path in sorted((root / venue).glob("*-4h.parquet")):
            f = pd.read_parquet(path)
            if len(f):
                fund = pd.read_parquet(str(path).replace("-4h", "-funding")) if Path(str(path).replace("-4h", "-funding")).exists() else []
                out[f"{venue}/{path.stem[:-3]}"] = check_candles(f) | {
                    "funding_rows": len(fund), "funding_first": _iso(fund["time"].iloc[0]) if len(fund) else None}  # fmt: skip
    return out


def main():
    import sys

    root = ROOT
    if "archive" in sys.argv:
        fetch_archive([f"{c}USDT" for c in ALL if c != "HYPE"], "2020-01", "2024-09", root=root)
    if "hyperliquid" in sys.argv:
        client = InfoClient()
        write_json(root / "markets.json", client.markets())
        fetch_hyperliquid(client, root=root)
    write_json(root / "coverage.json", coverage(root))


def write_json(path: Path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, indent=1, ensure_ascii=False))
    tmp.replace(path)


if __name__ == "__main__":
    main()
