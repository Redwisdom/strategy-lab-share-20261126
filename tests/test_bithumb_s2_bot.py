"""Unit tests for the Bithumb S2 automated trading bot."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import urllib.parse
from datetime import date, datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from binance_lab.strategies.crs_trend import CrsTrendStrategy
from bots.bithumb_s2.bithumb_api import build_bithumb_jwt
from bots.bithumb_s2.config import BotConfig
from bots.bithumb_s2.reports import build_performance_report
from bots.bithumb_s2.runner import BithumbS2Runner
from bots.bithumb_s2.storage import BotStorage
from bots.bithumb_s2.strategy import evaluate_s2_long_only


def _make_trend_df(n: int = 650, tail_mode: str = "uptrend") -> pd.DataFrame:
    """Create a synthetic 4h OHLCV DataFrame with a clear regime for CRS(365,90)."""
    times = pd.date_range("2025-01-01", periods=n, freq="4h", tz="UTC")
    prices = np.linspace(100_000_000.0, 120_000_000.0, n)
    if tail_mode == "uptrend":
        # Strong rally in last 200 bars -> CRS >> +50 and > EMA
        prices[-200:] = np.linspace(100_000_000.0, 160_000_000.0, 200)
    elif tail_mode == "downtrend":
        # Rally then sharp drop -> CRS <= 0
        prices[-300:-120] = np.linspace(100_000_000.0, 160_000_000.0, 180)
        prices[-120:] = np.linspace(160_000_000.0, 95_000_000.0, 120)
    return pd.DataFrame(
        {
            "open_time": times,
            "open": prices,
            "high": prices * 1.01,
            "low": prices * 0.99,
            "close": prices,
            "volume": np.full(n, 10.0),
        }
    )


class _StubClient:
    def __init__(self, candles_by_market: dict[str, pd.DataFrame], tickers: dict[str, float]) -> None:
        self.candles_by_market = candles_by_market
        self.tickers = tickers

    def get_candles(self, market: str, unit_minutes: int = 240, count: int = 700, drop_unclosed: bool = True) -> pd.DataFrame:
        return self.candles_by_market[market]

    def get_tickers(self, markets: tuple[str, ...] | list[str]) -> dict[str, float]:
        return {m: self.tickers[m] for m in markets}


class _StubNotifier:
    def __init__(self) -> None:
        self.messages: list[str] = []

    def send(self, text: str) -> bool:
        self.messages.append(text)
        return True

    def poll_commands(self, handler) -> None:
        return None


def test_bithumb_jwt_signature_and_query_hash() -> None:
    params = {"market": "KRW-BTC", "side": "bid", "price": "1500000", "ord_type": "price"}
    token = build_bithumb_jwt("my-access", "my-secret", params, nonce="fixed-nonce", timestamp_ms=1700000000000)
    parts = token.split(".")
    assert len(parts) == 3

    def _b64dec(s: str) -> bytes:
        pad = "=" * (-len(s) % 4)
        return base64.urlsafe_b64decode(s + pad)

    header = json.loads(_b64dec(parts[0]))
    payload = json.loads(_b64dec(parts[1]))
    assert header == {"alg": "HS256", "typ": "JWT"}
    assert payload["access_key"] == "my-access"
    assert payload["nonce"] == "fixed-nonce"
    assert payload["timestamp"] == 1700000000000
    expected_qhash = hashlib.sha512(urllib.parse.urlencode(params).encode("utf-8")).hexdigest()
    assert payload["query_hash"] == expected_qhash
    assert payload["query_hash_alg"] == "SHA512"

    expected_sig = hmac.new(b"my-secret", f"{parts[0]}.{parts[1]}".encode("ascii"), hashlib.sha256).digest()
    assert _b64dec(parts[2]) == expected_sig


def test_s2_signal_matches_backtest_strategy_1_to_1() -> None:
    df_up = _make_trend_df(650, tail_mode="uptrend")
    snap_up = evaluate_s2_long_only("KRW-BTC", df_up)
    strat = CrsTrendStrategy(length=365, avg_length=90, neutral_zone=50.0, mode="band_breakout", exit_level=0.0, require_ma_align=True)
    bt_sig_up = int(strat.generate_signals(df_up).iloc[-1])
    assert snap_up.state == (1 if bt_sig_up == 1 else 0)
    assert snap_up.state == 1

    df_dn = _make_trend_df(650, tail_mode="downtrend")
    snap_dn = evaluate_s2_long_only("KRW-BTC", df_dn)
    bt_sig_dn = int(strat.generate_signals(df_dn).iloc[-1])
    assert snap_dn.state == (1 if bt_sig_dn == 1 else 0)
    assert snap_dn.state == 0


def test_dry_run_lifecycle_enter_in_cycle_exit_reports_and_commands(tmp_path: Path) -> None:
    cfg = BotConfig(
        dry_run=True,
        enter_if_in_cycle=True,
        initial_capital_krw=3_000_000.0,
        order_alloc_ratio=0.995,
        fee_rate=0.0004,
        db_path=tmp_path / "test.db",
        log_path=tmp_path / "test.log",
    )
    df_btc_up = _make_trend_df(650, tail_mode="uptrend")
    df_eth_dn = _make_trend_df(650, tail_mode="downtrend")
    client = _StubClient(
        candles_by_market={"KRW-BTC": df_btc_up, "KRW-ETH": df_eth_dn},
        tickers={"KRW-BTC": 160_000_000.0, "KRW-ETH": 4_000_000.0},
    )
    notifier = _StubNotifier()
    runner = BithumbS2Runner(cfg, client=client, notifier=notifier)

    # 1. Startup with ENTER_IF_IN_CYCLE=True: BTC enters immediately, ETH stays flat
    runner.evaluate_all_markets(is_startup=True)
    w_btc = runner.storage.get_wallet("KRW-BTC")
    w_eth = runner.storage.get_wallet("KRW-ETH")
    assert w_btc.position == 1
    assert w_btc.coin_qty > 0
    assert w_eth.position == 0
    assert abs(w_eth.cash_krw - 1_500_000.0) < 1e-6

    # 2. Idempotency: re-evaluating same closed bar does NOT double-buy
    prev_trade_count = len(runner.storage.get_trades())
    runner.evaluate_all_markets(is_startup=False)
    assert len(runner.storage.get_trades()) == prev_trade_count

    # 3. Daily snapshot + performance report formatting
    runner.run_daily_snapshot_and_reports(datetime(2026, 12, 14, 9, 5, tzinfo=timezone.utc))
    report = build_performance_report(
        runner.storage,
        current_equity_krw=3_150_000.0,
        initial_capital_krw=3_000_000.0,
        today_kst=date(2026, 12, 15),
        mode_tag="모의/DRY-RUN",
    )
    assert "일간(1D):" in report
    assert "주간(7D):" in report
    assert "월간(MTD):" in report
    assert "연간(YTD):" in report
    assert "누적(Total): +5.00%" in report

    # 4. Telegram remote commands: /status, /pause, /resume, /panic_sell 2-step confirmation
    assert "KRW-BTC: 보유(LONG)" in runner.handle_command("/status")
    assert "일시정지" in runner.handle_command("/pause")
    assert runner.storage.is_paused() is True
    assert "재개" in runner.handle_command("/resume")
    assert runner.storage.is_paused() is False

    warn = runner.handle_command("/panic_sell")
    assert "/panic_sell CONFIRM" in warn
    assert runner.storage.get_wallet("KRW-BTC").position == 1

    done = runner.handle_command("/panic_sell CONFIRM")
    assert "KRW-BTC" in done
    assert runner.storage.get_wallet("KRW-BTC").position == 0
    assert runner.storage.is_paused() is True

    runner.storage.close()
