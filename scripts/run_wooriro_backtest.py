"""KRX KOSDAQ Wooriro (046970, 우리로) Hybrid Strategy Backtest (2015-01-01 ~ 2026-11-25).

Fetches official KRX adjusted daily OHLCV via Naver Finance API (`siseJson.naver`),
cleans trading-halt days (`open == 0`), and simulates 1,000,000 KRW (100만원) with
100% seed allocation (Long-Only spot, KRX realistic cost: 0.12% per side covering
brokerage + KOSDAQ transaction tax + 5 bps slippage, 0% funding) across:
  - Buy & Hold
  - Strategy 01: SMMA(7) x MA(50) + MA50 slope(6)
  - Strategy 02: CRS(365, 90) Band ±50
  - Strategy 03 Hybrids A / B / C & 50:50 Ensemble D
  - Reference: Daily-scaled CRS(60, 15) Hybrids (matching 4h x 365 ≈ 61 calendar days)
"""

from __future__ import annotations

import ast
import json
import math
import urllib.request
from pathlib import Path

import numpy as np
import pandas as pd

from binance_lab.engine.models import BacktestConfig
from binance_lab.engine.simulator import FuturesBacktester
from binance_lab.strategies.crs_trend import CrsTrendStrategy, compute_crs, compute_tv_ema
from binance_lab.strategies.hybrid_crs_smma import HybridCrsSmmaStrategy
from binance_lab.strategies.smma_ma_cross import SmmaMaCrossStrategy


def fetch_krx_daily(symbol: str = "046970", start_ymd: str = "20121101", end_ymd: str = "20261125") -> pd.DataFrame:
    cache_path = Path("data_cache/krx") / f"{symbol}_daily_{start_ymd}_{end_ymd}.csv"
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    if cache_path.exists():
        df = pd.read_csv(cache_path)
        df["open_time"] = pd.to_datetime(df["open_time"], utc=True)
        return df

    url = (
        f"https://api.finance.naver.com/siseJson.naver?"
        f"symbol={symbol}&requestType=1&startTime={start_ymd}&endTime={end_ymd}&timeframe=day"
    )
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        raw = resp.read().decode("utf-8").strip()
    parsed = ast.literal_eval(raw)
    rows = []
    halt_days = 0
    for item in parsed[1:]:
        dt_str = str(item[0]).strip()
        o, h, l, c, v = float(item[1]), float(item[2]), float(item[3]), float(item[4]), float(item[5])
        if c <= 0:
            continue
        if o <= 0 or h <= 0 or l <= 0:
            # Trading halt day on KRX: keep close price without artificial 0 open
            o = h = l = c
            halt_days += 1
        rows.append(
            {
                "open_time": pd.Timestamp(f"{dt_str[:4]}-{dt_str[4:6]}-{dt_str[6:8]}", tz="UTC"),
                "open": o,
                "high": h,
                "low": l,
                "close": c,
                "volume": v,
                "funding_rate": 0.0,
            }
        )
    df = pd.DataFrame(rows).drop_duplicates(subset=["open_time"]).sort_values("open_time").reset_index(drop=True)
    df.to_csv(cache_path, index=False)
    print(f"Fetched KRX {symbol}: {len(df)} trading days ({str(df['open_time'].iloc[0])[:10]} ~ {str(df['open_time'].iloc[-1])[:10]}), halt_days_fixed={halt_days}")
    return df


def _stats(times: pd.DatetimeIndex, eq: np.ndarray) -> dict[str, float]:
    init_v = float(eq[0])
    final_v = float(eq[-1])
    ret = ((final_v / init_v) - 1.0) * 100.0
    peaks = np.maximum.accumulate(eq)
    dd = np.where(peaks > 0, (eq - peaks) / peaks * 100.0, 0.0)
    mdd = float(dd.min())
    days = max(1.0, (times[-1] - times[0]).total_seconds() / 86400.0)
    cagr = (math.exp(max(-50.0, min(15.0, (365.25 / days) * math.log(max(1e-9, final_v / init_v))))) - 1.0) * 100.0
    d_ret = pd.Series(eq, index=times).pct_change().dropna()
    sharpe = float((d_ret.mean() / d_ret.std(ddof=1)) * math.sqrt(252.0)) if len(d_ret) > 1 and float(d_ret.std(ddof=1)) > 0 else 0.0
    calmar = (cagr / abs(mdd)) if mdd < -1e-9 else 0.0
    return {
        "final_krw": round(final_v, 0),
        "final_man": round(final_v / 10_000.0, 1),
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


def main() -> None:
    df = fetch_krx_daily("046970", "20121101", "20261125")
    eval_start = "2015-01-01"
    eval_ts = pd.Timestamp(eval_start, tz="UTC")

    # Verify CRS(365, 90) warmup before 2015-01-01
    cr365 = compute_crs(df["close"], length=365)
    ma90 = compute_tv_ema(cr365, period=90)
    eval_mask = df["open_time"] >= eval_ts
    first_idx = int(np.flatnonzero(eval_mask.to_numpy())[0])
    assert not pd.isna(cr365.iloc[first_idx]) and not pd.isna(ma90.iloc[first_idx]), "Warmup incomplete!"

    eval_df = df.loc[eval_mask].reset_index(drop=True)
    times = pd.DatetimeIndex(eval_df["open_time"])
    closes = eval_df["close"].to_numpy(dtype=float)

    initial_capital = 1_000_000.0
    bh_eq = initial_capital * (closes / closes[0])
    bh_stats = _stats(times, bh_eq)
    bh_yearly = _yearly(times, bh_eq)

    # KRX KOSDAQ realistic spot cost: 0.12% per side (0.24% round-trip covers brokerage 0.015%x2 + KOSDAQ tax ~0.21%) + 5 bps slippage
    cfg_100 = BacktestConfig(
        symbol="046970.KQ",
        interval="1d",
        initial_capital=initial_capital,
        leverage=1.0,
        position_size_pct=1.00,
        taker_fee=0.0012,
        maker_fee=0.0012,
        use_maker=False,
        slippage_bps=5.0,
        maintenance_margin_rate=0.0,
        enable_funding=False,
        allow_long=True,
        allow_short=False,
    )

    strategies = {
        # Exact original parameter set (365/90 + SMMA7/MA50)
        "s1_slope6": ("S1 단독 (SMMA7/MA50 기울기6일)", SmmaMaCrossStrategy(smma_period=7, ma_period=50, ma_slope_bars=6)),
        "s2_crs365": ("S2 단독 (CRS 365/90 밴드 ±50)", CrsTrendStrategy(length=365, avg_length=90, neutral_zone=50.0, mode="band_breakout", exit_level=0.0, require_ma_align=True)),
        "hyb_a_365": ("하이브리드 A (CRS365>0 + S1 실행)", HybridCrsSmmaStrategy(crs_length=365, crs_avg_length=90, smma_period=7, ma_period=50, crs_entry_threshold=0.0, require_crs_ema_align=False, ma_slope_bars=6, exit_mode="fast_smma")),
        "hyb_b_365": ("하이브리드 B (CRS365±50 + S1 빠른청산)", HybridCrsSmmaStrategy(crs_length=365, crs_avg_length=90, smma_period=7, ma_period=50, crs_entry_threshold=50.0, require_crs_ema_align=True, ma_slope_bars=None, exit_mode="fast_smma")),
        "hyb_c_365": ("하이브리드 C (CRS365±25·EMA + 2중청산)", HybridCrsSmmaStrategy(crs_length=365, crs_avg_length=90, smma_period=7, ma_period=50, crs_entry_threshold=25.0, require_crs_ema_align=True, ma_slope_bars=None, exit_mode="confirm_rollover")),
        # Calendar-matched daily CRS (60 trading days ≈ 3 months, comparable to 4h x 365 ≈ 61 days)
        "hyb_a_60": ("하이브리드 A-일봉환산 (CRS60>0 + S1)", HybridCrsSmmaStrategy(crs_length=60, crs_avg_length=15, smma_period=7, ma_period=50, crs_entry_threshold=0.0, require_crs_ema_align=False, ma_slope_bars=6, exit_mode="fast_smma")),
        "hyb_c_60": ("하이브리드 C-일봉환산 (CRS60±25 + 2중청산)", HybridCrsSmmaStrategy(crs_length=60, crs_avg_length=15, smma_period=7, ma_period=50, crs_entry_threshold=25.0, require_crs_ema_align=True, ma_slope_bars=None, exit_mode="confirm_rollover")),
    }

    # Sample ~320 points for compact chart curves
    sample_idx = np.linspace(0, len(times) - 1, 320).astype(int)
    if sample_idx[-1] != len(times) - 1:
        sample_idx = np.append(sample_idx, len(times) - 1)

    results: dict[str, object] = {}
    eq_map: dict[str, np.ndarray] = {}

    for sk, (label, strat) in strategies.items():
        res = FuturesBacktester(cfg_100).run(df, strat, eval_start=eval_start)
        eq = res.equity_curve["equity"].to_numpy(dtype=float)
        eq_map[sk] = eq
        st = _stats(times, eq)
        pf = 999.0 if math.isinf(res.metrics.profit_factor) else round(float(res.metrics.profit_factor), 2)
        results[sk] = {
            "label": label,
            **st,
            "trades": res.metrics.total_trades,
            "win_rate_pct": round(res.metrics.win_rate_pct, 1),
            "pf": pf,
            "fees_man": round(res.metrics.total_fees / 10_000.0, 2),
            "exposure_pct": round(res.metrics.exposure_pct, 1),
            "yearly": _yearly(times, eq),
            "curve_man": [round(float(eq[i]) / 10_000.0, 2) for i in sample_idx],
            "trades_log": [
                {
                    "entry": str(t.entry_time)[:10],
                    "exit": str(t.exit_time)[:10],
                    "entry_px": round(t.entry_price, 0),
                    "exit_px": round(t.exit_price, 0),
                    "ret_pct": round(t.return_on_margin_pct, 1),
                    "pnl_man": round(t.net_pnl / 10_000.0, 1),
                }
                for t in res.trades
            ],
        }

    # 50:50 Ensemble (S1 + S2)
    ens_eq = 0.5 * eq_map["s1_slope6"] + 0.5 * eq_map["s2_crs365"]
    results["ens_50_50"] = {
        "label": "앙상블 D (50:50 시드분산: S1 + S2)",
        **_stats(times, ens_eq),
        "trades": int((results["s1_slope6"]["trades"] + results["s2_crs365"]["trades"]) / 2),
        "win_rate_pct": round((results["s1_slope6"]["win_rate_pct"] + results["s2_crs365"]["win_rate_pct"]) / 2, 1),
        "pf": round((results["s1_slope6"]["pf"] + results["s2_crs365"]["pf"]) / 2, 2),
        "fees_man": round(0.5 * (results["s1_slope6"]["fees_man"] + results["s2_crs365"]["fees_man"]), 2),
        "exposure_pct": round(0.5 * (results["s1_slope6"]["exposure_pct"] + results["s2_crs365"]["exposure_pct"]), 1),
        "yearly": _yearly(times, ens_eq),
        "curve_man": [round(float(ens_eq[i]) / 10_000.0, 2) for i in sample_idx],
    }

    payload = {
        "meta": {
            "symbol": "046970.KQ",
            "name": "주식회사 우리로 (Wooriro)",
            "market": "KRX 코스닥 (KOSDAQ)",
            "ipo_date": str(df["open_time"].iloc[0])[:10],
            "eval_start": str(times[0])[:10],
            "eval_end": str(times[-1])[:10],
            "trading_days": len(times),
            "years": round((times[-1] - times[0]).total_seconds() / (86400.0 * 365.25), 2),
            "start_price": round(float(closes[0]), 0),
            "end_price": round(float(closes[-1]), 0),
            "min_price": round(float(eval_df["low"].min()), 0),
            "max_price": round(float(eval_df["high"].max()), 0),
            "max_price_date": str(eval_df.loc[eval_df["high"].idxmax(), "open_time"])[:10],
            "min_price_date": str(eval_df.loc[eval_df["low"].idxmin(), "open_time"])[:10],
            "initial_capital_krw": initial_capital,
            "position_size_pct": 1.00,
            "cost_note": "편도 0.12%(왕복 0.24%: 증권사 수수료 + 코스닥 증권거래세 반영) + 슬리피지 5bps, 수정주가 기준",
        },
        "dates": [times[i].strftime("%Y-%m-%d") for i in sample_idx],
        "price_series": [round(float(closes[i]), 0) for i in sample_idx],
        "bh": {
            "label": "단순 홀딩 (Buy & Hold)",
            **bh_stats,
            "yearly": bh_yearly,
            "curve_man": [round(float(bh_eq[i]) / 10_000.0, 2) for i in sample_idx],
        },
        "strategies": results,
    }

    out_path = Path("reports/wooriro_046970_results.json")
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nSaved {out_path}")
    print(f"\n=== 우리로 (046970.KQ) {times[0].strftime('%Y-%m-%d')} ~ {times[-1].strftime('%Y-%m-%d')} ({payload['meta']['years']}년, 100만원 · 시드 100%) ===")
    print(f"주가(수정): 시작 {closes[0]:,.0f}원 -> 종료 {closes[-1]:,.0f}원 | 저점 {payload['meta']['min_price']:,.0f}원({payload['meta']['min_price_date']}) | 고점 {payload['meta']['max_price']:,.0f}원({payload['meta']['max_price_date']})")
    print("-" * 115)
    print(f"{'전략':38s} | {'최종자산':>9} | {'누적수익률':>9} | {'CAGR':>7} | {'MDD':>7} | {'Sharpe':>6} | {'Calmar':>6} | {'거래':>4} | {'승률':>5} | {'PF':>5}")
    print("-" * 115)
    print(f"{'단순 홀딩 (Buy & Hold)':38s} | {bh_stats['final_man']:>7.1f}만 | {bh_stats['return_pct']:>+8.1f}% | {bh_stats['cagr_pct']:>+6.1f}% | {bh_stats['mdd_pct']:>6.1f}% | {bh_stats['sharpe']:>6.2f} | {bh_stats['calmar']:>6.2f} | {'1':>4} | {'-':>5} | {'-':>5}")
    for sk, r in results.items():
        print(
            f"{r['label']:38s} | {r['final_man']:>7.1f}만 | {r['return_pct']:>+8.1f}% | {r['cagr_pct']:>+6.1f}% | {r['mdd_pct']:>6.1f}% "
            f"| {r['sharpe']:>6.2f} | {r['calmar']:>6.2f} | {r['trades']:>4d} | {r['win_rate_pct']:>4.1f}% | {r['pf']:>5.2f}"
        )

    print("\n=== 연도별 수익률 비교 (B&H vs Hyb A vs Hyb C vs Hyb A-60 vs S1) ===")
    yrs = sorted(bh_yearly.keys())
    print("연도  :", " ".join(f"{y:>6s}" for y in yrs))
    for name, yd in [
        ("B&H  ", bh_yearly),
        ("S1   ", results["s1_slope6"]["yearly"]),
        ("S2   ", results["s2_crs365"]["yearly"]),
        ("HybA ", results["hyb_a_365"]["yearly"]),
        ("HybC ", results["hyb_c_365"]["yearly"]),
        ("HybA6", results["hyb_a_60"]["yearly"]),
        ("HybC6", results["hyb_c_60"]["yearly"]),
    ]:
        print(f"{name} :", " ".join(f"{yd.get(y, 0):>+5.0f}%" for y in yrs))


if __name__ == "__main__":
    main()
