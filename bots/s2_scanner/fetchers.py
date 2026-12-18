"""4h closed-candle fetchers for Upbit, Bithumb, Binance, and Yahoo Finance (US/KR/Macro)."""

from __future__ import annotations

import http.client
import json
import logging
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd

logger = logging.getLogger(__name__)

KST = ZoneInfo("Asia/Seoul")
NY_TZ = ZoneInfo("America/New_York")
IST = ZoneInfo("Asia/Kolkata")


def resample_60m_to_session_4h(
    df_60m: pd.DataFrame,
    source: str,
    *,
    now_utc: datetime | None = None,
    drop_unclosed: bool = True,
) -> pd.DataFrame:
    """Resample Yahoo 60m bars into TradingView-aligned 4h bars.

    Session bucket rules:
    - `yahoo_kr`  (KRX 09:00-15:30 KST): Bar 1 = [09:00..13:00 KST), Bar 2 = [13:00..15:30 KST]
    - `yahoo_us`  (US  09:30-16:00 ET):  Bar 1 = [09:30..13:30 ET),  Bar 2 = [13:30..16:00 ET]
    - `yahoo_nse` (NSE 09:15-15:30 IST): Bar 1 = [09:15..13:15 IST), Bar 2 = [13:15..15:30 IST]
    - `yahoo_24h` (FX/DXY 24h):          UTC 4h buckets (00, 04, 08, 12, 16, 20 UTC)
    """
    if df_60m.empty:
        return pd.DataFrame(columns=["open_time", "open", "high", "low", "close", "volume"])

    ref_now = pd.Timestamp(now_utc or datetime.now(timezone.utc))
    if ref_now.tzinfo is None:
        ref_now = ref_now.tz_localize("UTC")

    df = df_60m.sort_values("open_time").reset_index(drop=True)

    if source == "yahoo_24h":
        bucket_open = df["open_time"].dt.floor("4h")
        bucket_close = bucket_open + pd.Timedelta(hours=4)
    else:
        if source == "yahoo_kr":
            tz = KST
            split_minutes = 13 * 60
            open1_hm = (9, 0)
            close1_hm = (13, 0)
            open2_hm = (13, 0)
            close2_hm = (15, 30)
        elif source == "yahoo_nse":
            tz = IST
            split_minutes = 13 * 60 + 15
            open1_hm = (9, 15)
            close1_hm = (13, 15)
            open2_hm = (13, 15)
            close2_hm = (15, 30)
        else:
            tz = NY_TZ
            split_minutes = 13 * 60 + 30
            open1_hm = (9, 30)
            close1_hm = (13, 30)
            open2_hm = (13, 30)
            close2_hm = (16, 0)

        local_ts = df["open_time"].dt.tz_convert(tz)
        opens_utc: list[pd.Timestamp] = []
        closes_utc: list[pd.Timestamp] = []
        for ts in local_ts:
            mins = ts.hour * 60 + ts.minute
            if mins < split_minutes:
                bo = ts.replace(hour=open1_hm[0], minute=open1_hm[1], second=0, microsecond=0)
                bc = ts.replace(hour=close1_hm[0], minute=close1_hm[1], second=0, microsecond=0)
            else:
                bo = ts.replace(hour=open2_hm[0], minute=open2_hm[1], second=0, microsecond=0)
                bc = ts.replace(hour=close2_hm[0], minute=close2_hm[1], second=0, microsecond=0)
            opens_utc.append(bo.tz_convert("UTC"))
            closes_utc.append(bc.tz_convert("UTC"))
        bucket_open = pd.Series(opens_utc, index=df.index)
        bucket_close = pd.Series(closes_utc, index=df.index)

    df = df.assign(_bucket_open=bucket_open, _bucket_close=bucket_close)
    agg = (
        df.groupby("_bucket_open", sort=True)
        .agg(
            open=("open", "first"),
            high=("high", "max"),
            low=("low", "min"),
            close=("close", "last"),
            volume=("volume", "sum"),
            close_time=("_bucket_close", "max"),
        )
        .reset_index()
        .rename(columns={"_bucket_open": "open_time"})
    )

    if drop_unclosed:
        agg = agg[agg["close_time"] <= ref_now].reset_index(drop=True)

    return agg[["open_time", "open", "high", "low", "close", "volume"]]


class Upbit4hFetcher:
    """Rate-limited Keep-Alive Upbit 240m candle fetcher with Korean name map."""

    HOST = "api.upbit.com"

    def __init__(self, min_interval: float = 0.115) -> None:
        self.min_interval = min_interval
        self._next_time = 0.0
        self._conn: http.client.HTTPSConnection | None = None
        self._markets_info: dict[str, str] | None = None

    def _sleep_slot(self) -> None:
        now = time.monotonic()
        if now < self._next_time:
            time.sleep(self._next_time - now)
        self._next_time = time.monotonic() + self.min_interval

    def _get_json(self, path: str, max_retries: int = 5) -> Any:
        headers = {"Accept": "application/json", "User-Agent": "s2-scanner/1.0", "Connection": "keep-alive"}
        for attempt in range(max_retries):
            self._sleep_slot()
            try:
                if self._conn is None:
                    self._conn = http.client.HTTPSConnection(self.HOST, timeout=15)
                self._conn.request("GET", path, headers=headers)
                resp = self._conn.getresponse()
                body = resp.read()
                if resp.status == 200:
                    return json.loads(body.decode("utf-8"))
                if resp.status == 429:
                    time.sleep(0.8 * (attempt + 1))
                    continue
                if resp.status in (500, 502, 503, 504):
                    self._reset()
                    time.sleep(1.0 * (attempt + 1))
                    continue
                raise RuntimeError(f"Upbit HTTP {resp.status} for {path}: {body[:160]!r}")
            except (http.client.HTTPException, OSError, TimeoutError):
                self._reset()
                if attempt == max_retries - 1:
                    raise
                time.sleep(0.8 * (attempt + 1))
        raise RuntimeError(f"Upbit max retries exceeded: {path}")

    def _reset(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
            except Exception:
                pass
            self._conn = None

    def get_active_markets(self) -> dict[str, str]:
        """Return `{market_code: korean_name}` for all currently listed Upbit markets."""
        if self._markets_info is None:
            payload = self._get_json("/v1/market/all?isDetails=false")
            self._markets_info = {
                str(m["market"]).upper(): str(m.get("korean_name", ""))
                for m in payload
                if isinstance(m, dict) and "market" in m
            }
        return self._markets_info

    def get_4h_candles(
        self,
        market: str,
        count: int = 600,
        *,
        now_utc: datetime | None = None,
    ) -> pd.DataFrame:
        target = count + 2
        rows: list[dict[str, Any]] = []
        to_param: str | None = None

        while len(rows) < target:
            batch = min(200, target - len(rows))
            params: dict[str, Any] = {"market": market, "count": batch}
            if to_param:
                params["to"] = to_param
            qs = urllib.parse.urlencode(params)
            chunk = self._get_json(f"/v1/candles/minutes/240?{qs}")
            if not isinstance(chunk, list) or not chunk:
                break
            rows.extend(chunk)
            if len(chunk) < batch:
                break
            oldest_utc = str(chunk[-1]["candle_date_time_utc"])
            next_cursor = oldest_utc + "Z"
            if next_cursor == to_param:
                break
            to_param = next_cursor

        if not rows:
            return pd.DataFrame(columns=["open_time", "open", "high", "low", "close", "volume"])

        df = pd.DataFrame(
            [
                {
                    "open_time": pd.Timestamp(r["candle_date_time_utc"], tz="UTC"),
                    "open": float(r["opening_price"]),
                    "high": float(r["high_price"]),
                    "low": float(r["low_price"]),
                    "close": float(r["trade_price"]),
                    "volume": float(r["candle_acc_trade_volume"]),
                }
                for r in rows
            ]
        )
        df = df.drop_duplicates(subset=["open_time"]).sort_values("open_time").reset_index(drop=True)
        ref_now = pd.Timestamp(now_utc or datetime.now(timezone.utc))
        if ref_now.tzinfo is None:
            ref_now = ref_now.tz_localize("UTC")
        df = df[df["open_time"] + pd.Timedelta(hours=4) <= ref_now].reset_index(drop=True)
        if len(df) > count:
            df = df.iloc[-count:].reset_index(drop=True)
        return df


class Bithumb4hFetcher:
    """Bithumb 240m closed-candle fetcher (reuses KST pagination)."""

    def __init__(self, min_interval: float = 0.10) -> None:
        self.min_interval = min_interval

    def get_4h_candles(self, market: str, count: int = 600, *, now_utc: datetime | None = None) -> pd.DataFrame:
        from bots.bithumb_s2.bithumb_api import BithumbClient

        client = BithumbClient()
        return client.get_candles(market, unit_minutes=240, count=count, drop_unclosed=True, now_utc=now_utc)


class Binance4hFetcher:
    """Binance Spot 4h fetcher using geo-unrestricted data-api.binance.vision."""

    BASE_URL = "https://data-api.binance.vision"

    def get_4h_candles(self, symbol: str, count: int = 600, *, now_utc: datetime | None = None) -> pd.DataFrame:
        limit = min(1000, count + 2)
        qs = urllib.parse.urlencode({"symbol": symbol, "interval": "4h", "limit": limit})
        req = urllib.request.Request(
            f"{self.BASE_URL}/api/v3/klines?{qs}",
            headers={"User-Agent": "s2-scanner/1.0", "Accept": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = json.loads(resp.read().decode("utf-8"))
        if not isinstance(raw, list) or not raw:
            return pd.DataFrame(columns=["open_time", "open", "high", "low", "close", "volume"])
        df = pd.DataFrame(
            [
                {
                    "open_time": pd.Timestamp(int(k[0]), unit="ms", tz="UTC"),
                    "open": float(k[1]),
                    "high": float(k[2]),
                    "low": float(k[3]),
                    "close": float(k[4]),
                    "volume": float(k[5]),
                }
                for k in raw
            ]
        )
        ref_now = pd.Timestamp(now_utc or datetime.now(timezone.utc))
        if ref_now.tzinfo is None:
            ref_now = ref_now.tz_localize("UTC")
        df = df[df["open_time"] + pd.Timedelta(hours=4) <= ref_now].reset_index(drop=True)
        if len(df) > count:
            df = df.iloc[-count:].reset_index(drop=True)
        return df


class Yahoo4hFetcher:
    """Fetches 730-day 60m bars from Yahoo Finance v8 and resamples to 4h session bars."""

    def __init__(self, krx_cache_path: str | Path = "watchlists/krx_symbol_map.json", delay: float = 0.22) -> None:
        self.delay = delay
        self.krx_cache_path = Path(krx_cache_path)
        self.krx_cache: dict[str, dict[str, str]] = {}
        if self.krx_cache_path.exists():
            try:
                self.krx_cache = json.loads(self.krx_cache_path.read_text(encoding="utf-8"))
            except Exception:
                self.krx_cache = {}
        self._cache_dirty = False

    def save_krx_cache(self) -> None:
        if not self._cache_dirty:
            return
        self.krx_cache_path.parent.mkdir(parents=True, exist_ok=True)
        self.krx_cache_path.write_text(
            json.dumps(self.krx_cache, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        self._cache_dirty = False

    def _lookup_naver_krx_info(self, code: str) -> tuple[str, str]:
        """Resolve Korean stock name and Yahoo suffix (.KS/.KQ) via Naver Finance public API."""
        url = f"https://m.stock.naver.com/api/stock/{urllib.parse.quote(code)}/basic"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        try:
            with urllib.request.urlopen(req, timeout=8) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            name = str(data.get("stockName") or "").strip()
            ex_name = str((data.get("stockExchangeType") or {}).get("name") or "").upper()
            suffix = ".KQ" if "KOSDAQ" in ex_name else (".KS" if "KOSPI" in ex_name else "")
            return name, suffix
        except Exception:
            return "", ""

    def _fetch_chart_60m(self, yahoo_symbol: str, max_retries: int = 3) -> tuple[pd.DataFrame, str]:
        encoded = urllib.parse.quote(yahoo_symbol, safe="")
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{encoded}?interval=60m&range=2y"
        headers = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36"}

        for attempt in range(max_retries):
            time.sleep(self.delay)
            req = urllib.request.Request(url, headers=headers)
            try:
                with urllib.request.urlopen(req, timeout=18) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                if exc.code in (400, 404, 422):
                    return pd.DataFrame(), ""
                if exc.code in (429, 500, 502, 503, 504) and attempt < max_retries - 1:
                    time.sleep(1.2 * (attempt + 1))
                    continue
                raise RuntimeError(f"Yahoo HTTP {exc.code} for {yahoo_symbol}") from exc
            except (urllib.error.URLError, TimeoutError, OSError):
                if attempt < max_retries - 1:
                    time.sleep(1.0 * (attempt + 1))
                    continue
                raise

            chart = payload.get("chart") or {}
            results = chart.get("result") or []
            if not results:
                return pd.DataFrame(), ""
            res = results[0]
            meta = res.get("meta") or {}
            raw_name = str(meta.get("shortName") or meta.get("longName") or "").strip()
            name = "" if (",0P" in raw_name or raw_name.startswith(yahoo_symbol + ",")) else raw_name
            timestamps = res.get("timestamp") or []
            quote_list = ((res.get("indicators") or {}).get("quote") or [{}])
            quote = quote_list[0] if quote_list else {}
            opens = quote.get("open") or []
            highs = quote.get("high") or []
            lows = quote.get("low") or []
            closes = quote.get("close") or []
            volumes = quote.get("volume") or []

            rows = []
            for ts, o, h, l, c, v in zip(timestamps, opens, highs, lows, closes, volumes):
                if o is None or h is None or l is None or c is None:
                    continue
                rows.append(
                    {
                        "open_time": pd.Timestamp(int(ts), unit="s", tz="UTC"),
                        "open": float(o),
                        "high": float(h),
                        "low": float(l),
                        "close": float(c),
                        "volume": float(v or 0.0),
                    }
                )
            if not rows:
                return pd.DataFrame(), name
            return pd.DataFrame(rows), name
        return pd.DataFrame(), ""

    def get_4h_candles(
        self,
        api_symbol: str,
        source: str,
        *,
        now_utc: datetime | None = None,
    ) -> tuple[pd.DataFrame, str]:
        """Fetch 60m candles and resample into 4h session bars; returns `(df_4h, display_name)`."""
        if source == "yahoo_kr" and not api_symbol.startswith("^"):
            cached = self.krx_cache.get(api_symbol)
            kr_name = cached.get("name", "") if cached else ""
            candidates: list[str] = []
            if cached and cached.get("yahoo_symbol"):
                candidates.append(cached["yahoo_symbol"])
            if not cached or not kr_name or ",0P" in kr_name:
                naver_name, naver_suffix = self._lookup_naver_krx_info(api_symbol)
                if naver_name:
                    kr_name = naver_name
                if naver_suffix:
                    preferred = f"{api_symbol}{naver_suffix}"
                    if preferred not in candidates:
                        candidates.insert(0, preferred)
            for suffix in (f"{api_symbol}.KS", f"{api_symbol}.KQ"):
                if suffix not in candidates:
                    candidates.append(suffix)

            for ysym in candidates:
                df_60m, yname = self._fetch_chart_60m(ysym)
                if not df_60m.empty:
                    final_name = kr_name or yname
                    if not cached or cached.get("yahoo_symbol") != ysym or cached.get("name") != final_name:
                        self.krx_cache[api_symbol] = {"yahoo_symbol": ysym, "name": final_name}
                        self._cache_dirty = True
                    return resample_60m_to_session_4h(df_60m, source, now_utc=now_utc), final_name
            return pd.DataFrame(), kr_name

        df_60m, name = self._fetch_chart_60m(api_symbol)
        if df_60m.empty:
            return pd.DataFrame(), name
        return resample_60m_to_session_4h(df_60m, source, now_utc=now_utc), name
