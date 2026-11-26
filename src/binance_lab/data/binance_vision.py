"""Binance Vision (data.binance.vision) USD-M Futures historical data fetcher and cache."""

from __future__ import annotations

import io
import urllib.error
import urllib.request
import zipfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd

BASE_URL = "https://data.binance.vision/data/futures/um"

KLINE_COLUMNS = [
    "open_time",
    "open",
    "high",
    "low",
    "close",
    "volume",
    "close_time",
    "quote_volume",
    "count",
    "taker_buy_volume",
    "taker_buy_quote_volume",
    "ignore",
]

VALID_INTERVALS = {
    "1m", "3m", "5m", "15m", "30m",
    "1h", "2h", "4h", "6h", "8h", "12h",
    "1d", "3d", "1w",
}


def _to_utc_datetime_series(raw: pd.Series) -> pd.Series:
    """Convert Unix timestamps (ms or us) or ISO strings to UTC datetime64."""
    numeric = pd.to_numeric(raw, errors="coerce")
    if numeric.notna().all():
        max_val = float(numeric.max())
        unit = "us" if max_val > 1e14 else "ms"
        return pd.to_datetime(numeric.astype("int64"), unit=unit, utc=True)
    return pd.to_datetime(raw, utc=True)


def parse_klines_csv(content: bytes | str) -> pd.DataFrame:
    """Parse Binance USD-M Futures klines CSV (handles with or without header row)."""
    text = content.decode("utf-8") if isinstance(content, bytes) else content
    first_line = text.lstrip().splitlines()[0] if text.strip() else ""
    has_header = first_line.startswith("open_time")

    df = pd.read_csv(
        io.StringIO(text),
        header=0 if has_header else None,
        names=None if has_header else KLINE_COLUMNS,
    )
    if len(df.columns) >= 12 and not has_header:
        df.columns = KLINE_COLUMNS[: len(df.columns)]

    df = df[["open_time", "open", "high", "low", "close", "volume", "close_time", "quote_volume"]].copy()
    df["open_time"] = _to_utc_datetime_series(df["open_time"])
    df["close_time"] = _to_utc_datetime_series(df["close_time"])
    for col in ("open", "high", "low", "close", "volume", "quote_volume"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df.dropna(subset=["open_time", "open", "high", "low", "close"]).reset_index(drop=True)
    return df


def parse_funding_csv(content: bytes | str) -> pd.DataFrame:
    """Parse Binance USD-M Futures fundingRate CSV."""
    text = content.decode("utf-8") if isinstance(content, bytes) else content
    if not text.strip():
        return pd.DataFrame(columns=["calc_time", "funding_interval_hours", "last_funding_rate"])

    first_line = text.lstrip().splitlines()[0]
    has_header = "calc_time" in first_line

    df = pd.read_csv(
        io.StringIO(text),
        header=0 if has_header else None,
        names=None if has_header else ["calc_time", "funding_interval_hours", "last_funding_rate"],
    )
    df["calc_time"] = _to_utc_datetime_series(df["calc_time"])
    df["funding_interval_hours"] = pd.to_numeric(df["funding_interval_hours"], errors="coerce").fillna(8).astype(int)
    df["last_funding_rate"] = pd.to_numeric(df["last_funding_rate"], errors="coerce")
    df = df.dropna(subset=["calc_time", "last_funding_rate"]).reset_index(drop=True)
    return df[["calc_time", "funding_interval_hours", "last_funding_rate"]]


def _download_zip_csv(url: str, cache_path: Path, timeout: int = 20) -> bytes | None:
    """Download a Binance Vision zip file, extract its CSV, and cache it locally.

    Returns None on HTTP 404 (e.g., month not yet published).
    """
    if cache_path.exists():
        return cache_path.read_bytes()

    cache_path.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": "binance-strategy-lab/0.1"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw_zip = resp.read()
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise RuntimeError(f"Failed downloading {url}: HTTP {exc.code}") from exc

    with zipfile.ZipFile(io.BytesIO(raw_zip)) as zf:
        csv_names = [n for n in zf.namelist() if n.endswith(".csv")]
        if not csv_names:
            return None
        csv_bytes = zf.read(csv_names[0])

    cache_path.write_bytes(csv_bytes)
    return csv_bytes


def _iter_months(start_d: date, end_d: date) -> list[tuple[int, int]]:
    months: list[tuple[int, int]] = []
    y, m = start_d.year, start_d.month
    while (y, m) <= (end_d.year, end_d.month):
        months.append((y, m))
        m += 1
        if m > 12:
            m = 1
            y += 1
    return months


def _parse_date(value: str | date | datetime) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return datetime.strptime(value, "%Y-%m-%d").date()


def fetch_futures_klines(
    symbol: str,
    interval: str,
    start_date: str | date,
    end_date: str | date,
    cache_dir: str | Path = "data_cache",
    max_workers: int = 8,
) -> pd.DataFrame:
    """Fetch USD-M Futures OHLCV candles from Binance Vision (monthly + daily fallback)."""
    from concurrent.futures import ThreadPoolExecutor

    symbol = symbol.upper()
    if interval not in VALID_INTERVALS:
        raise ValueError(f"Unsupported interval '{interval}'. Valid: {sorted(VALID_INTERVALS)}")

    start_d = _parse_date(start_date)
    end_d = _parse_date(end_date)
    if end_d < start_d:
        raise ValueError("end_date must be >= start_date")

    root = Path(cache_dir) / "klines" / symbol / interval
    months = _iter_months(start_d, end_d)

    def _fetch_month(ym_tuple: tuple[int, int]) -> tuple[tuple[int, int], bytes | None]:
        year, month = ym_tuple
        ym = f"{year:04d}-{month:02d}"
        monthly_url = f"{BASE_URL}/monthly/klines/{symbol}/{interval}/{symbol}-{interval}-{ym}.zip"
        monthly_cache = root / f"{symbol}-{interval}-{ym}.csv"
        return ym_tuple, _download_zip_csv(monthly_url, monthly_cache)

    frames: list[pd.DataFrame] = []
    missing_months: list[tuple[int, int]] = []

    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        for ym_tuple, csv_bytes in pool.map(_fetch_month, months):
            if csv_bytes is not None:
                frames.append(parse_klines_csv(csv_bytes))
            else:
                missing_months.append(ym_tuple)

        # Fallback to daily files in parallel only for recent/incomplete months
        # (historical months >45 days before end_d without a monthly archive are pre-listing).
        recent_cutoff = end_d - timedelta(days=45)
        daily_tasks: list[tuple[str, Path]] = []
        for year, month in missing_months:
            month_start = max(start_d, date(year, month, 1))
            next_month = date(year + (month == 12), (month % 12) + 1, 1)
            month_end = min(end_d, next_month - timedelta(days=1))
            if month_end < recent_cutoff:
                continue
            cur = month_start
            while cur <= month_end:
                ymd = cur.strftime("%Y-%m-%d")
                daily_url = f"{BASE_URL}/daily/klines/{symbol}/{interval}/{symbol}-{interval}-{ymd}.zip"
                daily_cache = root / "daily" / f"{symbol}-{interval}-{ymd}.csv"
                daily_tasks.append((daily_url, daily_cache))
                cur += timedelta(days=1)

        if daily_tasks:
            for day_bytes in pool.map(lambda args: _download_zip_csv(*args), daily_tasks):
                if day_bytes is not None:
                    frames.append(parse_klines_csv(day_bytes))

    if not frames:
        raise RuntimeError(
            f"No kline data found on Binance Vision for {symbol} ({interval}) between {start_d} and {end_d}."
        )

    df = pd.concat(frames, ignore_index=True)
    df = df.drop_duplicates(subset=["open_time"]).sort_values("open_time").reset_index(drop=True)

    start_ts = pd.Timestamp(datetime(start_d.year, start_d.month, start_d.day, tzinfo=timezone.utc))
    end_ts = pd.Timestamp(
        datetime(end_d.year, end_d.month, end_d.day, 23, 59, 59, 999000, tzinfo=timezone.utc)
    )
    df = df[(df["open_time"] >= start_ts) & (df["open_time"] <= end_ts)].reset_index(drop=True)
    return df


def fetch_futures_funding_rates(
    symbol: str,
    start_date: str | date,
    end_date: str | date,
    cache_dir: str | Path = "data_cache",
    max_workers: int = 8,
) -> tuple[pd.DataFrame, list[str]]:
    """Fetch USD-M Futures monthly funding rates from Binance Vision.

    Returns `(funding_df, missing_months)`.
    """
    from concurrent.futures import ThreadPoolExecutor

    symbol = symbol.upper()
    start_d = _parse_date(start_date)
    end_d = _parse_date(end_date)

    root = Path(cache_dir) / "fundingRate" / symbol
    months = _iter_months(start_d, end_d)

    def _fetch_funding_month(ym_tuple: tuple[int, int]) -> tuple[str, bytes | None]:
        year, month = ym_tuple
        ym = f"{year:04d}-{month:02d}"
        url = f"{BASE_URL}/monthly/fundingRate/{symbol}/{symbol}-fundingRate-{ym}.zip"
        cache_path = root / f"{symbol}-fundingRate-{ym}.csv"
        return ym, _download_zip_csv(url, cache_path)

    frames: list[pd.DataFrame] = []
    missing_months: list[str] = []

    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        for ym, csv_bytes in pool.map(_fetch_funding_month, months):
            if csv_bytes is not None:
                frames.append(parse_funding_csv(csv_bytes))
            else:
                missing_months.append(ym)

    if not frames:
        empty = pd.DataFrame(columns=["calc_time", "funding_interval_hours", "last_funding_rate"])
        return empty, missing_months

    df = pd.concat(frames, ignore_index=True)
    df = df.drop_duplicates(subset=["calc_time"]).sort_values("calc_time").reset_index(drop=True)
    return df, missing_months


def align_funding_to_klines(klines: pd.DataFrame, funding: pd.DataFrame) -> pd.DataFrame:
    """Attach a `funding_rate` column to klines by matching `calc_time` into `[open_time, close_time]`."""
    out = klines.sort_values("open_time").reset_index(drop=True).copy()
    out["funding_rate"] = 0.0

    if funding.empty or out.empty:
        return out

    open_ns = out["open_time"].astype("int64").to_numpy()
    if "close_time" in out.columns and out["close_time"].notna().all():
        close_ns = out["close_time"].astype("int64").to_numpy()
    else:
        # Infer bar close time from median spacing
        diffs = np.diff(open_ns)
        step = int(np.median(diffs)) if len(diffs) > 0 else 3_600_000_000_000
        close_ns = open_ns + step - 1

    calc_ns = funding["calc_time"].astype("int64").to_numpy()
    rates = funding["last_funding_rate"].astype(float).to_numpy()

    # For each funding timestamp, find the latest bar whose open_time <= calc_time
    idx = np.searchsorted(open_ns, calc_ns, side="right") - 1
    aligned = np.zeros(len(out), dtype=float)
    for k, bar_idx in enumerate(idx):
        if 0 <= bar_idx < len(out) and open_ns[bar_idx] <= calc_ns[k] <= close_ns[bar_idx]:
            aligned[bar_idx] += rates[k]

    out["funding_rate"] = aligned
    return out


def fetch_futures_dataset(
    symbol: str,
    interval: str,
    start_date: str | date,
    end_date: str | date,
    cache_dir: str | Path = "data_cache",
    include_funding: bool = True,
) -> tuple[pd.DataFrame, str]:
    """Fetch OHLCV + aligned historical funding rates for Binance USD-M Futures.

    Returns `(df, coverage_note)`.
    """
    klines = fetch_futures_klines(symbol, interval, start_date, end_date, cache_dir=cache_dir)
    if not include_funding:
        klines["funding_rate"] = 0.0
        return klines, "Funding rate disabled."

    funding, missing_months = fetch_futures_funding_rates(
        symbol, start_date, end_date, cache_dir=cache_dir
    )
    merged = align_funding_to_klines(klines, funding)

    if missing_months:
        note = (
            f"Binance Vision 월간 펀딩비 아카이브 미발행 월({', '.join(missing_months)})은 "
            f"0%로 처리되었습니다."
        )
    else:
        note = f"Binance Vision 실제 펀딩비 {int((merged['funding_rate'] != 0).sum())}건 반영"
    return merged, note


def load_local_csv(csv_path: str | Path) -> pd.DataFrame:
    """Load OHLCV (+ optional funding_rate) from a user-provided local CSV file."""
    path = Path(csv_path)
    df = pd.read_csv(path)
    if "open_time" not in df.columns and "timestamp" in df.columns:
        df = df.rename(columns={"timestamp": "open_time"})
    df["open_time"] = _to_utc_datetime_series(df["open_time"])
    for col in ("open", "high", "low", "close", "volume"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    if "funding_rate" in df.columns:
        df["funding_rate"] = pd.to_numeric(df["funding_rate"], errors="coerce").fillna(0.0)
    else:
        df["funding_rate"] = 0.0
    return df.dropna(subset=["open_time", "open", "high", "low", "close"]).sort_values("open_time").reset_index(drop=True)
