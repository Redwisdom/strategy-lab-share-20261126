"""Bithumb Open API 2.0 (v1 REST) client — zero external HTTP/JWT dependencies.

Implements:
- Public 4h candle pagination (with strict closed-candle filtering)
- Public live ticker
- Private JWT HS256 authentication (RFC 7519 + Bithumb SHA512 query_hash)
- Private account balances, market buy (`ord_type=price`), market sell (`ord_type=market`), order lookup
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import pandas as pd

BITHUMB_BASE_URL = "https://api.bithumb.com"


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def build_bithumb_jwt(
    access_key: str,
    secret_key: str,
    params: dict[str, Any] | None = None,
    *,
    nonce: str | None = None,
    timestamp_ms: int | None = None,
) -> str:
    """Create a Bithumb API 2.0 HS256 JWT Bearer token using Python stdlib only."""
    header = {"alg": "HS256", "typ": "JWT"}
    payload: dict[str, Any] = {
        "access_key": access_key,
        "nonce": nonce or str(uuid.uuid4()),
        "timestamp": timestamp_ms if timestamp_ms is not None else int(time.time() * 1000),
    }
    if params:
        query_string = urllib.parse.urlencode(params, doseq=True)
        query_hash = hashlib.sha512(query_string.encode("utf-8")).hexdigest()
        payload["query_hash"] = query_hash
        payload["query_hash_alg"] = "SHA512"

    header_b64 = _b64url(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    payload_b64 = _b64url(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    sig = hmac.new(secret_key.encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{header_b64}.{payload_b64}.{_b64url(sig)}"


@dataclass
class OrderResult:
    uuid: str
    market: str
    side: str  # "bid" | "ask"
    price: float  # average filled price in KRW
    volume: float  # filled coin quantity
    krw_amount: float  # total KRW value (pre-fee)
    fee_krw: float
    raw: dict[str, Any]


class BithumbAPIError(RuntimeError):
    """Raised when Bithumb REST API returns an error status or payload."""


class BithumbClient:
    """Lightweight Bithumb v1 REST client for 4h spot trend trading."""

    def __init__(
        self,
        access_key: str = "",
        secret_key: str = "",
        base_url: str = BITHUMB_BASE_URL,
        timeout: float = 15.0,
    ) -> None:
        self.access_key = access_key
        self.secret_key = secret_key
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        body: dict[str, Any] | None = None,
        auth: bool = False,
        max_retries: int = 4,
    ) -> Any:
        url = f"{self.base_url}{path}"
        if params:
            url = f"{url}?{urllib.parse.urlencode(params, doseq=True)}"

        data_bytes: bytes | None = None
        if body is not None:
            data_bytes = json.dumps(body, separators=(",", ":")).encode("utf-8")

        for attempt in range(max_retries):
            headers = {
                "Accept": "application/json",
                "User-Agent": "bithumb-s2-bot/1.0",
            }
            if body is not None:
                headers["Content-Type"] = "application/json; charset=utf-8"
            if auth:
                if not self.access_key or not self.secret_key:
                    raise BithumbAPIError("Bithumb API keys are missing for authenticated call")
                sign_params = body if body is not None else params
                token = build_bithumb_jwt(self.access_key, self.secret_key, sign_params)
                headers["Authorization"] = f"Bearer {token}"

            req = urllib.request.Request(url, data=data_bytes, headers=headers, method=method)
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    raw = resp.read().decode("utf-8")
                    return json.loads(raw) if raw else {}
            except urllib.error.HTTPError as exc:
                err_body = exc.read().decode("utf-8", errors="replace")
                if exc.code in (429, 500, 502, 503, 504) and attempt < max_retries - 1:
                    time.sleep(0.8 * (attempt + 1))
                    continue
                raise BithumbAPIError(f"Bithumb HTTP {exc.code} on {method} {path}: {err_body}") from exc
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                if attempt < max_retries - 1:
                    time.sleep(0.8 * (attempt + 1))
                    continue
                raise BithumbAPIError(f"Bithumb network error on {method} {path}: {exc}") from exc
        raise BithumbAPIError(f"Exceeded max retries on {method} {path}")

    # ------------------------------------------------------------------
    # Public Market Data
    # ------------------------------------------------------------------
    def get_candles(
        self,
        market: str,
        unit_minutes: int = 240,
        count: int = 700,
        *,
        drop_unclosed: bool = True,
        now_utc: datetime | None = None,
    ) -> pd.DataFrame:
        """Fetch recent minute candles (newest excluded if still forming) sorted ascending."""
        market = market.upper()
        target = count + (2 if drop_unclosed else 0)
        rows: list[dict[str, Any]] = []
        to_param: str | None = None

        while len(rows) < target:
            batch_size = min(200, target - len(rows))
            params: dict[str, Any] = {"market": market, "count": batch_size}
            if to_param:
                params["to"] = to_param
            payload = self._request("GET", f"/v1/candles/minutes/{unit_minutes}", params=params)
            if not isinstance(payload, list) or not payload:
                break
            rows.extend(payload)
            oldest_kst_raw = payload[-1].get("candle_date_time_kst")
            if not oldest_kst_raw or len(payload) < batch_size:
                break
            next_cursor = str(oldest_kst_raw).replace("T", " ")
            if next_cursor == to_param:
                break
            to_param = next_cursor
            time.sleep(0.12)

        if not rows:
            raise BithumbAPIError(f"No candle data returned for {market}")

        parsed: list[dict[str, Any]] = []
        for item in rows:
            parsed.append(
                {
                    "open_time": pd.Timestamp(item["candle_date_time_utc"], tz="UTC"),
                    "open": float(item["opening_price"]),
                    "high": float(item["high_price"]),
                    "low": float(item["low_price"]),
                    "close": float(item["trade_price"]),
                    "volume": float(item["candle_acc_trade_volume"]),
                }
            )
        df = (
            pd.DataFrame(parsed)
            .drop_duplicates(subset=["open_time"])
            .sort_values("open_time")
            .reset_index(drop=True)
        )

        if drop_unclosed:
            ref_now = pd.Timestamp(now_utc or datetime.now(timezone.utc))
            if ref_now.tzinfo is None:
                ref_now = ref_now.tz_localize("UTC")
            bar_delta = pd.Timedelta(minutes=unit_minutes)
            # Keep only bars whose close_time (= open_time + bar_delta) <= ref_now
            df = df[df["open_time"] + bar_delta <= ref_now].reset_index(drop=True)

        if len(df) > count:
            df = df.iloc[-count:].reset_index(drop=True)
        return df

    def get_tickers(self, markets: tuple[str, ...] | list[str]) -> dict[str, float]:
        """Fetch latest trade prices in KRW for the requested markets."""
        query = ",".join(m.upper() for m in markets)
        payload = self._request("GET", "/v1/ticker", params={"markets": query})
        if not isinstance(payload, list):
            raise BithumbAPIError(f"Unexpected ticker payload: {payload!r}")
        return {str(item["market"]).upper(): float(item["trade_price"]) for item in payload}

    # ------------------------------------------------------------------
    # Private Account & Orders
    # ------------------------------------------------------------------
    def get_accounts(self) -> dict[str, dict[str, float]]:
        """Return balances keyed by currency symbol (e.g., 'KRW', 'BTC', 'ETH')."""
        payload = self._request("GET", "/v1/accounts", auth=True)
        if not isinstance(payload, list):
            raise BithumbAPIError(f"Unexpected accounts payload: {payload!r}")
        out: dict[str, dict[str, float]] = {}
        for item in payload:
            cur = str(item.get("currency", "")).upper()
            out[cur] = {
                "balance": float(item.get("balance", 0.0)),
                "locked": float(item.get("locked", 0.0)),
                "avg_buy_price": float(item.get("avg_buy_price", 0.0)),
            }
        return out

    def get_order(self, order_uuid: str) -> dict[str, Any]:
        return self._request("GET", "/v1/order", params={"uuid": order_uuid}, auth=True)

    def place_market_buy(self, market: str, krw_amount: float, fallback_price: float) -> OrderResult:
        """Place a market buy order (`ord_type=price`) spending `krw_amount` KRW."""
        spend_krw = int(krw_amount)
        if spend_krw < 5000:
            raise BithumbAPIError(f"Market buy amount {spend_krw} KRW is below 5,000 KRW minimum")
        body = {
            "market": market.upper(),
            "side": "bid",
            "price": str(spend_krw),
            "ord_type": "price",
        }
        resp = self._request("POST", "/v1/orders", body=body, auth=True)
        order_uuid = str(resp.get("uuid") or resp.get("order_id") or "")
        return self._resolve_fill(
            order_uuid=order_uuid,
            market=market.upper(),
            side="bid",
            fallback_price=fallback_price,
            fallback_krw=float(spend_krw),
            fallback_vol=float(spend_krw) / fallback_price if fallback_price > 0 else 0.0,
            initial_resp=resp,
        )

    def place_market_sell(self, market: str, volume: float, fallback_price: float) -> OrderResult:
        """Place a market sell order (`ord_type=market`) selling `volume` coin units."""
        vol_str = f"{volume:.8f}".rstrip("0").rstrip(".")
        if volume <= 0:
            raise BithumbAPIError(f"Market sell volume must be positive: {volume}")
        body = {
            "market": market.upper(),
            "side": "ask",
            "volume": vol_str,
            "ord_type": "market",
        }
        resp = self._request("POST", "/v1/orders", body=body, auth=True)
        order_uuid = str(resp.get("uuid") or resp.get("order_id") or "")
        return self._resolve_fill(
            order_uuid=order_uuid,
            market=market.upper(),
            side="ask",
            fallback_price=fallback_price,
            fallback_krw=volume * fallback_price,
            fallback_vol=volume,
            initial_resp=resp,
        )

    def _resolve_fill(
        self,
        *,
        order_uuid: str,
        market: str,
        side: str,
        fallback_price: float,
        fallback_krw: float,
        fallback_vol: float,
        initial_resp: dict[str, Any],
    ) -> OrderResult:
        detail = initial_resp
        if order_uuid:
            for _ in range(5):
                time.sleep(0.5)
                try:
                    detail = self.get_order(order_uuid)
                    if detail.get("state") in ("done", "cancel"):
                        break
                except BithumbAPIError:
                    break

        trades = detail.get("trades") or []
        if trades:
            total_vol = sum(float(t.get("volume", 0.0)) for t in trades)
            total_funds = sum(
                float(t.get("funds", float(t.get("price", 0.0)) * float(t.get("volume", 0.0))))
                for t in trades
            )
            avg_price = total_funds / total_vol if total_vol > 0 else fallback_price
            fee_krw = float(detail.get("paid_fee", 0.0))
            return OrderResult(
                uuid=order_uuid,
                market=market,
                side=side,
                price=avg_price,
                volume=total_vol,
                krw_amount=total_funds,
                fee_krw=fee_krw,
                raw=detail,
            )

        executed_vol = float(detail.get("executed_volume", 0.0)) or fallback_vol
        fee_krw = float(detail.get("paid_fee", 0.0))
        return OrderResult(
            uuid=order_uuid,
            market=market,
            side=side,
            price=fallback_price,
            volume=executed_vol,
            krw_amount=fallback_krw,
            fee_krw=fee_krw,
            raw=detail,
        )
