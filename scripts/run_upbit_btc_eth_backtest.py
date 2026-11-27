"""Upbit KRW Spot BTC + ETH (2-Asset Core) Hybrid Strategy Backtest & Bithumb Comparison.

Runs identical S1 / S2 / Hybrid A, B, C / Ensemble D / Buy & Hold backtests on:
  - Upbit KRW-BTC & KRW-ETH (4h, Long-Only 1x, 0.05% fee + 2 bps slippage, 0% funding)
  - Bithumb KRW-BTC & KRW-ETH (4h, Long-Only 1x, 0.04% coupon fee + 2 bps slippage, 0% funding)
across:
  1. 8.9-year full Upbit window: 2018-01-01 ~ 2026-11-25 (200만원 = BTC 100만 + ETH 100만)
  2. 5.9-year recent cycle window: 2021-01-01 ~ 2026-11-25 (200만원 = BTC 100만 + ETH 100만)
under both 100% seed allocation (primary) and 50% seed allocation (reference).
"""

from __future__ import annotations

import json
import math
import time
from pathlib import Path

import numpy as np
import pandas as pd

from binance_lab.data.bithumb import fetch_bithumb_krw_candles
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


def _run_exchange_window(
    datasets: dict[str, pd.DataFrame],
    eval_start: pd.Timestamp,
    eval_end: pd.Timestamp,
    fee_rate: float,
    slippage_bps: float,
    pos_pct: float,
    strategies: dict[str, tuple[str, BaseStrategy]],
) -> dict:
    # Unified index from KRW-BTC within [eval_start, eval_end]
    btc_df = datasets["KRW-BTC"]
    btc_mask = (btc_df["open_time"] >= eval_start) & (btc_df["open_time"] <= eval_end)
    unified_idx = pd.DatetimeIndex(btc_df.loc[btc_mask, "open_time"])

    out: dict[str, dict] = {}
    raw_curves: dict[str, dict[str, np.ndarray]] = {}

    # Buy & Hold (100만 BTC + 100만 ETH = 200만)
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
        cs.update({"trades": 1, "win_rate_pct": 0.0, "pf": 0.0, "fees_man": 0.0, "exposure_pct": 100.0})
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
        raw_curves[skey] = {}
        tot_trades = 0
        tot_wins = 0
        tot_fees = 0.0
        g_win = 0.0
        g_loss = 0.0

        for sym in COINS:
            df = datasets[sym]
            sig_full = strat.generate_signals(df)
            mask = (df["open_time"] >= eval_start) & (df["open_time"] <= eval_end)
            sub_df = df.loc[mask].reset_index(drop=True)
            sub_sig = sig_full.loc[mask].reset_index(drop=True)
            cfg = BacktestConfig(
                symbol=sym,
                interval="4h",
                initial_capital=100.0,  # 100만원
                leverage=1.0,
                position_size_pct=pos_pct,
                taker_fee=fee_rate,
                slippage_bps=slippage_bps,
                maintenance_margin_rate=0.0,
                allow_long=True,
                allow_short=False,
                enable_funding=False,
            )
            res = FuturesBacktester(cfg).run(sub_df, _PrecomputedStrategy(sub_sig, strat.name, strat.get_params()))
            eq_s = pd.Series(res.equity_curve["equity"].to_numpy(dtype=float), index=pd.DatetimeIndex(sub_df["open_time"]))
            aligned = eq_s.reindex(unified_idx).ffill().fillna(100.0).to_numpy(dtype=float)
            port += aligned
            raw_curves[skey][sym] = aligned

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
                    "exposure_pct": round(res.metrics.exposure_pct, 1),
                    "yearly": _yearly(unified_idx, aligned),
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

    # Ensemble D: 50% S1 + 50% S2 per coin
    ens_port = np.zeros(len(unified_idx), dtype=float)
    ens_coins = {}
    for sym in COINS:
        c_eq = 0.5 * raw_curves["s1_slope6"][sym] + 0.5 * raw_curves["s2_crs50"][sym]
        ens_port += c_eq
        cs = _curve_stats(unified_idx, c_eq)
        cs.update(
            {
                "trades": int(round(0.5 * (out["s1_slope6"]["coins"][sym]["trades"] + out["s2_crs50"]["coins"][sym]["trades"]))),
                "win_rate_pct": round(0.5 * (out["s1_slope6"]["coins"][sym]["win_rate_pct"] + out["s2_crs50"]["coins"][sym]["win_rate_pct"]), 1),
                "pf": round(0.5 * (out["s1_slope6"]["coins"][sym]["pf"] + out["s2_crs50"]["coins"][sym]["pf"]), 2),
                "fees_man": round(0.5 * (out["s1_slope6"]["coins"][sym]["fees_man"] + out["s2_crs50"]["coins"][sym]["fees_man"]), 2),
                "exposure_pct": round(0.5 * (out["s1_slope6"]["coins"][sym]["exposure_pct"] + out["s2_crs50"]["coins"][sym]["exposure_pct"]), 1),
                "yearly": _yearly(unified_idx, c_eq),
            }
        )
        ens_coins[sym] = cs

    ens_st = _curve_stats(unified_idx, ens_port)
    ens_st.update(
        {
            "trades": int(round(0.5 * (out["s1_slope6"]["trades"] + out["s2_crs50"]["trades"]))),
            "win_rate_pct": round(0.5 * (out["s1_slope6"]["win_rate_pct"] + out["s2_crs50"]["win_rate_pct"]), 1),
            "pf": round(0.5 * (out["s1_slope6"]["pf"] + out["s2_crs50"]["pf"]), 2),
            "fees_man": round(0.5 * (out["s1_slope6"]["fees_man"] + out["s2_crs50"]["fees_man"]), 2),
            "yearly": _yearly(unified_idx, ens_port),
            "curve_man": _sample(ens_port),
            "dd_pct": _sample(np.where(np.maximum.accumulate(ens_port) > 0, (ens_port - np.maximum.accumulate(ens_port)) / np.maximum.accumulate(ens_port) * 100.0, 0.0)),
            "coins": ens_coins,
        }
    )
    out["ens_50_50"] = ens_st

    dates = [unified_idx[i].strftime("%Y-%m-%d") for i in np.linspace(0, len(unified_idx) - 1, min(240, len(unified_idx))).astype(int)]
    return {"dates": dates, "results": out}


def main() -> None:
    t0 = time.time()
    strategies = {
        "s1_slope6": ("S1 단독 (SMMA7/MA50 기울기6봉)", SmmaMaCrossStrategy(smma_period=7, ma_period=50, ma_slope_bars=6)),
        "s2_crs50": ("S2 단독 (CRS 365/90 밴드 ±50)", CrsTrendStrategy(length=365, avg_length=90, neutral_zone=50.0, mode="band_breakout", exit_level=0.0, require_ma_align=True)),
        "hyb_a": ("하이브리드 A (CRS>0 + S1 실행)", HybridCrsSmmaStrategy(crs_entry_threshold=0.0, require_crs_ema_align=False, ma_slope_bars=6, exit_mode="fast_smma")),
        "hyb_b": ("하이브리드 B (CRS±50 + S1 빠른청산)", HybridCrsSmmaStrategy(crs_entry_threshold=50.0, require_crs_ema_align=True, ma_slope_bars=None, exit_mode="fast_smma")),
        "hyb_c": ("하이브리드 C (CRS±25·EMA + 2중청산)", HybridCrsSmmaStrategy(crs_entry_threshold=25.0, require_crs_ema_align=True, ma_slope_bars=None, exit_mode="confirm_rollover")),
    }
    labels = {
        "bh": "단순 홀딩 (Buy & Hold)",
        **{k: v[0] for k, v in strategies.items()},
        "ens_50_50": "앙상블 D (50:50 S1+S2 분산)",
    }

    print("[1/2] Loading cached Upbit & Bithumb BTC/ETH 4h datasets...", flush=True)
    upbit_data = {m: fetch_upbit_krw_candles(m, 240, "2017-09-25T00:00:00Z", "2026-11-26T00:00:00Z") for m in COINS}
    bithumb_data = {m: fetch_bithumb_krw_candles(m, 240, "2016-06-01T00:00:00Z", "2026-11-26T00:00:00Z") for m in COINS}

    print("[2/2] Running Upbit vs Bithumb BTC+ETH backtests (8.9y & 5.9y, 100% & 50% seed)...", flush=True)
    e_end = pd.Timestamp("2026-11-25 20:00:00", tz="UTC")
    windows = {
        "w_89y": (pd.Timestamp("2018-01-01 00:00:00", tz="UTC"), e_end, "8.9년 (2018-01-01 ~ 2026-11-25)"),
        "w_59y": (pd.Timestamp("2021-01-01 00:00:00", tz="UTC"), e_end, "5.9년 (2021-01-01 ~ 2026-11-25)"),
    }

    payload: dict[str, object] = {"labels": labels, "windows": {}}
    for wkey, (ws, we, wtitle) in windows.items():
        w_obj: dict[str, object] = {"title": wtitle}
        for pos_key, pos_pct in [("p100", 1.00), ("p50", 0.50)]:
            w_obj[f"upbit_{pos_key}"] = _run_exchange_window(upbit_data, ws, we, fee_rate=0.0005, slippage_bps=2.0, pos_pct=pos_pct, strategies=strategies)
            w_obj[f"upbit_5bps_{pos_key}"] = _run_exchange_window(upbit_data, ws, we, fee_rate=0.0005, slippage_bps=5.0, pos_pct=pos_pct, strategies=strategies)
            w_obj[f"bithumb_{pos_key}"] = _run_exchange_window(bithumb_data, ws, we, fee_rate=0.0004, slippage_bps=2.0, pos_pct=pos_pct, strategies=strategies)
        payload["windows"][wkey] = w_obj

    out_path = Path("reports/upbit_btc_eth_results.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    print(f"Done in {time.time() - t0:.2f}s -> {out_path}\n")

    def _print_tbl(title: str, res_map: dict) -> None:
        print(f"=== {title} ===")
        print(f"{'Strategy':36s} | {'합계(200만)':>11s} | {'수익률':>10s} | {'CAGR':>7s} | {'MDD':>7s} | {'Sharpe':>6s} | {'Calmar':>6s} | {'BTC(100만)':>11s} | {'BTC MDD':>7s} | {'ETH(100만)':>11s} | {'ETH MDD':>7s}")
        print("-" * 145)
        for k, r in res_map.items():
            b = r["coins"]["KRW-BTC"]
            e = r["coins"]["KRW-ETH"]
            print(
                f"{labels[k]:36s} | {r['final_man']:9.1f}만 | {r['return_pct']:+9.1f}% | {r['cagr_pct']:+6.1f}% | "
                f"{r['mdd_pct']:6.1f}% | {r['sharpe']:6.2f} | {r['calmar']:6.2f} | "
                f"{b['final_man']:9.1f}만 | {b['mdd_pct']:6.1f}% | {e['final_man']:9.1f}만 | {e['mdd_pct']:6.1f}%"
            )
        print()

    _print_tbl("1A. 업비트 BTC+ETH 8.9년 (2018~2026, 시드 100%, 0.05%+2bps)", payload["windows"]["w_89y"]["upbit_p100"]["results"])
    _print_tbl("1B. [동일기간 비교] 빗썸 BTC+ETH 8.9년 (2018~2026, 시드 100%, 0.04%+2bps)", payload["windows"]["w_89y"]["bithumb_p100"]["results"])
    _print_tbl("1C. 업비트 BTC+ETH 8.9년 (2018~2026, 시드 50%, 0.05%+2bps)", payload["windows"]["w_89y"]["upbit_p50"]["results"])
    _print_tbl("2A. 업비트 BTC+ETH 5.9년 (2021~2026, 시드 100%, 0.05%+2bps)", payload["windows"]["w_59y"]["upbit_p100"]["results"])
    _print_tbl("2B. [동일기간 비교] 빗썸 BTC+ETH 5.9년 (2021~2026, 시드 100%, 0.04%+2bps)", payload["windows"]["w_59y"]["bithumb_p100"]["results"])
    _print_tbl("2C. 업비트 BTC+ETH 5.9년 (2021~2026, 시드 50%, 0.05%+2bps)", payload["windows"]["w_59y"]["upbit_p50"]["results"])
    _print_tbl("3.  [보수적 슬리피지 5bps] 업비트 BTC+ETH 8.9년 (시드 100%)", payload["windows"]["w_89y"]["upbit_5bps_p100"]["results"])


if __name__ == "__main__":
    main()
