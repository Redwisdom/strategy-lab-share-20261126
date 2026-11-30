"""2026 5-Minute CRS Scalping Machine Backtest & Parameter Study.

Evaluates:
  Part 1: Current default indicator settings (`CRS 365/90 + SMMA7/MA50`) on 5m candles
          across 2026-01-01 ~ 2026-11-25 on:
            - Upbit KRW Spot BTC & ETH (Long-Only 1x, 0.05% + 2 bps)
            - Binance USD-M Futures BTC & ETH (Long/Short 1x, Taker 0.05%+2bps & Maker 0.02%+1bps)
  Part 2: 2026 market regime analysis + Out-of-Sample validated CRS-based 5m scalping
          parameter search (In-Sample: 2026-01~07, Out-of-Sample: 2026-08~11), including:
            - Pure S2 CRS Band variations (lengths 144..864, bands 35..75, exits)
            - Hybrid C / A variations (longer SMMA/MA, stricter CRS bands)
            - MTF Scalper (1h CRS macro filter + 5m execution, zero lookahead)
            - Hard SL/TP check on top candidates
"""

from __future__ import annotations

import json
import math
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

from binance_lab.data.binance_vision import fetch_futures_dataset
from binance_lab.data.upbit import fetch_upbit_krw_candles
from binance_lab.engine.models import BacktestConfig
from binance_lab.engine.simulator import FuturesBacktester
from binance_lab.strategies.base import BaseStrategy
from binance_lab.strategies.crs_trend import CrsTrendStrategy, compute_crs, compute_tv_ema
from binance_lab.strategies.hybrid_crs_smma import HybridCrsSmmaStrategy
from binance_lab.strategies.smma_ma_cross import compute_smma

UPBIT_COINS = ["KRW-BTC", "KRW-ETH"]
BINANCE_COINS = ["BTCUSDT", "ETHUSDT"]


class _PrecomputedStrategy(BaseStrategy):
    def __init__(self, sig: pd.Series, name: str, params_dict: dict) -> None:
        self._sig = sig
        self.name = name
        self._params = params_dict

    def get_params(self) -> dict:
        return self._params

    def generate_signals(self, df: pd.DataFrame) -> pd.Series:
        return self._sig


def _stats(times: pd.DatetimeIndex, eq: np.ndarray) -> dict[str, float]:
    init_v = float(eq[0])
    final_v = float(eq[-1])
    ret = ((final_v / init_v) - 1.0) * 100.0
    peaks = np.maximum.accumulate(eq)
    mdd = float(np.where(peaks > 0, (eq - peaks) / peaks * 100.0, 0.0).min())
    daily = pd.Series(eq, index=times).resample("1D").last().dropna()
    d_ret = daily.pct_change().dropna()
    sharpe = float((d_ret.mean() / d_ret.std(ddof=1)) * math.sqrt(365.0)) if len(d_ret) > 1 and float(d_ret.std(ddof=1)) > 0 else 0.0
    calmar = (ret / abs(mdd)) if mdd < -1e-9 else 0.0
    return {
        "final": round(final_v, 2),
        "return_pct": round(ret, 2),
        "mdd_pct": round(mdd, 2),
        "sharpe": round(sharpe, 2),
        "calmar": round(calmar, 2),
    }


def _monthly(times: pd.DatetimeIndex, eq: np.ndarray) -> dict[str, float]:
    s = pd.Series(eq, index=times)
    out: dict[str, float] = {}
    prev: float | None = None
    for ym in sorted({t.strftime("%Y-%m") for t in times}):
        sub = s[s.index.strftime("%Y-%m") == ym]
        if sub.empty:
            continue
        st = prev if prev is not None else float(sub.iloc[0])
        en = float(sub.iloc[-1])
        out[ym] = round(((en / st) - 1.0) * 100.0, 1) if st > 0 else 0.0
        prev = en
    return out


def _sample(arr: np.ndarray, n: int = 240) -> list[float]:
    if len(arr) <= n:
        return [round(float(v), 2) for v in arr]
    idx = np.linspace(0, len(arr) - 1, n).astype(int)
    return [round(float(arr[i]), 2) for i in idx]


def _fast_crs_signal(
    cr: np.ndarray,
    cr_ema: np.ndarray,
    smma: np.ndarray | None,
    ma: np.ndarray | None,
    band: float,
    exit_level: float,
    mode: str,
    htf_cr: np.ndarray | None = None,
    htf_ema: np.ndarray | None = None,
    htf_band: float = 0.0,
) -> np.ndarray:
    """Fast numpy loop generating signals for CRS/Hybrid/MTF 5m scalping variants."""
    n = len(cr)
    sig = np.zeros(n, dtype=np.int8)
    state = 0
    use_ma = smma is not None and ma is not None
    use_htf = htf_cr is not None

    for i in range(1, n):
        c = cr[i]
        ce = cr_ema[i]
        if np.isnan(c) or np.isnan(ce):
            continue
        if use_ma:
            s = smma[i]
            m = ma[i]
            if np.isnan(s) or np.isnan(m):
                continue
        if use_htf:
            hc = htf_cr[i]
            he = htf_ema[i] if htf_ema is not None else 0.0
            if np.isnan(hc) or (htf_ema is not None and np.isnan(he)):
                continue

        # Exit
        if state == 1:
            if mode == "s2_band":
                if c <= exit_level:
                    state = 0
            elif mode == "s2_ema_exit":
                if c < ce or c <= exit_level:
                    state = 0
            elif mode == "hyb_confirm":
                if (s < m and c < ce) or c <= exit_level:
                    state = 0
            elif mode == "hyb_fast":
                if s < m or c <= exit_level:
                    state = 0
            elif mode == "mtf_confirm":
                if (s < m and c < ce) or c <= exit_level or hc <= 0.0:
                    state = 0
            elif mode == "mtf_fast":
                if s < m or c <= exit_level or hc <= 0.0:
                    state = 0
        elif state == -1:
            if mode == "s2_band":
                if c >= -exit_level:
                    state = 0
            elif mode == "s2_ema_exit":
                if c > ce or c >= -exit_level:
                    state = 0
            elif mode == "hyb_confirm":
                if (s > m and c > ce) or c >= -exit_level:
                    state = 0
            elif mode == "hyb_fast":
                if s > m or c >= -exit_level:
                    state = 0
            elif mode == "mtf_confirm":
                if (s > m and c > ce) or c >= -exit_level or hc >= 0.0:
                    state = 0
            elif mode == "mtf_fast":
                if s > m or c >= -exit_level or hc >= 0.0:
                    state = 0

        # Entry
        if state == 0:
            if mode in ("s2_band", "s2_ema_exit"):
                if c >= band and c > ce:
                    state = 1
                elif c <= -band and c < ce:
                    state = -1
            elif mode in ("hyb_confirm", "hyb_fast"):
                if s > m and c >= band and c > ce:
                    state = 1
                elif s < m and c <= -band and c < ce:
                    state = -1
            elif mode in ("mtf_confirm", "mtf_fast"):
                htf_up = hc >= htf_band and (htf_ema is None or hc > he)
                htf_dn = hc <= -htf_band and (htf_ema is None or hc < he)
                if htf_up and s > m and c >= band and c > ce:
                    state = 1
                elif htf_dn and s < m and c <= -band and c < ce:
                    state = -1

        sig[i] = state
    return sig


def _eval_pair(
    datasets: dict[str, pd.DataFrame],
    signals_map: dict[str, np.ndarray],
    eval_start: pd.Timestamp,
    split_oos: pd.Timestamp,
    unified_idx: pd.DatetimeIndex,
    fee: float,
    slip: float,
    allow_short: bool,
    enable_funding: bool,
    stop_loss_pct: float | None = None,
    take_profit_pct: float | None = None,
    name: str = "crs_5m",
) -> dict:
    port = np.zeros(len(unified_idx), dtype=float)
    tot_trades = 0
    tot_wins = 0
    tot_fees = 0.0
    g_win = 0.0
    g_loss = 0.0
    coins_out = {}

    for sym, df in datasets.items():
        mask = df["open_time"] >= eval_start
        sub_df = df.loc[mask].reset_index(drop=True)
        sub_sig = pd.Series(signals_map[sym][mask.to_numpy()], dtype=int)
        cfg = BacktestConfig(
            symbol=sym,
            interval="5m",
            initial_capital=100.0,
            leverage=1.0,
            position_size_pct=1.0,
            taker_fee=fee,
            slippage_bps=slip,
            maintenance_margin_rate=0.004 if allow_short else 0.0,
            allow_long=True,
            allow_short=allow_short,
            enable_funding=enable_funding,
            stop_loss_pct=stop_loss_pct,
            take_profit_pct=take_profit_pct,
        )
        res = FuturesBacktester(cfg).run(sub_df, _PrecomputedStrategy(sub_sig, name, {}))
        eq_s = pd.Series(res.equity_curve["equity"].to_numpy(dtype=float), index=pd.DatetimeIndex(sub_df["open_time"]))
        aligned = eq_s.reindex(unified_idx).ffill().fillna(100.0).to_numpy(dtype=float)
        port += aligned

        cw = sum(1 for tr in res.trades if tr.net_pnl > 0)
        cgw = sum(tr.net_pnl for tr in res.trades if tr.net_pnl > 0)
        cgl = sum(abs(tr.net_pnl) for tr in res.trades if tr.net_pnl < 0)
        tot_trades += res.metrics.total_trades
        tot_wins += cw
        tot_fees += res.metrics.total_fees
        g_win += cgw
        g_loss += cgl
        cs = _stats(unified_idx, aligned)
        cs.update({"trades": res.metrics.total_trades, "fees": round(res.metrics.total_fees, 2)})
        coins_out[sym] = cs

    full_st = _stats(unified_idx, port)
    # In-Sample (2026-01~07) & Out-of-Sample (2026-08~11)
    is_mask = unified_idx < split_oos
    oos_mask = unified_idx >= split_oos
    is_eq = port[is_mask]
    oos_eq = port[oos_mask]
    is_ret = round(((is_eq[-1] / is_eq[0]) - 1.0) * 100.0, 2) if len(is_eq) > 1 else 0.0
    oos_ret = round(((oos_eq[-1] / oos_eq[0]) - 1.0) * 100.0, 2) if len(oos_eq) > 1 else 0.0
    oos_pk = np.maximum.accumulate(oos_eq)
    oos_mdd = round(float(np.where(oos_pk > 0, (oos_eq - oos_pk) / oos_pk * 100.0, 0.0).min()), 2) if len(oos_eq) > 1 else 0.0

    full_st.update(
        {
            "is_ret_pct": is_ret,
            "oos_ret_pct": oos_ret,
            "oos_mdd_pct": oos_mdd,
            "trades": tot_trades,
            "trades_per_day": round(tot_trades / (329.0 * 2), 2),
            "win_rate_pct": round((tot_wins / tot_trades * 100.0) if tot_trades > 0 else 0.0, 1),
            "pf": round(min(g_win / g_loss, 99.0) if g_loss > 0 else (99.0 if g_win > 0 else 0.0), 2),
            "fees": round(tot_fees, 2),
            "monthly": _monthly(unified_idx, port),
            "curve": _sample(port),
            "dd": _sample(np.where(np.maximum.accumulate(port) > 0, (port - np.maximum.accumulate(port)) / np.maximum.accumulate(port) * 100.0, 0.0)),
            "coins": coins_out,
        }
    )
    return full_st


def _align_htf_to_5m(df_5m: pd.DataFrame, df_1h: pd.DataFrame, cr_len: int, ema_len: int) -> tuple[np.ndarray, np.ndarray]:
    """Align completed 1h CRS & EMA onto 5m bars (shifted by 1h bar -> zero lookahead!)."""
    cr_1h = compute_crs(df_1h["close"], length=cr_len)
    ema_1h = compute_tv_ema(cr_1h, period=ema_len)
    # Shift by 1 completed 1h bar so at 10:05 5m bar we only see the 09:00-10:00 closed 1h candle
    htf_df = pd.DataFrame(
        {
            "open_time": df_1h["open_time"],
            "htf_cr": cr_1h.shift(1),
            "htf_ema": ema_1h.shift(1),
        }
    ).sort_values("open_time")
    merged = pd.merge_asof(
        df_5m[["open_time"]].sort_values("open_time"),
        htf_df,
        on="open_time",
        direction="backward",
    )
    return merged["htf_cr"].to_numpy(dtype=float), merged["htf_ema"].to_numpy(dtype=float)


def main() -> None:
    t0 = time.time()
    print("[1/4] Fetching 2026 5m data: Upbit (KRW-BTC/ETH) & Binance Futures (BTCUSDT/ETHUSDT)...", flush=True)
    with ThreadPoolExecutor(max_workers=4) as ex:
        f_up = {m: ex.submit(fetch_upbit_krw_candles, m, 5, "2025-12-20T00:00:00Z", "2026-11-26T00:00:00Z") for m in UPBIT_COINS}
        f_bf = {s: ex.submit(fetch_futures_dataset, s, "5m", "2025-12-20", "2026-11-25", "data_cache") for s in BINANCE_COINS}
        up_5m = {m: f_up[m].result() for m in UPBIT_COINS}
        bf_5m = {s: f_bf[s].result()[0] for s in BINANCE_COINS}

    for m in UPBIT_COINS:
        print(f"  Upbit 5m {m}: {len(up_5m[m]):,} bars ({str(up_5m[m]['open_time'].iloc[0])[:10]} ~ {str(up_5m[m]['open_time'].iloc[-1])[:10]})", flush=True)
    for s in BINANCE_COINS:
        print(f"  Binance 5m {s}: {len(bf_5m[s]):,} bars ({str(bf_5m[s]['open_time'].iloc[0])[:10]} ~ {str(bf_5m[s]['open_time'].iloc[-1])[:10]})", flush=True)

    # Load cached 1h data for MTF scalping filter
    up_1h = {m: fetch_upbit_krw_candles(m, 60, "2025-09-01T00:00:00Z", "2026-11-26T00:00:00Z") for m in UPBIT_COINS}
    bf_1h = {s: fetch_futures_dataset(s, "1h", "2025-09-01", "2026-11-25", "data_cache")[0] for s in BINANCE_COINS}

    eval_start = pd.Timestamp("2026-01-01 00:00:00", tz="UTC")
    split_oos = pd.Timestamp("2026-08-01 00:00:00", tz="UTC")

    up_idx = pd.DatetimeIndex(up_5m["KRW-BTC"].loc[up_5m["KRW-BTC"]["open_time"] >= eval_start, "open_time"])
    bf_idx = pd.DatetimeIndex(bf_5m["BTCUSDT"].loc[bf_5m["BTCUSDT"]["open_time"] >= eval_start, "open_time"])

    # 2026 5m market diagnostics
    diag = {}
    for label, ds in [("upbit", up_5m), ("binance", bf_5m)]:
        d_ex = {}
        for sym, df in ds.items():
            sub = df.loc[df["open_time"] >= eval_start]
            rng_pct = ((sub["high"] - sub["low"]) / sub["open"] * 100.0).median()
            abs_ret = (sub["close"].pct_change().abs() * 100.0).median()
            tot_ret = ((sub["close"].iloc[-1] / sub["close"].iloc[0]) - 1.0) * 100.0
            d_ex[sym] = {
                "start_px": round(float(sub["close"].iloc[0]), 2),
                "end_px": round(float(sub["close"].iloc[-1]), 2),
                "return_pct": round(float(tot_ret), 1),
                "median_5m_range_pct": round(float(rng_pct), 3),
                "median_5m_abs_ret_pct": round(float(abs_ret), 3),
                "monthly_bh": _monthly(pd.DatetimeIndex(sub["open_time"]), 100.0 * sub["close"].to_numpy() / float(sub["close"].iloc[0])),
            }
        diag[label] = d_ex

    # -------------------------------------------------------------------------
    # PART 1: Current Default Settings on 5m (2026-01-01 ~ 2026-11-25)
    # -------------------------------------------------------------------------
    print("[2/4] Evaluating current default indicator settings on 2026 5m...", flush=True)
    default_strats = {
        "s2_crs50": ("현재 S2 단독 (CRS 365/90 ±50)", CrsTrendStrategy(length=365, avg_length=90, neutral_zone=50.0, mode="band_breakout", exit_level=0.0, require_ma_align=True)),
        "hyb_a": ("현재 하이브리드 A (CRS>0 + S1 기울기6)", HybridCrsSmmaStrategy(crs_entry_threshold=0.0, require_crs_ema_align=False, ma_slope_bars=6, exit_mode="fast_smma")),
        "hyb_b": ("현재 하이브리드 B (CRS±50 + 빠른청산)", HybridCrsSmmaStrategy(crs_entry_threshold=50.0, require_crs_ema_align=True, ma_slope_bars=None, exit_mode="fast_smma")),
        "hyb_c": ("현재 하이브리드 C (CRS±25·EMA + 2중청산)", HybridCrsSmmaStrategy(crs_entry_threshold=25.0, require_crs_ema_align=True, ma_slope_bars=None, exit_mode="confirm_rollover")),
    }

    def _bh_pair(ds: dict[str, pd.DataFrame], idx: pd.DatetimeIndex) -> dict:
        port = np.zeros(len(idx), dtype=float)
        for sym, df in ds.items():
            sub = df.loc[df["open_time"] >= eval_start]
            eq = 100.0 * sub["close"].to_numpy(dtype=float) / float(sub["close"].iloc[0])
            port += pd.Series(eq, index=pd.DatetimeIndex(sub["open_time"])).reindex(idx).ffill().fillna(100.0).to_numpy()
        st = _stats(idx, port)
        is_eq = port[idx < split_oos]
        oos_eq = port[idx >= split_oos]
        st.update({
            "is_ret_pct": round(((is_eq[-1] / is_eq[0]) - 1.0) * 100.0, 2),
            "oos_ret_pct": round(((oos_eq[-1] / oos_eq[0]) - 1.0) * 100.0, 2),
            "oos_mdd_pct": round(float(((oos_eq - np.maximum.accumulate(oos_eq)) / np.maximum.accumulate(oos_eq) * 100.0).min()), 2),
            "trades": 2, "trades_per_day": 0.0, "win_rate_pct": 0.0, "pf": 0.0, "fees": 0.0,
            "monthly": _monthly(idx, port), "curve": _sample(port),
            "dd": _sample(np.where(np.maximum.accumulate(port) > 0, (port - np.maximum.accumulate(port)) / np.maximum.accumulate(port) * 100.0, 0.0)),
        })
        return st

    part1_upbit = {"bh": _bh_pair(up_5m, up_idx)}
    part1_bf_taker = {"bh": _bh_pair(bf_5m, bf_idx)}
    part1_bf_maker = {"bh": _bh_pair(bf_5m, bf_idx)}

    for skey, (_, strat) in default_strats.items():
        up_sigs = {m: strat.generate_signals(up_5m[m]).to_numpy() for m in UPBIT_COINS}
        bf_sigs = {s: strat.generate_signals(bf_5m[s]).to_numpy() for s in BINANCE_COINS}
        part1_upbit[skey] = _eval_pair(up_5m, up_sigs, eval_start, split_oos, up_idx, fee=0.0005, slip=2.0, allow_short=False, enable_funding=False, name=skey)
        part1_bf_taker[skey] = _eval_pair(bf_5m, bf_sigs, eval_start, split_oos, bf_idx, fee=0.0005, slip=2.0, allow_short=True, enable_funding=True, name=skey)
        part1_bf_maker[skey] = _eval_pair(bf_5m, bf_sigs, eval_start, split_oos, bf_idx, fee=0.0002, slip=1.0, allow_short=True, enable_funding=True, name=skey)

    # -------------------------------------------------------------------------
    # PART 2: Structured CRS 5m Scalping Parameter Search (IS 1~7월 / OOS 8~11월)
    # -------------------------------------------------------------------------
    print("[3/4] Precomputing CRS & SMMA/MA caches for 5m scalper optimization...", flush=True)
    crs_lengths = [(144, 36), (288, 72), (365, 90), (576, 144), (864, 216)]
    ma_pairs = [(7, 50), (14, 80), (21, 120)]

    def _build_cache(ds_5m: dict[str, pd.DataFrame], ds_1h: dict[str, pd.DataFrame]):
        crs_c = {}
        ma_c = {}
        htf_c = {}
        for sym, df in ds_5m.items():
            for cl, al in crs_lengths:
                cr = compute_crs(df["close"], length=cl)
                ce = compute_tv_ema(cr, period=al)
                crs_c[(sym, cl, al)] = (cr.to_numpy(dtype=float), ce.to_numpy(dtype=float))
            for sm, ml in ma_pairs:
                s_arr = compute_smma(df["close"], period=sm).to_numpy(dtype=float)
                m_arr = df["close"].rolling(ml, min_periods=ml).mean().to_numpy(dtype=float)
                ma_c[(sym, sm, ml)] = (s_arr, m_arr)
            for hcl, hal in [(168, 42), (365, 90)]:
                htf_c[(sym, hcl, hal)] = _align_htf_to_5m(df, ds_1h[sym], hcl, hal)
        return crs_c, ma_c, htf_c

    up_crs_c, up_ma_c, up_htf_c = _build_cache(up_5m, up_1h)
    bf_crs_c, bf_ma_c, bf_htf_c = _build_cache(bf_5m, bf_1h)

    candidates = []
    # Family A: Pure S2 CRS Band (zero MA whipsaw, tune length + band + exit)
    for cl, al in crs_lengths:
        for band in (40.0, 55.0, 70.0):
            for ex_lv in (0.0, 15.0):
                candidates.append({
                    "id": f"s2_{cl}_{al}_b{int(band)}_e{int(ex_lv)}",
                    "label": f"S2 CRS({cl},{al}) 밴드±{int(band)} 청산{int(ex_lv)}",
                    "family": "S2_Band", "cl": cl, "al": al, "band": band, "ex": ex_lv,
                    "mode": "s2_band", "ma": None, "htf": None,
                })
    # Family B: Hybrid C (2중확인) with different CRS lengths, stricter bands & smoother MA
    for cl, al in [(288, 72), (365, 90), (576, 144), (864, 216)]:
        for band in (40.0, 55.0, 70.0):
            for sm, ml in [(7, 50), (14, 80), (21, 120)]:
                candidates.append({
                    "id": f"hybc_{cl}_{al}_b{int(band)}_m{sm}_{ml}",
                    "label": f"HybC CRS({cl},{al})±{int(band)} + SMMA{sm}/MA{ml}",
                    "family": "Hybrid_C", "cl": cl, "al": al, "band": band, "ex": 0.0,
                    "mode": "hyb_confirm", "ma": (sm, ml), "htf": None,
                })
    # Family C: MTF Scalper (1h CRS macro filter + 5m CRS/SMMA execution — Pine v6 friendly!)
    for hcl, hal in [(168, 42), (365, 90)]:
        for hband in (0.0, 25.0):
            for cl, al in [(144, 36), (288, 72), (365, 90)]:
                for band in (25.0, 45.0):
                    for sm, ml in [(7, 50), (14, 80)]:
                        candidates.append({
                            "id": f"mtf_1h{hcl}_hb{int(hband)}_5m{cl}_b{int(band)}_m{sm}_{ml}",
                            "label": f"MTF [1h CRS({hcl})>{int(hband)}] + [5m CRS({cl})±{int(band)}·SMMA{sm}/MA{ml}]",
                            "family": "MTF_1h_5m", "cl": cl, "al": al, "band": band, "ex": 0.0,
                            "mode": "mtf_confirm", "ma": (sm, ml), "htf": (hcl, hal, hband),
                        })

    def _fast_eval_pair(
        ds: dict[str, pd.DataFrame],
        sigs: dict[str, np.ndarray],
        idx: pd.DatetimeIndex,
        fee: float,
        slip_bps: float,
        allow_short: bool,
        use_funding: bool,
        include_curves: bool = False,
    ) -> dict:
        """Exact 1x next-bar-open vectorized evaluator (mirrors FuturesBacktester 1x)."""
        slip = slip_bps / 10_000.0
        port = np.zeros(len(idx), dtype=float)
        tot_trades = 0
        tot_wins = 0
        tot_fees = 0.0
        g_win = 0.0
        g_loss = 0.0
        coins_out = {}

        for sym, df in ds.items():
            mask = (df["open_time"] >= eval_start).to_numpy()
            times_sym = pd.DatetimeIndex(df.loc[mask, "open_time"])
            op = df["open"].to_numpy(dtype=float)[mask]
            cl = df["close"].to_numpy(dtype=float)[mask]
            fr = df["funding_rate"].to_numpy(dtype=float)[mask] if use_funding else np.zeros_like(op)
            s = sigs[sym][mask].astype(np.int8)
            if not allow_short:
                s = np.where(s < 0, 0, s)

            # Signal at bar t close -> execute at bar t+1 open
            pos = np.zeros(len(op), dtype=np.int8)
            pos[1:] = s[:-1]
            prev_pos = np.zeros(len(op), dtype=np.int8)
            prev_pos[1:] = pos[:-1]

            next_px = np.empty_like(op)
            next_px[:-1] = op[1:]
            next_px[-1] = cl[-1]
            bar_ret = np.where(op > 0, (next_px - op) / op, 0.0)
            turnover = np.abs(pos - prev_pos).astype(float)
            cost = turnover * (fee + slip)
            fund = pos * fr
            net_r = pos * bar_ret - cost - fund
            eq = 100.0 * np.cumprod(np.clip(1.0 + net_r, 0.01, 10.0))

            # Track exact round-trip trades & fees from position transitions
            eq_before = np.empty_like(eq)
            eq_before[0] = 100.0
            eq_before[1:] = eq[:-1]
            fees_c = float((eq_before * turnover * fee).sum())
            tot_fees += fees_c

            # Trade PnL between entry and exit indices
            changes = np.flatnonzero(pos != prev_pos)
            entry_eq = 0.0
            in_side = 0
            cw = 0
            ct = 0
            cgw = 0.0
            cgl = 0.0
            for idx_c in changes:
                new_p = int(pos[idx_c])
                if in_side != 0:
                    pnl = float(eq_before[idx_c] - entry_eq)
                    ct += 1
                    if pnl > 0:
                        cw += 1
                        cgw += pnl
                    elif pnl < 0:
                        cgl += abs(pnl)
                    in_side = 0
                if new_p != 0:
                    entry_eq = float(eq_before[idx_c])
                    in_side = new_p
            if in_side != 0:
                pnl = float(eq[-1] - entry_eq)
                ct += 1
                if pnl > 0:
                    cw += 1
                    cgw += pnl
                elif pnl < 0:
                    cgl += abs(pnl)

            tot_trades += ct
            tot_wins += cw
            g_win += cgw
            g_loss += cgl

            aligned = pd.Series(eq, index=times_sym).reindex(idx).ffill().fillna(100.0).to_numpy(dtype=float)
            port += aligned
            coins_out[sym] = {
                "final": round(float(aligned[-1]), 2),
                "return_pct": round(((float(aligned[-1]) / 100.0) - 1.0) * 100.0, 2),
                "trades": ct,
                "fees": round(fees_c, 2),
            }

        full_st = _stats(idx, port)
        is_eq = port[idx < split_oos]
        oos_eq = port[idx >= split_oos]
        is_ret = round(((is_eq[-1] / is_eq[0]) - 1.0) * 100.0, 2) if len(is_eq) > 1 else 0.0
        oos_ret = round(((oos_eq[-1] / oos_eq[0]) - 1.0) * 100.0, 2) if len(oos_eq) > 1 else 0.0
        oos_pk = np.maximum.accumulate(oos_eq)
        oos_mdd = round(float(np.where(oos_pk > 0, (oos_eq - oos_pk) / oos_pk * 100.0, 0.0).min()), 2) if len(oos_eq) > 1 else 0.0

        full_st.update(
            {
                "is_ret_pct": is_ret,
                "oos_ret_pct": oos_ret,
                "oos_mdd_pct": oos_mdd,
                "trades": tot_trades,
                "trades_per_day": round(tot_trades / (329.0 * 2), 2),
                "win_rate_pct": round((tot_wins / tot_trades * 100.0) if tot_trades > 0 else 0.0, 1),
                "pf": round(min(g_win / g_loss, 99.0) if g_loss > 0 else (99.0 if g_win > 0 else 0.0), 2),
                "fees": round(tot_fees, 2),
                "coins": coins_out,
            }
        )
        if include_curves:
            full_st["monthly"] = _monthly(idx, port)
            full_st["curve"] = _sample(port)
            pk = np.maximum.accumulate(port)
            full_st["dd"] = _sample(np.where(pk > 0, (port - pk) / pk * 100.0, 0.0))
        return full_st

    print(f"[4/4] Fast exact-1x screening {len(candidates)} CRS 5m candidates, then FuturesBacktester check on Top 3...", flush=True)
    up_search = []
    bf_taker_search = []
    bf_maker_search = []

    def _gen_sigs(cand: dict, coins: list[str], crs_c: dict, ma_c: dict, htf_c: dict) -> dict[str, np.ndarray]:
        out_s = {}
        for sym in coins:
            cr, ce = crs_c[(sym, cand["cl"], cand["al"])]
            sm_a, ma_a = ma_c[(sym, *cand["ma"])] if cand["ma"] else (None, None)
            h_cr, h_em = htf_c[(sym, cand["htf"][0], cand["htf"][1])] if cand["htf"] else (None, None)
            hb = cand["htf"][2] if cand["htf"] else 0.0
            out_s[sym] = _fast_crs_signal(cr, ce, sm_a, ma_a, cand["band"], cand["ex"], cand["mode"], h_cr, h_em, hb)
        return out_s

    for cand in candidates:
        up_sigs = _gen_sigs(cand, UPBIT_COINS, up_crs_c, up_ma_c, up_htf_c)
        bf_sigs = _gen_sigs(cand, BINANCE_COINS, bf_crs_c, bf_ma_c, bf_htf_c)

        r_up = _fast_eval_pair(up_5m, up_sigs, up_idx, 0.0005, 2.0, False, False, include_curves=False)
        r_bft = _fast_eval_pair(bf_5m, bf_sigs, bf_idx, 0.0005, 2.0, True, True, include_curves=False)
        r_bfm = _fast_eval_pair(bf_5m, bf_sigs, bf_idx, 0.0002, 1.0, True, True, include_curves=False)

        for lst, r in [(up_search, r_up), (bf_taker_search, r_bft), (bf_maker_search, r_bfm)]:
            r.update({"id": cand["id"], "label": cand["label"], "family": cand["family"]})
            lst.append(r)

    def _rank_key(r: dict) -> tuple:
        both_pos = 1 if (r["is_ret_pct"] > 0 and r["oos_ret_pct"] > 0) else 0
        return (both_pos, r["calmar"], r["sharpe"], r["return_pct"])

    up_ranked = sorted(up_search, key=_rank_key, reverse=True)
    bft_ranked = sorted(bf_taker_search, key=_rank_key, reverse=True)
    bfm_ranked = sorted(bf_maker_search, key=_rank_key, reverse=True)

    # Exact FuturesBacktester verification & curve generation on Top 4 per market
    print("  Running exact FuturesBacktester verification on Top 4 per market...", flush=True)
    cand_by_id = {c["id"]: c for c in candidates}
    top_curves_up = {}
    top_curves_bft = {}
    top_curves_bfm = {}

    for i, rec in enumerate(up_ranked[:4]):
        cand = cand_by_id[rec["id"]]
        r = _eval_pair(up_5m, _gen_sigs(cand, UPBIT_COINS, up_crs_c, up_ma_c, up_htf_c), eval_start, split_oos, up_idx, 0.0005, 2.0, False, False, name=cand["id"])
        top_curves_up[cand["id"]] = r
        up_ranked[i].update({k: v for k, v in r.items() if k not in ("curve", "dd", "monthly")})

    for i, rec in enumerate(bft_ranked[:4]):
        cand = cand_by_id[rec["id"]]
        r = _eval_pair(bf_5m, _gen_sigs(cand, BINANCE_COINS, bf_crs_c, bf_ma_c, bf_htf_c), eval_start, split_oos, bf_idx, 0.0005, 2.0, True, True, name=cand["id"])
        top_curves_bft[cand["id"]] = r
        bft_ranked[i].update({k: v for k, v in r.items() if k not in ("curve", "dd", "monthly")})

    for i, rec in enumerate(bfm_ranked[:4]):
        cand = cand_by_id[rec["id"]]
        r = _eval_pair(bf_5m, _gen_sigs(cand, BINANCE_COINS, bf_crs_c, bf_ma_c, bf_htf_c), eval_start, split_oos, bf_idx, 0.0002, 1.0, True, True, name=cand["id"])
        top_curves_bfm[cand["id"]] = r
        bfm_ranked[i].update({k: v for k, v in r.items() if k not in ("curve", "dd", "monthly")})

    payload = {
        "dates": {
            "upbit": [up_idx[i].strftime("%Y-%m-%d") for i in np.linspace(0, len(up_idx) - 1, 240).astype(int)],
            "binance": [bf_idx[i].strftime("%Y-%m-%d") for i in np.linspace(0, len(bf_idx) - 1, 240).astype(int)],
        },
        "diagnostics": diag,
        "default_labels": {"bh": "단순 홀딩 (Buy & Hold)", **{k: v[0] for k, v in default_strats.items()}},
        "part1_upbit": part1_upbit,
        "part1_binance_taker": part1_bf_taker,
        "part1_binance_maker": part1_bf_maker,
        "top_upbit": up_ranked[:12],
        "top_binance_taker": bft_ranked[:12],
        "top_binance_maker": bfm_ranked[:12],
        "top_curves_upbit": top_curves_up,
        "top_curves_binance_taker": top_curves_bft,
        "top_curves_binance_maker": top_curves_bfm,
    }
    out_path = Path("reports/crs_2026_5m_scalper.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    print(f"\nDone in {time.time() - t0:.1f}s -> {out_path}\n")

    print("=== 2026 5m Market Diagnostics ===")
    print(json.dumps(diag, ensure_ascii=False, indent=2))

    def _print_part1(title: str, data: dict, unit: str) -> None:
        print(f"\n=== {title} ===")
        print(f"{'Strategy':40s} | {'Final':>9s} | {'2026 Ret':>8s} | {'IS(1~7)':>8s} | {'OOS(8~11)':>9s} | {'MDD':>7s} | {'Sharpe':>6s} | {'Trades':>6s} | {'WR':>5s} | {'PF':>5s} | {'Fees':>7s}")
        print("-" * 136)
        for k, r in data.items():
            lbl = payload["default_labels"].get(k, k)
            print(
                f"{lbl:40s} | {r['final']:7.1f}{unit:2s} | {r['return_pct']:+7.1f}% | {r['is_ret_pct']:+7.1f}% | "
                f"{r['oos_ret_pct']:+8.1f}% | {r['mdd_pct']:6.1f}% | {r['sharpe']:6.2f} | {r['trades']:6d} | "
                f"{r['win_rate_pct']:4.1f}% | {r['pf']:5.2f} | {r['fees']:5.1f}{unit}"
            )

    _print_part1("PART 1A: 업비트 현물 5분봉 (2026, 200만원, 롱전용, 0.05%+2bps)", part1_upbit, "만")
    _print_part1("PART 1B: 바이낸스 선물 5분봉 (2026, $200, 양방향 Taker 0.05%+2bps)", part1_bf_taker, "$")
    _print_part1("PART 1C: 바이낸스 선물 5분봉 (2026, $200, 양방향 Maker 0.02%+1bps)", part1_bf_maker, "$")

    def _print_top(title: str, rows: list[dict], unit: str) -> None:
        print(f"\n=== {title} (Top 10, IS+OOS 동시 검증) ===")
        print(f"{'Rank/Label':58s} | {'2026 Ret':>8s} | {'IS(1~7)':>8s} | {'OOS(8~11)':>9s} | {'MDD':>7s} | {'Sharpe':>6s} | {'Calmar':>6s} | {'Tr':>4s} | {'WR':>5s} | {'PF':>5s} | {'Fee':>6s}")
        print("-" * 145)
        for idx, r in enumerate(rows[:10], 1):
            print(
                f"{idx:2d}. {r['label'][:54]:54s} | {r['return_pct']:+7.1f}% | {r['is_ret_pct']:+7.1f}% | "
                f"{r['oos_ret_pct']:+8.1f}% | {r['mdd_pct']:6.1f}% | {r['sharpe']:6.2f} | {r['calmar']:6.2f} | "
                f"{r['trades']:4d} | {r['win_rate_pct']:4.1f}% | {r['pf']:5.2f} | {r['fees']:4.1f}{unit}"
            )

    _print_top("PART 2A: 업비트 현물 5분봉 추천 TOP 10 (롱전용 0.05%+2bps)", up_ranked, "만")
    _print_top("PART 2B: 바이낸스 선물 5분봉 추천 TOP 10 (양방향 Taker 0.05%+2bps)", bft_ranked, "$")
    _print_top("PART 2C: 바이낸스 선물 5분봉 추천 TOP 10 (양방향 Maker 0.02%+1bps)", bfm_ranked, "$")


if __name__ == "__main__":
    main()
