"""Unit tests for the multi-market 4h S2 + Hybrid C Watchlist Scanner."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from binance_lab.strategies.hybrid_crs_smma import HybridCrsSmmaStrategy
from bots.bithumb_s2.strategy import S2SignalSnapshot, evaluate_hybrid_c_long_only
from bots.s2_scanner.fetchers import resample_60m_to_session_4h
from bots.s2_scanner.scanner import ScanHit, chunk_telegram_message, format_scan_messages
from bots.s2_scanner.watchlist import WatchItem, load_watchlists


def test_real_watchlists_parse_cleanly() -> None:
    repo_root = Path(__file__).resolve().parents[1]
    wl_dir = repo_root / "watchlists"

    crypto = load_watchlists(wl_dir, group="crypto")
    kr = load_watchlists(wl_dir, group="kr")
    us = load_watchlists(wl_dir, group="us")

    assert len(crypto) >= 250
    assert len(kr) >= 100
    assert len(us) >= 70

    kr_map = {it.raw: it for it in kr}
    assert kr_map["KRX:KOSPI"].api_symbol == "^KS11"
    assert kr_map["KRX:KOSDAQ"].api_symbol == "^KQ11"
    assert kr_map["TVC:DXY"].api_symbol == "DX-Y.NYB"
    assert kr_map["PEPPERSTONE:USDKRW"].api_symbol == "KRW=X"
    assert kr_map["KRX:005930"].section == "대형우량주"

    us_map = {it.raw: it for it in us}
    assert us_map["CAPITALCOM:SOXL"].api_symbol == "SOXL"
    assert us_map["NSE:CEREBRAINT"].api_symbol == "CEREBRAINT.NS"
    assert us_map["NASDAQ:NVDA"].section == "주식"
    assert us_map["NYSE:IONQ"].section == "양자테마"

    upbit_syms = {it.api_symbol for it in crypto}
    assert "KRW-BTC" in upbit_syms
    assert "KRW-ETH" in upbit_syms
    assert "KRW-SOL" in upbit_syms


def test_hybrid_c_evaluator_matches_backtest_strategy_1_to_1() -> None:
    n = 650
    times = pd.date_range("2025-01-01", periods=n, freq="4h", tz="UTC")
    prices = np.linspace(100.0, 110.0, n)
    prices[-200:] = np.linspace(100.0, 160.0, 200)
    df = pd.DataFrame(
        {
            "open_time": times,
            "open": prices,
            "high": prices * 1.01,
            "low": prices * 0.99,
            "close": prices,
            "volume": np.full(n, 100.0),
        }
    )
    snap = evaluate_hybrid_c_long_only("NVDA", df)
    strat = HybridCrsSmmaStrategy(
        crs_length=365,
        crs_avg_length=90,
        smma_period=7,
        ma_period=50,
        crs_entry_threshold=25.0,
        require_crs_ema_align=True,
        ma_slope_bars=None,
        exit_mode="confirm_rollover",
    )
    bt_sig = int(strat.generate_signals(df).iloc[-1])
    assert snap.state == (1 if bt_sig == 1 else 0)
    assert snap.state == 1
    assert snap.smma is not None and snap.ma is not None and snap.smma > snap.ma


def test_resample_60m_to_krx_and_us_4h_sessions() -> None:
    kr_times = pd.to_datetime(
        [
            "2026-12-11T00:00:00Z",
            "2026-12-11T01:00:00Z",
            "2026-12-11T02:00:00Z",
            "2026-12-11T03:00:00Z",
            "2026-12-11T04:00:00Z",
            "2026-12-11T05:00:00Z",
            "2026-12-11T06:00:00Z",
        ],
        utc=True,
    )
    df_kr = pd.DataFrame(
        {
            "open_time": kr_times,
            "open": [100, 101, 102, 103, 104, 105, 106],
            "high": [105, 106, 107, 108, 109, 110, 111],
            "low": [99, 100, 101, 102, 103, 104, 105],
            "close": [101, 102, 103, 104, 105, 106, 107],
            "volume": [10, 10, 10, 10, 20, 20, 20],
        }
    )
    res_mid = resample_60m_to_session_4h(df_kr, "yahoo_kr", now_utc=datetime(2026, 12, 11, 5, 0, tzinfo=timezone.utc))
    assert len(res_mid) == 1
    assert float(res_mid["open"].iloc[0]) == 100.0
    assert float(res_mid["close"].iloc[0]) == 104.0
    assert float(res_mid["volume"].iloc[0]) == 40.0

    res_end = resample_60m_to_session_4h(df_kr, "yahoo_kr", now_utc=datetime(2026, 12, 11, 7, 0, tzinfo=timezone.utc))
    assert len(res_end) == 2
    assert float(res_end["open"].iloc[1]) == 104.0
    assert float(res_end["close"].iloc[1]) == 107.0


def test_format_unified_s2_and_hybrid_c_messages_and_chunking() -> None:
    item1 = WatchItem("NASDAQ:NVDA", "NASDAQ", "NVDA", "us", "yahoo_us", "NVDA", "주식", "Stock_USA")
    item2 = WatchItem("KRX:005930", "KRX", "005930", "kr", "yahoo_kr", "005930", "대형우량주", "Stock_KOREA")
    item3 = WatchItem("UPBIT:BTCKRW", "UPBIT", "BTCKRW", "crypto", "upbit", "KRW-BTC", "", "업비트")
    item4 = WatchItem("NASDAQ:MSFT", "NASDAQ", "MSFT", "us", "yahoo_us", "MSFT", "주식", "Stock_USA")
    item5 = WatchItem("NASDAQ:AAPL", "NASDAQ", "AAPL", "us", "yahoo_us", "AAPL", "주식", "Stock_USA")
    hits = [
        ScanHit(
            item=item1,
            display_name="NVIDIA Corporation",
            status="OK",
            s2_snap=S2SignalSnapshot("NVDA", "2026-12-11T18:30:00Z", 145.5, 52.3, 30.1, 0, 1),
            hybc_snap=S2SignalSnapshot("NVDA", "2026-12-11T18:30:00Z", 145.5, 52.3, 30.1, 0, 1, smma=144.0, ma=135.0),
            bar_count=950,
        ),
        ScanHit(
            item=item2,
            display_name="삼성전자",
            status="OK",
            s2_snap=S2SignalSnapshot("005930", "2026-12-11T06:30:00Z", 58200.0, -1.5, 12.0, 1, 0),
            hybc_snap=S2SignalSnapshot("005930", "2026-12-11T06:30:00Z", 58200.0, -1.5, 12.0, 0, 0, smma=57000.0, ma=59000.0),
            bar_count=950,
        ),
        ScanHit(
            item=item3,
            display_name="비트코인",
            status="OK",
            s2_snap=S2SignalSnapshot("KRW-BTC", "2026-12-11T20:00:00Z", 63833000.0, 28.5, 20.1, 0, 0),
            hybc_snap=S2SignalSnapshot("KRW-BTC", "2026-12-11T20:00:00Z", 63833000.0, 28.5, 20.1, 0, 1, smma=63500000.0, ma=62000000.0),
            bar_count=600,
        ),
        ScanHit(
            item=item4,
            display_name="Microsoft Corporation",
            status="OK",
            s2_snap=S2SignalSnapshot("MSFT", "2026-12-11T18:30:00Z", 440.0, 47.0, 35.0, 0, 0),
            hybc_snap=S2SignalSnapshot("MSFT", "2026-12-11T18:30:00Z", 440.0, 22.0, 18.0, 0, 0, smma=438.0, ma=430.0),
            bar_count=950,
        ),
        ScanHit(
            item=item5,
            display_name="Apple Inc.",
            status="OK",
            s2_snap=S2SignalSnapshot("AAPL", "2026-12-11T18:30:00Z", 230.0, 6.5, 15.0, 1, 1),
            hybc_snap=S2SignalSnapshot("AAPL", "2026-12-11T18:30:00Z", 230.0, 6.5, 15.0, 1, 1, smma=229.0, ma=225.0),
            bar_count=950,
        ),
    ]
    msgs = format_scan_messages(hits, group="all", strategy_mode="both", include_long_summary=True)
    assert len(msgs) == 1
    body = msgs[0]
    assert "<b>🔴 매도 추천 (1)</b>" in body
    assert "<b>🟡 매수 준비 (1)</b>" in body
    assert "<b>🟠 매도 임박 (1)</b>" in body
    assert "청산 이탈" not in body
    assert "진입 임박" not in body
    assert "청산 주의" not in body
    assert "<b>[S2+C]</b> 미주 | NVIDIA <b><code>NVDA</code></b> | $145.50" in body
    assert "<b>[S2]</b> 국주 | 삼성전자 <b><code>005930</code></b> | 58,200원" in body
    assert "<b>[HybC]</b> 업빗 | 비트코인 <b><code>BTC</code></b> | 63,833,000원" in body
    assert "[주식]" not in body
    assert "[대형우량주]" not in body

    # Verify strict market group order inside 보유 사이클 (국주 -> 미주 -> 업빗)
    hits_all_hold = [
        ScanHit(
            item=item3,
            display_name="비트코인",
            status="OK",
            s2_snap=S2SignalSnapshot("KRW-BTC", "2026-12-11T20:00:00Z", 63833000.0, 99.0, 50.0, 1, 1),
            hybc_snap=S2SignalSnapshot("KRW-BTC", "2026-12-11T20:00:00Z", 63833000.0, 99.0, 50.0, 1, 1, smma=63500000.0, ma=62000000.0),
            bar_count=600,
        ),
        ScanHit(
            item=item1,
            display_name="NVIDIA Corporation",
            status="OK",
            s2_snap=S2SignalSnapshot("NVDA", "2026-12-11T18:30:00Z", 145.5, 80.0, 40.0, 1, 1),
            hybc_snap=S2SignalSnapshot("NVDA", "2026-12-11T18:30:00Z", 145.5, 80.0, 40.0, 1, 1, smma=144.0, ma=135.0),
            bar_count=950,
        ),
        ScanHit(
            item=item2,
            display_name="삼성전자",
            status="OK",
            s2_snap=S2SignalSnapshot("005930", "2026-12-11T06:30:00Z", 58200.0, 60.0, 30.0, 1, 1),
            hybc_snap=S2SignalSnapshot("005930", "2026-12-11T06:30:00Z", 58200.0, 60.0, 30.0, 1, 1, smma=58000.0, ma=55000.0),
            bar_count=950,
        ),
    ]
    grouped_msg = format_scan_messages(hits_all_hold, group="all", strategy_mode="both", include_long_summary=True)[0]
    assert grouped_msg.index("🇰🇷 국주 (1)") < grouped_msg.index("🇺🇸 미주 (1)") < grouped_msg.index("🪙 업빗 (1)")

    big = "\n".join(f"line-{i}-" + ("x" * 60) for i in range(100))
    chunks = chunk_telegram_message(big, max_len=1000)
    assert len(chunks) > 1
    assert all(len(c) <= 1000 for c in chunks)
