"""Upbit KRW Spot historical candle fetcher and local CSV cache.

Uses HTTP/1.1 Keep-Alive (`http.client.HTTPSConnection`) per thread plus a
process-wide rate limiter (~8.5 req/sec) to avoid repeated TLS handshakes and
respect Upbit's public candle quota (10 req/sec).
"""

from __future__ import annotations

import http.client
import json
import threading
import time
import urllib.parse
from pathlib import Path

import pandas as pd

UPBIT_HOST = "api.upbit.com"
UPBIT_API_BASE = f"https://{UPBIT_HOST}/v1"

_rate_lock = threading.Lock()
_next_allowed_time = 0.0
_tls = threading.local()


def _acquire_slot(min_interval: float = 0.118) -> None:
    """Thread-safe global rate limiter (~8.5 requests/sec across all threads)."""
    global _next_allowed_time
    with _rate_lock:
        now = time.monotonic()
        if now < _next_allowed_time:
            sleep_for = _next_allowed_time - now
            _next_allowed_time += min_interval
        else:
            sleep_for = 0.0
            _next_allowed_time = now + min_interval
    if sleep_for > 0:
        time.sleep(sleep_for)


def _get_conn() -> http.client.HTTPSConnection:
    conn = getattr(_tls, "conn", None)
    if conn is None:
        conn = http.client.HTTPSConnection(UPBIT_HOST, timeout=20)
        _tls.conn = conn
    return conn


def _reset_conn() -> None:
    conn = getattr(_tls, "conn", None)
    if conn is not None:
        try:
            conn.close()
        except Exception:
            pass
    _tls.conn = None


def _upbit_get_json(path_or_url: str, max_retries: int = 8, min_interval: float = 0.118) -> list[dict]:
    """Perform a Keep-Alive GET request against Upbit public REST API with 429 retry backoff."""
    if path_or_url.startswith("http"):
        parsed = urllib.parse.urlsplit(path_or_url)
        path = parsed.path + (f"?{parsed.query}" if parsed.query else "")
    else:
        path = path_or_url

    headers = {
        "User-Agent": "binance-strategy-lab/0.1",
        "Accept": "application/json",
        "Connection": "keep-alive",
    }

    for attempt in range(max_retries):
        _acquire_slot(min_interval=min_interval)
        try:
            conn = _get_conn()
            conn.request("GET", path, headers=headers)
            resp = conn.getresponse()
            body = resp.read()
            status = resp.status
            rem = resp.getheader("Remaining-Req", "") or ""
            if status == 200:
                if "sec=0" in rem:
                    time.sleep(0.35)
                return json.loads(body.decode("utf-8"))
            if status == 429:
                time.sleep(0.75 * (attempt + 1))
                continue
            if status in (500, 502, 503, 504):
                _reset_conn()
                time.sleep(1.0 * (attempt + 1))
                continue
            raise RuntimeError(f"Upbit HTTP {status} for {path}: {body[:200]!r}")
        except (http.client.HTTPException, OSError, TimeoutError):
            _reset_conn()
            if attempt == max_retries - 1:
                raise
            time.sleep(0.8 * (attempt + 1))

    raise RuntimeError(f"Exceeded max retries for {path}")


def fetch_upbit_krw_candles(
    market: str,
    unit_minutes: int = 240,
    start_utc: str = "2017-09-25T00:00:00Z",
    end_utc: str = "2026-11-26T00:00:00Z",
    cache_dir: str | Path = "data_cache/upbit",
    request_delay: float = 0.118,
) -> pd.DataFrame:
    """Fetch Upbit KRW spot minute candles (e.g., 240m = 4h) and cache locally."""
    market = market.upper()
    cache_root = Path(cache_dir) / f"{unit_minutes}m"
    cache_root.mkdir(parents=True, exist_ok=True)
    cache_file = cache_root / f"{market}_{unit_minutes}m.csv"

    start_ts = pd.Timestamp(start_utc)
    if start_ts.tzinfo is None:
        start_ts = start_ts.tz_localize("UTC")
    end_ts = pd.Timestamp(end_utc)
    if end_ts.tzinfo is None:
        end_ts = end_ts.tz_localize("UTC")

    if cache_file.exists():
        cached = pd.read_csv(cache_file)
        cached["open_time"] = pd.to_datetime(cached["open_time"], utc=True)
        for col in ("open", "high", "low", "close", "volume", "funding_rate"):
            cached[col] = pd.to_numeric(cached[col], errors="coerce")
        cached = (
            cached.dropna(subset=["open_time", "open", "high", "low", "close"])
            .sort_values("open_time")
            .reset_index(drop=True)
        )
        if not cached.empty:
            return cached[(cached["open_time"] >= start_ts) & (cached["open_time"] <= end_ts)].reset_index(drop=True)

    rows_by_ts: dict[str, dict[str, object]] = {}
    cursor = end_ts.strftime("%Y-%m-%dT%H:%M:%SZ")
    start_iso = start_ts.strftime("%Y-%m-%dT%H:%M:%S")

    while True:
        qs = urllib.parse.urlencode({"market": market, "to": cursor, "count": 200})
        path = f"/v1/candles/minutes/{unit_minutes}?{qs}"
        chunk = _upbit_get_json(path, min_interval=request_delay)
        if not chunk:
            break

        oldest_str = None
        for item in chunk:
            ts_str = str(item["candle_date_time_utc"])
            oldest_str = ts_str
            rows_by_ts[ts_str] = {
                "open_time": ts_str + "Z",
                "open": float(item["opening_price"]),
                "high": float(item["high_price"]),
                "low": float(item["low_price"]),
                "close": float(item["trade_price"]),
                "volume": float(item["candle_acc_trade_volume"]),
                "quote_volume": float(item["candle_acc_trade_price"]),
                "funding_rate": 0.0,
            }

        if len(chunk) < 200 or oldest_str is None or oldest_str <= start_iso:
            break

        next_cursor = oldest_str + "Z"
        if next_cursor == cursor:
            break
        cursor = next_cursor

    if not rows_by_ts:
        raise RuntimeError(f"No Upbit candles returned for {market} ({unit_minutes}m)")

    df = pd.DataFrame(rows_by_ts.values())
    df["open_time"] = pd.to_datetime(df["open_time"], utc=True)
    df = df.drop_duplicates(subset=["open_time"]).sort_values("open_time").reset_index(drop=True)
    df.to_csv(cache_file, index=False)

    return df[(df["open_time"] >= start_ts) & (df["open_time"] <= end_ts)].reset_index(drop=True)
