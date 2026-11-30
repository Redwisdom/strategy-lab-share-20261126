"""Upbit KRW Spot BTC + ETH Multi-Timeframe Backtest (1h vs 4h vs 8h vs 1D).

Tests identical Hybrid S1+S2 strategies (with fixed Pine parameters CRS 365/90 + SMMA7/MA50,
plus time-scaled CRS variants for 8h/1D) on Upbit KRW-BTC & KRW-ETH across:
  - 1h (60m official Upbit candles)
  - 4h (240m official Upbit candles — baseline)
  - 8h (exact 2-bar resample from 240m, UTC 00/08/16 aligned)
  - 1D (exact 6-bar resample from 240m, UTC 00:00 = KST 09:00 official Upbit daily)

Evaluated over both:
  - 5.9y common full-warmup window: 2021-01-01 ~ 2026-11-25 (all 4 TFs 100% warmed up)
  - 8.9y full Upbit history:        2018-01-01 ~ 2026-11-25 (1D CRS 365/90 warms up late 2018)
under 100% and 50% seed allocation (200만원 = BTC 100만 + ETH 100만, 0.05% fee + 2 bps slippage).
"""

from __future__ import annotations

import json
import math
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

from binance_lab.data.upbit import fetch_upbit_krw_candles
from binance_lab.engine.models import BacktestConfig
from binance_lab.engine.simulator import FuturesBacktester
from binance_lab.strategies.base import BaseStrategy
from binance_lab.strategies.crs_trend import CrsTrendStrategy
from binance_lab.strategies.hybrid_crs_smma import HybridCrsSmmaStrategy
from binance_lab.strategies.smma_ma_cross import SmmaMaCrossStrategy

COINS = ["KRW-BTC", "KRW-ETH"]


class _PrecomputedStrategy(BaseStrategy):
    def __init__(self, sig: pd.Series, name: str, params_dict: dict) -> None:
        self._sig = sig
        self.name = name
        self._params = params_dict

    def get_params(self) -> dict:
        return self._params

    def generate_signals(self, df: pd.DataFrame) -> pd.Series:
        return self._sig


def resample_ohlcv(df: pd.DataFrame, rule: str) -> pd.DataFrame:
    """Exact OHLCV resampling aligned to UTC 00:00 (KST 09:00 for 1D)."""
    tmp = df.set_index("open_time").sort_index()
    agg = tmp.resample(rule, origin="epoch").agg(
        {
            "open": "first",
            "high": "max",
            "low": "min",
            "close": "last",
            "volume": "sum",
            "funding_rate": "sum",
        }
    ).dropna(subset=["open", "close"])
    return agg.reset_index()


def _curve_stats(times: pd.DatetimeIndex, eq: np.ndarray) -> dict[str, float]:
    init_v = float(eq[0])
    final_v = float(eq[-1])
    ret = ((final_v / init_v) - 1.0) * 100.0
    peaks = np.maximum.accumulate(eq)
    mdd = float(np.where(peaks > 0, (eq - peaks) / peaks * 100.0, 0.0).min())
    days = max(1.0, (times[-1] - times[0]).total_seconds() / 86400.0)
    cagr = (math.exp(max(-50.0, min(15.0, (365.25 / days) * math.log(max(1e-9, final_v / init_v))))) - 1.0) * 100.0
    daily = pd.Series(eq, index=times).resample("1D").last().dropna()
    d_ret = daily.pct_change().dropna()
    sharpe = float((d_ret.mean() / d_ret.std(ddof=1)) * math.sqrt(365.0)) if len(d_ret) > 1 and float(d_ret.std(ddof=1)) > 0 else 0.0
    calmar = (cagr / abs(mdd)) if mdd < -1e-9 else 0.0
    return {
        "final_man": round(final_v, 1),
        "return_pct": round(ret, 1),
        "cagr_pct": round(cagr, 1),
        "mdd_pct": round(mdd, 1),
        "sharpe": round(sharpe, 2),
        "calmar": round(calmar, 2),
    }


def _yearly(times: pd.DatetimeIndex, eq: np.ndarray) -> dict[str, float]:
    s = pd.Series(eq, index=times)
    out: dict[str, float] = {}
    prev: float | None = None
    for y in sorted({int(t.year) for t in times}):
        sub = s[s.index.year == y]
        if sub.empty:
            continue
        st = prev if prev is not None else float(sub.iloc[0])
        en = float(sub.iloc[-1])
        out[str(y)] = round(((en / st) - 1.0) * 100.0, 1) if st > 0 else 0.0
        prev = en
    return out


def _sample(arr: np.ndarray, n: int = 240) -> list[float]:
    if len(arr) <= n:
        return [round(float(v), 2) for v in arr]
    idx = np.linspace(0, len(arr) - 1, n).astype(int)
    return [round(float(arr[i]), 2) for i in idx]


def _run_tf_window(
    datasets: dict[str, pd.DataFrame],
    interval_label: str,
    eval_start: pd.Timestamp,
    eval_end: pd.Timestamp,
    pos_pct: float,
    strategies: dict[str, tuple[str, BaseStrategy]],
    sig_cache: dict[tuple[str, str], pd.Series],
) -> dict:
    btc_df = datasets["KRW-BTC"]
    btc_mask = (btc_df["open_time"] >= eval_start) & (btc_df["open_time"] <= eval_end)
    unified_idx = pd.DatetimeIndex(btc_df.loc[btc_mask, "open_time"])

    out: dict[str, dict] = {}
    # Buy & Hold
    bh_port = np.zeros(len(unified_idx), dtype=float)
    bh_coins = {}
    for sym in COINS:
        df = datasets[sym]
        sub = df.loc[(df["open_time"] >= eval_start) & (df["open_time"] <= eval_end)]
        px = sub["close"].to_numpy(dtype=float)
        eq = 100.0 * (px / px[0])
        eq_s = pd.Series(eq, index=pd.DatetimeIndex(sub["open_time"])).reindex(unified_idx).ffill().fillna(100.0).to_numpy(dtype=float)
        bh_port += eq_s
        cs = _curve_stats(unified_idx, eq_s)
        cs.update({"trades": 1, "win_rate_pct": 0.0, "pf": 0.0, "fees_man": 0.0})
        bh_coins[sym] = cs
    bh_st = _curve_stats(unified_idx, bh_port)
    bh_st.update(
        {
            "trades": 2,
            "win_rate_pct": 0.0,
            "pf": 0.0,
            "fees_man": 0.0,
            "yearly": _yearly(unified_idx, bh_port),
            "curve_man": _sample(bh_port),
            "dd_pct": _sample(np.where(np.maximum.accumulate(bh_port) > 0, (bh_port - np.maximum.accumulate(bh_port)) / np.maximum.accumulate(bh_port) * 100.0, 0.0)),
            "coins": bh_coins,
        }
    )
    out["bh"] = bh_st

    for skey, (_, strat) in strategies.items():
        port = np.zeros(len(unified_idx), dtype=float)
        coin_stats = {}
        tot_trades = 0
        tot_wins = 0
        tot_fees = 0.0
        g_win = 0.0
        g_loss = 0.0

        for sym in COINS:
            df = datasets[sym]
            cache_k = (skey, sym)
            if cache_k not in sig_cache:
                sig_cache[cache_k] = strat.generate_signals(df)
            sig_full = sig_cache[cache_k]

            mask = (df["open_time"] >= eval_start) & (df["open_time"] <= eval_end)
            sub_df = df.loc[mask].reset_index(drop=True)
            sub_sig = sig_full.loc[mask].reset_index(drop=True)

            cfg = BacktestConfig(
                symbol=sym,
                interval=interval_label,
                initial_capital=100.0,
                leverage=1.0,
                position_size_pct=pos_pct,
                taker_fee=0.0005,
                slippage_bps=2.0,
                maintenance_margin_rate=0.0,
                allow_long=True,
                allow_short=False,
                enable_funding=False,
            )
            res = FuturesBacktester(cfg).run(sub_df, _PrecomputedStrategy(sub_sig, strat.name, strat.get_params()))
            eq_s = pd.Series(res.equity_curve["equity"].to_numpy(dtype=float), index=pd.DatetimeIndex(sub_df["open_time"]))
            aligned = eq_s.reindex(unified_idx).ffill().fillna(100.0).to_numpy(dtype=float)
            port += aligned

            c_wins = sum(1 for tr in res.trades if tr.net_pnl > 0)
            c_gw = sum(tr.net_pnl for tr in res.trades if tr.net_pnl > 0)
            c_gl = sum(abs(tr.net_pnl) for tr in res.trades if tr.net_pnl < 0)
            tot_trades += res.metrics.total_trades
            tot_wins += c_wins
            tot_fees += res.metrics.total_fees
            g_win += c_gw
            g_loss += c_gl

            cs = _curve_stats(unified_idx, aligned)
            cs.update(
                {
                    "trades": res.metrics.total_trades,
                    "win_rate_pct": round((c_wins / res.metrics.total_trades * 100.0) if res.metrics.total_trades > 0 else 0.0, 1),
                    "pf": round(min(c_gw / c_gl, 99.0) if c_gl > 0 else (99.0 if c_gw > 0 else 0.0), 2),
                    "fees_man": round(res.metrics.total_fees, 2),
                }
            )
            coin_stats[sym] = cs

        st = _curve_stats(unified_idx, port)
        st.update(
            {
                "trades": tot_trades,
                "win_rate_pct": round((tot_wins / tot_trades * 100.0) if tot_trades > 0 else 0.0, 1),
                "pf": round(min(g_win / g_loss, 99.0) if g_loss > 0 else (99.0 if g_win > 0 else 0.0), 2),
                "fees_man": round(tot_fees, 2),
                "yearly": _yearly(unified_idx, port),
                "curve_man": _sample(port),
                "dd_pct": _sample(np.where(np.maximum.accumulate(port) > 0, (port - np.maximum.accumulate(port)) / np.maximum.accumulate(port) * 100.0, 0.0)),
                "coins": coin_stats,
            }
        )
        out[skey] = st

    dates = [unified_idx[i].strftime("%Y-%m-%d") for i in np.linspace(0, len(unified_idx) - 1, min(240, len(unified_idx))).astype(int)]
    return {"dates": dates, "results": out}


def main() -> None:
    t0 = time.time()
    print("[1/3] Fetching Upbit 1h (60m) candles for KRW-BTC & KRW-ETH...", flush=True)
    with ThreadPoolExecutor(max_workers=2) as ex:
        futs = {m: ex.submit(fetch_upbit_krw_candles, m, 60, "2017-09-25T00:00:00Z", "2026-11-26T00:00:00Z") for m in COINS}
        data_1h = {m: futs[m].result() for m in COINS}
    for m in COINS:
        print(f"  1h {m}: {len(data_1h[m]):,} bars ({str(data_1h[m]['open_time'].iloc[0])[:10]} ~ {str(data_1h[m]['open_time'].iloc[-1])[:10]})", flush=True)

    print("[2/3] Loading cached 4h (240m) and resampling 8h & 1D...", flush=True)
    data_4h = {m: fetch_upbit_krw_candles(m, 240, "2017-09-25T00:00:00Z", "2026-11-26T00:00:00Z") for m in COINS}
    data_8h = {m: resample_ohlcv(data_4h[m], "8h") for m in COINS}
    data_1d = {m: resample_ohlcv(data_4h[m], "1D") for m in COINS}
    for tf_name, dm in [("4h", data_4h), ("8h", data_8h), ("1D", data_1d)]:
        print(f"  {tf_name} KRW-BTC: {len(dm['KRW-BTC']):,} bars", flush=True)

    base_strategies = {
        "s1_slope6": ("S1 단독 (SMMA7/MA50 기울기6봉)", SmmaMaCrossStrategy(smma_period=7, ma_period=50, ma_slope_bars=6)),
        "s2_crs50": ("S2 단독 (CRS 365/90 ±50)", CrsTrendStrategy(length=365, avg_length=90, neutral_zone=50.0, mode="band_breakout", exit_level=0.0, require_ma_align=True)),
        "hyb_a": ("하이브리드 A (CRS>0 + S1)", HybridCrsSmmaStrategy(crs_entry_threshold=0.0, require_crs_ema_align=False, ma_slope_bars=6, exit_mode="fast_smma")),
        "hyb_b": ("하이브리드 B (CRS±50 + 빠른청산)", HybridCrsSmmaStrategy(crs_entry_threshold=50.0, require_crs_ema_align=True, ma_slope_bars=None, exit_mode="fast_smma")),
        "hyb_c": ("하이브리드 C (CRS±25·EMA + 2중청산)", HybridCrsSmmaStrategy(crs_entry_threshold=25.0, require_crs_ema_align=True, ma_slope_bars=None, exit_mode="confirm_rollover")),
    }
    scaled_bonus = {
        "8h": {
            "hyb_c_scaled": ("하이브리드 C-시간환산 (CRS 182/45)", HybridCrsSmmaStrategy(crs_length=182, crs_avg_length=45, smma_period=7, ma_period=50, crs_entry_threshold=25.0, require_crs_ema_align=True, ma_slope_bars=None, exit_mode="confirm_rollover")),
        },
        "1d": {
            "hyb_c_scaled": ("하이브리드 C-시간환산 (CRS 61/15)", HybridCrsSmmaStrategy(crs_length=61, crs_avg_length=15, smma_period=7, ma_period=50, crs_entry_threshold=25.0, require_crs_ema_align=True, ma_slope_bars=None, exit_mode="confirm_rollover")),
        },
        "1h": {
            "hyb_c_scaled": ("하이브리드 C-시간환산 (CRS 1460/360)", HybridCrsSmmaStrategy(crs_length=1460, crs_avg_length=360, smma_period=28, ma_period=200, crs_entry_threshold=25.0, require_crs_ema_align=True, ma_slope_bars=None, exit_mode="confirm_rollover")),
        },
    }

    labels = {
        "bh": "단순 홀딩 (Buy & Hold)",
        **{k: v[0] for k, v in base_strategies.items()},
        "hyb_c_scaled": "하이브리드 C (4h 등가 시간환산)",
    }

    tf_datasets = [
        ("1h", "1시간봉 (1h)", data_1h),
        ("4h", "4시간봉 (4h · 기존 기준선)", data_4h),
        ("8h", "8시간봉 (8h)", data_8h),
        ("1d", "일봉 (1D · KST 09:00 마감)", data_1d),
    ]
    e_end = pd.Timestamp("2026-11-25 23:00:00", tz="UTC")
    windows = {
        "w_59y": (pd.Timestamp("2021-01-01 00:00:00", tz="UTC"), e_end, "최근 5.9년 공통 풀워밍업 (2021-01-01 ~ 2026-11-25)"),
        "w_89y": (pd.Timestamp("2018-01-01 00:00:00", tz="UTC"), e_end, "업비트 전체 8.9년 (2018-01-01 ~ 2026-11-25)"),
    }

    print("[3/3] Running multi-timeframe backtests (1h / 4h / 8h / 1D)...", flush=True)
    payload: dict[str, object] = {
        "labels": labels,
        "tf_meta": {k: title for k, title, _ in tf_datasets},
        "windows": {},
    }

    for tf_key, tf_title, ds in tf_datasets:
        t_tf = time.time()
        strats_tf = {**base_strategies, **scaled_bonus.get(tf_key, {})}
        sig_cache: dict[tuple[str, str], pd.Series] = {}
        for wkey, (ws, we, wtitle) in windows.items():
            if wkey not in payload["windows"]:
                payload["windows"][wkey] = {"title": wtitle, "timeframes": {}}
            tf_obj = {}
            for pk, pp in [("p100", 1.00), ("p50", 0.50)]:
                tf_obj[pk] = _run_tf_window(ds, tf_key, ws, we, pp, strats_tf, sig_cache)
            payload["windows"][wkey]["timeframes"][tf_key] = tf_obj
        print(f"  Completed {tf_key} in {time.time() - t_tf:.1f}s", flush=True)

    out_path = Path("reports/upbit_timeframes_results.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    print(f"\nAll done in {time.time() - t0:.1f}s -> {out_path}\n")

    def _print_tf_summary(wkey: str, pk: str, heading: str) -> None:
        print(f"================ {heading} ================")
        tfs = payload["windows"][wkey]["timeframes"]
        for skey in ("hyb_c", "hyb_a", "hyb_b", "s2_crs50", "s1_slope6"):
            print(f"\n[{labels[skey]}]")
            print(f"{'Timeframe':16s} | {'합계(200만)':>11s} | {'수익률':>10s} | {'CAGR':>7s} | {'MDD':>7s} | {'Sharpe':>6s} | {'Calmar':>6s} | {'거래수':>6s} | {'승률':>5s} | {'PF':>5s} | {'BTC(100만)':>10s} | {'ETH(100만)':>10s}")
            print("-" * 138)
            for tfk, _, _ in tf_datasets:
                r = tfs[tfk][pk]["results"][skey]
                b = r["coins"]["KRW-BTC"]
                e = r["coins"]["KRW-ETH"]
                print(
                    f"{tfk:16s} | {r['final_man']:9.1f}만 | {r['return_pct']:+9.1f}% | {r['cagr_pct']:+6.1f}% | "
                    f"{r['mdd_pct']:6.1f}% | {r['sharpe']:6.2f} | {r['calmar']:6.2f} | {r['trades']:6d} | "
                    f"{r['win_rate_pct']:4.1f}% | {r['pf']:5.2f} | {b['final_man']:8.1f}만 | {e['final_man']:8.1f}만"
                )
        # Bonus scaled check
        print("\n[보너스: 하이브리드 C — 4h 등가 시간환산 파라미터]")
        for tfk in ("1h", "8h", "1d"):
            r = tfs[tfk][pk]["results"]["hyb_c_scaled"]
            print(f"  {tfk:4s} 환산: 합계 {r['final_man']:8.1f}만 ({r['return_pct']:+8.1f}%, CAGR {r['cagr_pct']:+5.1f}%, MDD {r['mdd_pct']:5.1f}%, Sharpe {r['sharpe']:.2f}, Calmar {r['calmar']:.2f}, 거래 {r['trades']}회)")
        print()

    _print_tf_summary("w_59y", "p100", "1. 최근 5.9년 공통 풀워밍업 (2021~2026, 시드 100%)")
    _print_tf_summary("w_89y", "p100", "2. 업비트 전체 8.9년 (2018~2026, 시드 100%)")
    _print_tf_summary("w_59y", "p50", "3. 최근 5.9년 (2021~2026, 시드 50%)")
    _print_tf_summary("w_89y", "p50", "4. 업비트 전체 8.9년 (2018~2026, 시드 50%)")


if __name__ == "__main__":
    main()
