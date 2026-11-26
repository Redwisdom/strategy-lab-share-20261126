"""Compute complete 50% vs 100% seed allocation matrix across Binance Futures & Upbit Spot
for both Strategy 01 (SMMA7/MA50 + sideways filter) and Strategy 02 (CRS 365/90 Band ±50)
from locally cached datasets, outputting reports/ppt_summary_matrix.json.
"""

from __future__ import annotations

import json
import math
import time
from pathlib import Path

import numpy as np
import pandas as pd

from binance_lab.data.binance_vision import fetch_futures_dataset
from binance_lab.data.upbit import fetch_upbit_krw_candles
from binance_lab.engine.models import BacktestConfig
from binance_lab.engine.simulator import FuturesBacktester
from binance_lab.strategies.crs_trend import CrsTrendStrategy
from binance_lab.strategies.smma_ma_cross import SmmaMaCrossStrategy

TOP20_SYMBOLS = [
    "BTCUSDT", "ETHUSDT", "BNBUSDT", "XRPUSDT", "SOLUSDT",
    "TRXUSDT", "DOGEUSDT", "ADAUSDT", "BCHUSDT", "LINKUSDT",
    "XLMUSDT", "ZECUSDT", "AVAXUSDT", "LTCUSDT", "NEARUSDT",
    "UNIUSDT", "AAVEUSDT", "DOTUSDT", "ETCUSDT", "ATOMUSDT",
]

UPBIT_17_MARKETS = [
    "KRW-BTC", "KRW-ETH", "KRW-XRP", "KRW-ADA", "KRW-BCH",
    "KRW-XLM", "KRW-ETC", "KRW-NEO", "KRW-QTUM", "KRW-LSK",
    "KRW-WAVES", "KRW-SNT", "KRW-STEEM", "KRW-MTL", "KRW-ARK",
    "KRW-ARDR", "KRW-STRAX",
]


def _m_dict(res) -> dict[str, object]:
    m = res.metrics
    pf = 999.0 if math.isinf(m.profit_factor) else round(float(m.profit_factor), 2)
    return {
        "final_equity": round(m.final_equity, 2),
        "return_pct": round(m.total_return_pct, 2),
        "cagr_pct": round(m.cagr_pct, 2),
        "mdd_pct": -abs(round(m.max_drawdown_pct, 2)),
        "bh_return_pct": round(m.buy_and_hold_return_pct, 2),
        "trades": m.total_trades,
        "win_rate_pct": round(m.win_rate_pct, 1),
        "pf": pf,
        "fees": round(m.total_fees, 2),
        "funding": round(m.total_funding_pnl, 2),
        "liqs": m.liquidation_count,
    }


def _port_stats(times: pd.DatetimeIndex, eq: np.ndarray) -> dict[str, float]:
    init_v = float(eq[0])
    final_v = float(eq[-1])
    ret = ((final_v / init_v) - 1.0) * 100.0
    peaks = np.maximum.accumulate(eq)
    mdd = float(np.where(peaks > 0, (eq - peaks) / peaks * 100.0, 0.0).min())
    days = max(1.0, (times[-1] - times[0]).total_seconds() / 86400.0)
    cagr = (math.exp(max(-50.0, min(15.0, (365.25 / days) * math.log(max(1e-9, final_v / init_v))))) - 1.0) * 100.0
    return {
        "final": round(final_v, 2),
        "return_pct": round(ret, 2),
        "cagr_pct": round(cagr, 2),
        "mdd_pct": round(mdd, 2),
    }


def main() -> None:
    t0 = time.time()
    out: dict[str, object] = {}

    # 1. Load cached BTCUSDT & ETHUSDT (Binance Futures) and KRW-BTC & KRW-ETH (Upbit Spot)
    bf_btc, _ = fetch_futures_dataset("BTCUSDT", "4h", "2020-10-01", "2026-11-25", cache_dir="data_cache")
    bf_eth, _ = fetch_futures_dataset("ETHUSDT", "4h", "2020-10-01", "2026-11-25", cache_dir="data_cache")
    up_btc = fetch_upbit_krw_candles("KRW-BTC", 240, "2017-09-25T00:00:00Z", "2026-11-26T00:00:00Z")
    up_eth = fetch_upbit_krw_candles("KRW-ETH", 240, "2017-09-25T00:00:00Z", "2026-11-26T00:00:00Z")

    s1_raw = SmmaMaCrossStrategy(smma_period=7, ma_period=50)
    s1_atr = SmmaMaCrossStrategy(smma_period=7, ma_period=50, atr_band_mult=1.0)
    s1_slope = SmmaMaCrossStrategy(smma_period=7, ma_period=50, ma_slope_bars=6)
    s1_adx_slope = SmmaMaCrossStrategy(smma_period=7, ma_period=50, adx_min=20.0, ma_slope_bars=6)
    s2_crs = CrsTrendStrategy(length=365, avg_length=90, neutral_zone=50.0, mode="band_breakout", exit_level=0.0, require_ma_align=True)

    # A. Strategy 1 vs Strategy 2 Head-to-Head on Binance Futures (BTC/ETH, 4y: 2023-01-01 ~ 2026-11-24) — 50% vs 100%
    h2h_bf: dict[str, object] = {}
    for sym, df in (("BTCUSDT", bf_btc), ("ETHUSDT", bf_eth)):
        h2h_bf[sym] = {}
        for strat_key, strat in (
            ("s1_raw", s1_raw),
            ("s1_atr1", s1_atr),
            ("s1_slope6", s1_slope),
            ("s1_adx_slope", s1_adx_slope),
            ("s2_crs50", s2_crs),
        ):
            h2h_bf[sym][strat_key] = {}
            for dir_key, allow_short in (("both", True), ("long", False)):
                for sz in (0.50, 1.00):
                    cfg = BacktestConfig(
                        symbol=sym, interval="4h", initial_capital=100.0, leverage=1.0,
                        position_size_pct=sz, taker_fee=0.0005, slippage_bps=2.0,
                        maintenance_margin_rate=0.004, enable_funding=True,
                        allow_long=True, allow_short=allow_short,
                    )
                    res = FuturesBacktester(cfg).run(df, strat, eval_start="2023-01-01")
                    h2h_bf[sym][strat_key][f"{dir_key}_{int(sz*100)}"] = _m_dict(res)
    out["h2h_binance_4y"] = h2h_bf

    # B. Strategy 1 vs Strategy 2 Head-to-Head on Upbit Spot (KRW-BTC/KRW-ETH, 8.9y: 2018-01-01 ~ 2026-11-25) — 50% vs 100%
    h2h_up: dict[str, object] = {}
    for sym, df in (("KRW-BTC", up_btc), ("KRW-ETH", up_eth)):
        h2h_up[sym] = {}
        for strat_key, strat in (
            ("s1_raw", s1_raw),
            ("s1_atr1", s1_atr),
            ("s1_slope6", s1_slope),
            ("s1_adx_slope", s1_adx_slope),
            ("s2_crs50", s2_crs),
        ):
            h2h_up[sym][strat_key] = {}
            for sz in (0.50, 1.00):
                cfg = BacktestConfig(
                    symbol=sym, interval="4h", initial_capital=1_000_000.0, leverage=1.0,
                    position_size_pct=sz, taker_fee=0.0005, maker_fee=0.0005, slippage_bps=2.0,
                    maintenance_margin_rate=0.0, enable_funding=False,
                    allow_long=True, allow_short=False,
                )
                res = FuturesBacktester(cfg).run(df, strat, eval_start="2018-01-01")
                h2h_up[sym][strat_key][f"spot_{int(sz*100)}"] = _m_dict(res)
    out["h2h_upbit_8_9y"] = h2h_up

    # C. Strategy 2 (CRS Band ±50) — Binance Futures Top-20 Portfolio: 50% vs 100% (Both & Long-Only)
    print("Running Binance Top-20 50% vs 100% from cache...", flush=True)
    bf_data = {s: fetch_futures_dataset(s, "4h", "2020-10-01", "2026-11-25", cache_dir="data_cache")[0] for s in TOP20_SYMBOLS}
    bf_idx = pd.DatetimeIndex(bf_data["BTCUSDT"][bf_data["BTCUSDT"]["open_time"] >= pd.Timestamp("2021-01-01", tz="UTC")]["open_time"])

    bf_top20: dict[str, object] = {}
    # B&H
    bh_mat = []
    bh_rets = []
    for s in TOP20_SYMBOLS:
        cl = bf_data[s].set_index("open_time")["close"].reindex(bf_idx).ffill().bfill().to_numpy(dtype=float)
        eq = 100.0 * (cl / cl[0])
        bh_mat.append(eq)
        bh_rets.append((eq[-1] / 100.0 - 1.0) * 100.0)
    bf_top20["bh"] = {
        **_port_stats(bf_idx, np.sum(bh_mat, axis=0)),
        "profitable": sum(1 for r in bh_rets if r > 0),
        "median_ret": round(float(np.median(bh_rets)), 1),
    }

    for dir_key, allow_short in (("both", True), ("long", False)):
        for sz in (0.50, 1.00):
            key = f"{dir_key}_{int(sz*100)}"
            eq_mat = []
            rets = []
            beat_bh = 0
            liqs = 0
            fees = 0.0
            funding = 0.0
            for idx_i, s in enumerate(TOP20_SYMBOLS):
                cfg = BacktestConfig(
                    symbol=s, interval="4h", initial_capital=100.0, leverage=1.0,
                    position_size_pct=sz, taker_fee=0.0005, slippage_bps=2.0,
                    maintenance_margin_rate=0.004, enable_funding=True,
                    allow_long=True, allow_short=allow_short,
                )
                res = FuturesBacktester(cfg).run(bf_data[s], s2_crs, eval_start="2021-01-01")
                eq = res.equity_curve.set_index("open_time")["equity"].reindex(bf_idx).ffill().bfill().to_numpy(dtype=float)
                eq_mat.append(eq)
                r = res.metrics.total_return_pct
                rets.append(r)
                if r > bh_rets[idx_i]:
                    beat_bh += 1
                liqs += res.metrics.liquidation_count
                fees += res.metrics.total_fees
                funding += res.metrics.total_funding_pnl
            bf_top20[key] = {
                **_port_stats(bf_idx, np.sum(eq_mat, axis=0)),
                "profitable": sum(1 for r in rets if r > 0),
                "beat_bh": beat_bh,
                "median_ret": round(float(np.median(rets)), 1),
                "liqs": liqs,
                "fees": round(fees, 2),
                "funding": round(funding, 2),
            }
    out["binance_top20_crs"] = bf_top20

    # D. Also include Strategy 1 (ATR 1.0x & Raw) on Upbit 17-Coin Portfolio (50% vs 100%) for fair multi-coin comparison!
    print("Running Upbit 17-Coin Strategy 1 (ATR 1.0x) vs Strategy 2 (CRS ±50) from cache...", flush=True)
    up_data = {m: fetch_upbit_krw_candles(m, 240, "2017-09-25T00:00:00Z", "2026-11-26T00:00:00Z") for m in UPBIT_17_MARKETS}
    up_idx = pd.DatetimeIndex(up_data["KRW-BTC"][up_data["KRW-BTC"]["open_time"] >= pd.Timestamp("2018-01-01", tz="UTC")]["open_time"])
    up_s1_port: dict[str, object] = {}
    for sk, strat in (("s1_raw", s1_raw), ("s1_atr1", s1_atr), ("s1_slope6", s1_slope)):
        for sz in (0.50, 1.00):
            eq_mat = []
            rets = []
            for m in UPBIT_17_MARKETS:
                cfg = BacktestConfig(
                    symbol=m, interval="4h", initial_capital=1_000_000.0, leverage=1.0,
                    position_size_pct=sz, taker_fee=0.0005, maker_fee=0.0005, slippage_bps=2.0,
                    maintenance_margin_rate=0.0, enable_funding=False,
                    allow_long=True, allow_short=False,
                )
                res = FuturesBacktester(cfg).run(up_data[m], strat, eval_start="2018-01-01")
                eq = res.equity_curve.set_index("open_time")["equity"].reindex(up_idx).ffill().bfill().to_numpy(dtype=float)
                eq_mat.append(eq)
                rets.append(res.metrics.total_return_pct)
            up_s1_port[f"{sk}_{int(sz*100)}"] = {
                **_port_stats(up_idx, np.sum(eq_mat, axis=0)),
                "profitable": sum(1 for r in rets if r > 0),
                "median_ret": round(float(np.median(rets)), 1),
            }
    out["upbit_17_s1_comparison"] = up_s1_port

    Path("reports/ppt_summary_matrix.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Done in {time.time() - t0:.1f}s -> reports/ppt_summary_matrix.json")
    print("\n=== BINANCE TOP-20 CRS (2021~2026, $2,000 start) ===")
    for k, v in bf_top20.items():
        print(f"  {k:10s}: {v}")
    print("\n=== UPBIT 17-COIN S1 COMPARISON (2018~2026, 1,700만원 start) ===")
    for k, v in up_s1_port.items():
        print(f"  {k:14s}: {v}")
    print("\n=== H2H BINANCE 4Y (BTC/ETH, $100 start) ===")
    for sym in ("BTCUSDT", "ETHUSDT"):
        print(f"  [{sym}]")
        for sk, d in h2h_bf[sym].items():
            print(f"    {sk:12s} | both50={d['both_50']['final_equity']:>6.1f}({d['both_50']['mdd_pct']:>5.1f}%) both100={d['both_100']['final_equity']:>6.1f}({d['both_100']['mdd_pct']:>5.1f}%) | long50={d['long_50']['final_equity']:>6.1f}({d['long_50']['mdd_pct']:>5.1f}%) long100={d['long_100']['final_equity']:>6.1f}({d['long_100']['mdd_pct']:>5.1f}%)")
    print("\n=== H2H UPBIT 8.9Y (KRW-BTC/ETH, 100만원 start) ===")
    for sym in ("KRW-BTC", "KRW-ETH"):
        print(f"  [{sym}]")
        for sk, d in h2h_up[sym].items():
            print(f"    {sk:12s} | spot50={d['spot_50']['final_equity']/10000:>7.1f}만({d['spot_50']['mdd_pct']:>5.1f}%) | spot100={d['spot_100']['final_equity']/10000:>8.1f}만({d['spot_100']['mdd_pct']:>5.1f}%)")


if __name__ == "__main__":
    main()
