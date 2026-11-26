"""Comprehensive backtest comparing Strategy 01, Strategy 02, and Strategy 03 (S1+S2 Hybrids & 50:50 Ensemble)
across:
  1. Binance Futures BTC & ETH (4y: 2023-01-01 ~ 2026-11-24)
  2. Binance Futures Top-20 Portfolio (5.9y: 2021-01-01 ~ 2026-11-24)
  3. Upbit KRW Spot 17-Coin Portfolio (8.9y: 2018-01-01 ~ 2026-11-25)
under both 50% (Shannon) and 100% seed allocation.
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
from binance_lab.strategies.hybrid_crs_smma import HybridCrsSmmaStrategy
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
        "final": round(final_v, 2),
        "return_pct": round(ret, 2),
        "cagr_pct": round(cagr, 2),
        "mdd_pct": round(mdd, 2),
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


def _sample(arr: np.ndarray, n: int = 220) -> list[float]:
    if len(arr) <= n:
        return [round(float(v), 2) for v in arr]
    idx = np.linspace(0, len(arr) - 1, n).astype(int)
    return [round(float(arr[i]), 2) for i in idx]


def main() -> None:
    t0 = time.time()

    strategies = {
        "s1_slope6": ("S1 단독 (SMMA7/MA50 기울기6봉)", SmmaMaCrossStrategy(smma_period=7, ma_period=50, ma_slope_bars=6)),
        "s2_crs50": ("S2 단독 (CRS 365/90 밴드 ±50)", CrsTrendStrategy(length=365, avg_length=90, neutral_zone=50.0, mode="band_breakout", exit_level=0.0, require_ma_align=True)),
        "hyb_a_regime": ("하이브리드 A (CRS>0 레짐 + S1 실행)", HybridCrsSmmaStrategy(crs_entry_threshold=0.0, require_crs_ema_align=False, ma_slope_bars=6, exit_mode="fast_smma")),
        "hyb_b_fast_exit": ("하이브리드 B (CRS±50 진입 + S1 빠른청산)", HybridCrsSmmaStrategy(crs_entry_threshold=50.0, require_crs_ema_align=True, ma_slope_bars=None, exit_mode="fast_smma")),
        "hyb_c_confirm": ("하이브리드 C (CRS±25·EMA + 2중확인 청산)", HybridCrsSmmaStrategy(crs_entry_threshold=25.0, require_crs_ema_align=True, ma_slope_bars=None, exit_mode="confirm_rollover")),
    }

    print("[1/3] Loading locally cached Binance (20) & Upbit (17) datasets...", flush=True)
    bf_data = {s: fetch_futures_dataset(s, "4h", "2020-10-01", "2026-11-25", cache_dir="data_cache")[0] for s in TOP20_SYMBOLS}
    up_data = {m: fetch_upbit_krw_candles(m, 240, "2017-09-25T00:00:00Z", "2026-11-26T00:00:00Z") for m in UPBIT_17_MARKETS}

    # Unified grids
    bf_idx_59 = pd.DatetimeIndex(bf_data["BTCUSDT"][bf_data["BTCUSDT"]["open_time"] >= pd.Timestamp("2021-01-01", tz="UTC")]["open_time"])
    bf_idx_4y = pd.DatetimeIndex(bf_data["BTCUSDT"][bf_data["BTCUSDT"]["open_time"] >= pd.Timestamp("2023-01-01", tz="UTC")]["open_time"])
    up_idx_89 = pd.DatetimeIndex(up_data["KRW-BTC"][up_data["KRW-BTC"]["open_time"] >= pd.Timestamp("2018-01-01", tz="UTC")]["open_time"])

    payload: dict[str, object] = {
        "strategy_labels": {
            **{k: v[0] for k, v in strategies.items()},
            "ens_50_50": "앙상블 D (50:50 시드분산: S1 + S2)",
            "bh": "단순 보유 (Buy & Hold)",
        },
        "dates": {
            "bf_59": [bf_idx_59[i].strftime("%Y-%m-%d") for i in np.linspace(0, len(bf_idx_59) - 1, 220).astype(int)],
            "up_89": [up_idx_89[i].strftime("%Y-%m-%d") for i in np.linspace(0, len(up_idx_89) - 1, 220).astype(int)],
        },
    }

    # ------------------------------------------------------------------
    # PART 1: Binance Futures BTC & ETH (4y: 2023~2026, $100 start)
    # ------------------------------------------------------------------
    print("[2/3] Running Binance Futures BTC/ETH 4y & Top-20 5.9y...", flush=True)
    bf_4y_out: dict[str, dict[str, object]] = {}
    for sym in ("BTCUSDT", "ETHUSDT"):
        bf_4y_out[sym] = {}
        cl = bf_data[sym].set_index("open_time")["close"].reindex(bf_idx_4y).ffill().bfill().to_numpy(dtype=float)
        bh_eq = 100.0 * (cl / cl[0])
        bf_4y_out[sym]["bh"] = _curve_stats(bf_idx_4y, bh_eq)

        for mode_key, allow_short, sz in (
            ("both_50", True, 0.50),
            ("both_100", True, 1.00),
            ("long_50", False, 0.50),
            ("long_100", False, 1.00),
        ):
            mode_res: dict[str, object] = {}
            curves: dict[str, np.ndarray] = {}
            for sk, (_, strat) in strategies.items():
                cfg = BacktestConfig(
                    symbol=sym, interval="4h", initial_capital=100.0, leverage=1.0,
                    position_size_pct=sz, taker_fee=0.0005, slippage_bps=2.0,
                    maintenance_margin_rate=0.004, enable_funding=True,
                    allow_long=True, allow_short=allow_short,
                )
                res = FuturesBacktester(cfg).run(bf_data[sym], strat, eval_start="2023-01-01")
                eq = res.equity_curve.set_index("open_time")["equity"].reindex(bf_idx_4y).ffill().bfill().to_numpy(dtype=float)
                curves[sk] = eq
                st = _curve_stats(bf_idx_4y, eq)
                st["trades"] = res.metrics.total_trades
                st["win_rate"] = round(res.metrics.win_rate_pct, 1)
                st["pf"] = 999.0 if math.isinf(res.metrics.profit_factor) else round(float(res.metrics.profit_factor), 2)
                mode_res[sk] = st
            # 50:50 Ensemble of S1 + S2
            ens_eq = 0.5 * curves["s1_slope6"] + 0.5 * curves["s2_crs50"]
            ens_st = _curve_stats(bf_idx_4y, ens_eq)
            ens_st["trades"] = int((mode_res["s1_slope6"]["trades"] + mode_res["s2_crs50"]["trades"]) / 2)
            ens_st["win_rate"] = round((mode_res["s1_slope6"]["win_rate"] + mode_res["s2_crs50"]["win_rate"]) / 2, 1)
            ens_st["pf"] = round((mode_res["s1_slope6"]["pf"] + mode_res["s2_crs50"]["pf"]) / 2, 2)
            mode_res["ens_50_50"] = ens_st
            bf_4y_out[sym][mode_key] = mode_res
    payload["binance_4y"] = bf_4y_out

    # ------------------------------------------------------------------
    # PART 2: Binance Futures Top-20 Portfolio (5.9y: 2021~2026, $2,000 start)
    # ------------------------------------------------------------------
    bh_mat_bf = []
    bh_rets_bf = []
    for s in TOP20_SYMBOLS:
        cl = bf_data[s].set_index("open_time")["close"].reindex(bf_idx_59).ffill().bfill().to_numpy(dtype=float)
        eq = 100.0 * (cl / cl[0])
        bh_mat_bf.append(eq)
        bh_rets_bf.append((eq[-1] / 100.0 - 1.0) * 100.0)
    bh_port_bf = np.sum(bh_mat_bf, axis=0)

    bf_20_out: dict[str, object] = {
        "bh": {
            **_curve_stats(bf_idx_59, bh_port_bf),
            "profitable": sum(1 for r in bh_rets_bf if r > 0),
            "median_ret": round(float(np.median(bh_rets_bf)), 1),
            "yearly": _yearly(bf_idx_59, bh_port_bf),
            "curve": _sample(bh_port_bf / 20.0),  # Normalized $100 index
        }
    }

    for mode_key, allow_short, sz in (
        ("both_50", True, 0.50),
        ("both_100", True, 1.00),
        ("long_50", False, 0.50),
        ("long_100", False, 1.00),
    ):
        mode_dict: dict[str, object] = {}
        port_curves: dict[str, np.ndarray] = {}
        coin_eq_by_strat: dict[str, list[np.ndarray]] = {}

        for sk, (_, strat) in strategies.items():
            eq_mat = []
            rets = []
            beat_bh = 0
            trades_tot = 0
            fees_tot = 0.0
            fund_tot = 0.0
            liqs_tot = 0
            for i_s, s in enumerate(TOP20_SYMBOLS):
                cfg = BacktestConfig(
                    symbol=s, interval="4h", initial_capital=100.0, leverage=1.0,
                    position_size_pct=sz, taker_fee=0.0005, slippage_bps=2.0,
                    maintenance_margin_rate=0.004, enable_funding=True,
                    allow_long=True, allow_short=allow_short,
                )
                res = FuturesBacktester(cfg).run(bf_data[s], strat, eval_start="2021-01-01")
                eq = res.equity_curve.set_index("open_time")["equity"].reindex(bf_idx_59).ffill().bfill().to_numpy(dtype=float)
                eq_mat.append(eq)
                r = res.metrics.total_return_pct
                rets.append(r)
                if r > bh_rets_bf[i_s]:
                    beat_bh += 1
                trades_tot += res.metrics.total_trades
                fees_tot += res.metrics.total_fees
                fund_tot += res.metrics.total_funding_pnl
                liqs_tot += res.metrics.liquidation_count

            port_eq = np.sum(eq_mat, axis=0)
            port_curves[sk] = port_eq
            coin_eq_by_strat[sk] = eq_mat
            mode_dict[sk] = {
                **_curve_stats(bf_idx_59, port_eq),
                "profitable": sum(1 for r in rets if r > 0),
                "beat_bh": beat_bh,
                "median_ret": round(float(np.median(rets)), 1),
                "avg_trades": round(trades_tot / len(TOP20_SYMBOLS), 1),
                "fees": round(fees_tot, 1),
                "funding": round(fund_tot, 1),
                "liqs": liqs_tot,
                "yearly": _yearly(bf_idx_59, port_eq),
                "curve": _sample(port_eq / 20.0),
            }

        # 50:50 Ensemble of S1 + S2 across all 20 coins
        ens_port = 0.5 * port_curves["s1_slope6"] + 0.5 * port_curves["s2_crs50"]
        ens_coin_rets = [
            ((0.5 * coin_eq_by_strat["s1_slope6"][i][-1] + 0.5 * coin_eq_by_strat["s2_crs50"][i][-1]) / 100.0 - 1.0) * 100.0
            for i in range(len(TOP20_SYMBOLS))
        ]
        mode_dict["ens_50_50"] = {
            **_curve_stats(bf_idx_59, ens_port),
            "profitable": sum(1 for r in ens_coin_rets if r > 0),
            "beat_bh": sum(1 for i, r in enumerate(ens_coin_rets) if r > bh_rets_bf[i]),
            "median_ret": round(float(np.median(ens_coin_rets)), 1),
            "avg_trades": round((mode_dict["s1_slope6"]["avg_trades"] + mode_dict["s2_crs50"]["avg_trades"]) / 2, 1),
            "fees": round(0.5 * (mode_dict["s1_slope6"]["fees"] + mode_dict["s2_crs50"]["fees"]), 1),
            "funding": round(0.5 * (mode_dict["s1_slope6"]["funding"] + mode_dict["s2_crs50"]["funding"]), 1),
            "liqs": 0,
            "yearly": _yearly(bf_idx_59, ens_port),
            "curve": _sample(ens_port / 20.0),
        }
        bf_20_out[mode_key] = mode_dict
    payload["binance_top20"] = bf_20_out

    # ------------------------------------------------------------------
    # PART 3: Upbit KRW Spot 17-Coin Portfolio (8.9y: 2018~2026, 1,700만원 start)
    # ------------------------------------------------------------------
    print("[3/3] Running Upbit KRW Spot 17-Coin 8.9y...", flush=True)
    bh_mat_up = []
    bh_rets_up = []
    for m in UPBIT_17_MARKETS:
        cl = up_data[m].set_index("open_time")["close"].reindex(up_idx_89).ffill().bfill().to_numpy(dtype=float)
        eq = 1_000_000.0 * (cl / cl[0])
        bh_mat_up.append(eq)
        bh_rets_up.append((eq[-1] / 1_000_000.0 - 1.0) * 100.0)
    bh_port_up = np.sum(bh_mat_up, axis=0)

    up_17_out: dict[str, object] = {
        "bh": {
            **_curve_stats(up_idx_89, bh_port_up),
            "profitable": sum(1 for r in bh_rets_up if r > 0),
            "median_ret": round(float(np.median(bh_rets_up)), 1),
            "yearly": _yearly(up_idx_89, bh_port_up),
            "curve": _sample(bh_port_up / (17.0 * 10_000.0)),  # Normalized 100만원 index
        }
    }

    for mode_key, sz in (("spot_50", 0.50), ("spot_100", 1.00)):
        mode_dict: dict[str, object] = {}
        port_curves: dict[str, np.ndarray] = {}
        coin_eq_by_strat: dict[str, list[np.ndarray]] = {}
        btc_eth_map: dict[str, dict[str, dict[str, float]]] = {}

        for sk, (_, strat) in strategies.items():
            eq_mat = []
            rets = []
            beat_bh = 0
            trades_tot = 0
            fees_tot = 0.0
            btc_eth_map[sk] = {}
            for i_m, m in enumerate(UPBIT_17_MARKETS):
                cfg = BacktestConfig(
                    symbol=m, interval="4h", initial_capital=1_000_000.0, leverage=1.0,
                    position_size_pct=sz, taker_fee=0.0005, maker_fee=0.0005, slippage_bps=2.0,
                    maintenance_margin_rate=0.0, enable_funding=False,
                    allow_long=True, allow_short=False,
                )
                res = FuturesBacktester(cfg).run(up_data[m], strat, eval_start="2018-01-01")
                eq = res.equity_curve.set_index("open_time")["equity"].reindex(up_idx_89).ffill().bfill().to_numpy(dtype=float)
                eq_mat.append(eq)
                r = res.metrics.total_return_pct
                rets.append(r)
                if r > bh_rets_up[i_m]:
                    beat_bh += 1
                trades_tot += res.metrics.total_trades
                fees_tot += res.metrics.total_fees
                if m in ("KRW-BTC", "KRW-ETH"):
                    btc_eth_map[sk][m] = {
                        "final_man": round(res.metrics.final_equity / 10_000.0, 1),
                        "return_pct": round(r, 1),
                        "mdd_pct": -abs(round(res.metrics.max_drawdown_pct, 1)),
                        "trades": res.metrics.total_trades,
                        "pf": 999.0 if math.isinf(res.metrics.profit_factor) else round(float(res.metrics.profit_factor), 2),
                    }

            port_eq = np.sum(eq_mat, axis=0)
            port_curves[sk] = port_eq
            coin_eq_by_strat[sk] = eq_mat
            mode_dict[sk] = {
                **_curve_stats(up_idx_89, port_eq),
                "final_man": round(float(port_eq[-1]) / 10_000.0, 1),
                "profitable": sum(1 for r in rets if r > 0),
                "beat_bh": beat_bh,
                "median_ret": round(float(np.median(rets)), 1),
                "avg_trades": round(trades_tot / len(UPBIT_17_MARKETS), 1),
                "fees_man": round(fees_tot / 10_000.0, 1),
                "yearly": _yearly(up_idx_89, port_eq),
                "curve": _sample(port_eq / (17.0 * 10_000.0)),
                "majors": btc_eth_map[sk],
            }

        # 50:50 Ensemble
        ens_port = 0.5 * port_curves["s1_slope6"] + 0.5 * port_curves["s2_crs50"]
        ens_coin_rets = [
            ((0.5 * coin_eq_by_strat["s1_slope6"][i][-1] + 0.5 * coin_eq_by_strat["s2_crs50"][i][-1]) / 1_000_000.0 - 1.0) * 100.0
            for i in range(len(UPBIT_17_MARKETS))
        ]
        ens_majors = {}
        for idx_m, m in [(0, "KRW-BTC"), (1, "KRW-ETH")]:
            ceq = 0.5 * coin_eq_by_strat["s1_slope6"][idx_m] + 0.5 * coin_eq_by_strat["s2_crs50"][idx_m]
            cst = _curve_stats(up_idx_89, ceq)
            ens_majors[m] = {
                "final_man": round(float(ceq[-1]) / 10_000.0, 1),
                "return_pct": round(cst["return_pct"], 1),
                "mdd_pct": round(cst["mdd_pct"], 1),
                "trades": int((btc_eth_map["s1_slope6"][m]["trades"] + btc_eth_map["s2_crs50"][m]["trades"]) / 2),
                "pf": round((btc_eth_map["s1_slope6"][m]["pf"] + btc_eth_map["s2_crs50"][m]["pf"]) / 2, 2),
            }
        mode_dict["ens_50_50"] = {
            **_curve_stats(up_idx_89, ens_port),
            "final_man": round(float(ens_port[-1]) / 10_000.0, 1),
            "profitable": sum(1 for r in ens_coin_rets if r > 0),
            "beat_bh": sum(1 for i, r in enumerate(ens_coin_rets) if r > bh_rets_up[i]),
            "median_ret": round(float(np.median(ens_coin_rets)), 1),
            "avg_trades": round((mode_dict["s1_slope6"]["avg_trades"] + mode_dict["s2_crs50"]["avg_trades"]) / 2, 1),
            "fees_man": round(0.5 * (mode_dict["s1_slope6"]["fees_man"] + mode_dict["s2_crs50"]["fees_man"]), 1),
            "yearly": _yearly(up_idx_89, ens_port),
            "curve": _sample(ens_port / (17.0 * 10_000.0)),
            "majors": ens_majors,
        }
        up_17_out[mode_key] = mode_dict
    payload["upbit_17"] = up_17_out

    out_path = Path("reports/hybrid_s1_s2_results.json")
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nDone in {time.time() - t0:.1f}s -> {out_path}\n", flush=True)

    # Print crisp summary tables
    order = ["s1_slope6", "s2_crs50", "hyb_a_regime", "hyb_b_fast_exit", "hyb_c_confirm", "ens_50_50"]

    print("=== [1] BINANCE FUTURES TOP-20 (2021~2026, $2,000 start) ===")
    for mk in ("both_50", "both_100", "long_50", "long_100"):
        print(f"  -- {mk} -- (B&H: ${bf_20_out['bh']['final']:,.0f}, MDD {bf_20_out['bh']['mdd_pct']:.1f}%)")
        for sk in order:
            r = bf_20_out[mk][sk]
            print(
                f"    {sk:16s} | ${r['final']:>9,.1f} ({r['return_pct']:>+7.1f}%, CAGR {r['cagr_pct']:>+5.1f}%) "
                f"| MDD {r['mdd_pct']:>6.1f}% | Sharpe {r['sharpe']:.2f} | Calmar {r['calmar']:.2f} "
                f"| Prof {r['profitable']:2d}/20 BeatBH {r['beat_bh']:2d}/20 Med {r['median_ret']:>+6.1f}% | Trd {r['avg_trades']:>5.1f}"
            )

    print("\n=== [2] UPBIT KRW SPOT 17-COIN (2018~2026, 1,700만원 start) ===")
    for mk in ("spot_50", "spot_100"):
        print(f"  -- {mk} -- (B&H: {up_17_out['bh']['final']/10000:,.1f}만, MDD {up_17_out['bh']['mdd_pct']:.1f}%)")
        for sk in order:
            r = up_17_out[mk][sk]
            b = r["majors"]["KRW-BTC"]
            e = r["majors"]["KRW-ETH"]
            print(
                f"    {sk:16s} | {r['final_man']:>9,.1f}만 ({r['return_pct']:>+7.1f}%, CAGR {r['cagr_pct']:>+5.1f}%) "
                f"| MDD {r['mdd_pct']:>6.1f}% | Sharpe {r['sharpe']:.2f} | Calmar {r['calmar']:.2f} "
                f"| Prof {r['profitable']:2d}/17 Med {r['median_ret']:>+6.1f}% | BTC {b['final_man']:>6.0f}만 ETH {e['final_man']:>7.0f}만"
            )

    print("\n=== [3] BINANCE FUTURES BTC & ETH 4Y (2023~2026, $100 start, both_50 / long_50) ===")
    for sym in ("BTCUSDT", "ETHUSDT"):
        print(f"  -- {sym} --")
        for sk in order:
            b50 = bf_4y_out[sym]["both_50"][sk]
            b100 = bf_4y_out[sym]["both_100"][sk]
            l50 = bf_4y_out[sym]["long_50"][sk]
            print(
                f"    {sk:16s} | both50 ${b50['final']:>6.1f} ({b50['return_pct']:>+6.1f}%, MDD {b50['mdd_pct']:>5.1f}%, Trd {b50['trades']:3d}) "
                f"| both100 ${b100['final']:>6.1f} (MDD {b100['mdd_pct']:>5.1f}%) "
                f"| long50 ${l50['final']:>6.1f} (MDD {l50['mdd_pct']:>5.1f}%)"
            )


if __name__ == "__main__":
    main()
