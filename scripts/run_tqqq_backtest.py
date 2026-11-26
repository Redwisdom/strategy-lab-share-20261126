"""US NASDAQ 3x ETF (TQQQ) Hybrid Strategy Backtest (2015-01-02 ~ 2026-11-25).

Fetches official split & dividend-adjusted daily OHLCV from Yahoo Finance v8 API,
and simulates 1,000,000 KRW (100만원 환산, USD 수익률 100% 동일) with 100% seed allocation
(Long-Only spot ETF, realistic US ETF cost: 0.07% per side + 2 bps slippage, 0% funding)
over the exact same 11.9-year window as Wooriro (046970.KQ).
"""

from __future__ import annotations

import json
import math
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from binance_lab.engine.models import BacktestConfig
from binance_lab.engine.simulator import FuturesBacktester
from binance_lab.strategies.crs_trend import CrsTrendStrategy, compute_crs, compute_tv_ema
from binance_lab.strategies.hybrid_crs_smma import HybridCrsSmmaStrategy
from binance_lab.strategies.smma_ma_cross import SmmaMaCrossStrategy


def fetch_yahoo_daily(symbol: str = "TQQQ", start_ymd: str = "2012-06-01", end_ymd: str = "2026-11-25") -> pd.DataFrame:
    cache_path = Path("data_cache/us_etf") / f"{symbol}_daily_{start_ymd}_{end_ymd}.csv"
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    if cache_path.exists():
        df = pd.read_csv(cache_path)
        df["open_time"] = pd.to_datetime(df["open_time"], utc=True)
        return df

    d1 = datetime.strptime(start_ymd, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    d2 = datetime.strptime(end_ymd, "%Y-%m-%d").replace(hour=23, minute=59, second=59, tzinfo=timezone.utc)
    url = (
        f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?"
        f"period1={int(d1.timestamp())}&period2={int(d2.timestamp())}&interval=1d&events=div%2Csplits"
    )
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        payload = json.loads(resp.read().decode("utf-8"))

    res = payload["chart"]["result"][0]
    ts = res["timestamp"]
    q = res["indicators"]["quote"][0]
    adj = res["indicators"]["adjclose"][0]["adjclose"]

    rows = []
    for i, t in enumerate(ts):
        o, h, l, c, v, ac = q["open"][i], q["high"][i], q["low"][i], q["close"][i], q["volume"][i], adj[i]
        if None in (o, h, l, c, ac) or c <= 0 or ac <= 0:
            continue
        ratio = ac / c  # Total-return adjustment (splits + dividends)
        dt_str = datetime.fromtimestamp(t, tz=timezone.utc).strftime("%Y-%m-%d")
        if dt_str > end_ymd:
            continue
        rows.append(
            {
                "open_time": pd.Timestamp(dt_str, tz="UTC"),
                "open": float(o * ratio),
                "high": float(h * ratio),
                "low": float(l * ratio),
                "close": float(ac),
                "volume": float(v or 0.0),
                "funding_rate": 0.0,
            }
        )

    df = pd.DataFrame(rows).drop_duplicates(subset=["open_time"]).sort_values("open_time").reset_index(drop=True)
    df.to_csv(cache_path, index=False)
    print(f"Fetched Yahoo {symbol}: {len(df)} trading days ({str(df['open_time'].iloc[0])[:10]} ~ {str(df['open_time'].iloc[-1])[:10]})")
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
    df = fetch_yahoo_daily("TQQQ", "2012-06-01", "2026-11-25")
    eval_start = "2015-01-01"
    eval_ts = pd.Timestamp(eval_start, tz="UTC")

    cr365 = compute_crs(df["close"], length=365)
    ma90 = compute_tv_ema(cr365, period=90)
    eval_mask = df["open_time"] >= eval_ts
    first_idx = int(np.flatnonzero(eval_mask.to_numpy())[0])
    assert not pd.isna(cr365.iloc[first_idx]) and not pd.isna(ma90.iloc[first_idx]), "Warmup incomplete!"

    eval_df = df.loc[eval_mask].reset_index(drop=True)
    times = pd.DatetimeIndex(eval_df["open_time"])
    closes = eval_df["close"].to_numpy(dtype=float)

    initial_capital = 1_000_000.0  # 100만원 기준 (USD 수익률과 100% 동일, 환율 변동 제외)
    bh_eq = initial_capital * (closes / closes[0])
    bh_stats = _stats(times, bh_eq)
    bh_yearly = _yearly(times, bh_eq)

    # US ETF realistic cost: 0.07% per side (Korean broker standard online US fee) + 2 bps slippage
    cfg_100 = BacktestConfig(
        symbol="TQQQ",
        interval="1d",
        initial_capital=initial_capital,
        leverage=1.0,
        position_size_pct=1.00,
        taker_fee=0.0007,
        maker_fee=0.0007,
        use_maker=False,
        slippage_bps=2.0,
        maintenance_margin_rate=0.0,
        enable_funding=False,
        allow_long=True,
        allow_short=False,
    )

    strategies = {
        "s1_slope6": ("S1 단독 (SMMA7/MA50 기울기6일)", SmmaMaCrossStrategy(smma_period=7, ma_period=50, ma_slope_bars=6)),
        "s2_crs365": ("S2 단독 (CRS 365/90 밴드 ±50)", CrsTrendStrategy(length=365, avg_length=90, neutral_zone=50.0, mode="band_breakout", exit_level=0.0, require_ma_align=True)),
        "hyb_a_365": ("하이브리드 A (CRS365>0 + S1 실행)", HybridCrsSmmaStrategy(crs_length=365, crs_avg_length=90, smma_period=7, ma_period=50, crs_entry_threshold=0.0, require_crs_ema_align=False, ma_slope_bars=6, exit_mode="fast_smma")),
        "hyb_b_365": ("하이브리드 B (CRS365±50 + S1 빠른청산)", HybridCrsSmmaStrategy(crs_length=365, crs_avg_length=90, smma_period=7, ma_period=50, crs_entry_threshold=50.0, require_crs_ema_align=True, ma_slope_bars=None, exit_mode="fast_smma")),
        "hyb_c_365": ("하이브리드 C (CRS365±25·EMA + 2중청산)", HybridCrsSmmaStrategy(crs_length=365, crs_avg_length=90, smma_period=7, ma_period=50, crs_entry_threshold=25.0, require_crs_ema_align=True, ma_slope_bars=None, exit_mode="confirm_rollover")),
        "hyb_a_60": ("하이브리드 A-일봉환산 (CRS60>0 + S1)", HybridCrsSmmaStrategy(crs_length=60, crs_avg_length=15, smma_period=7, ma_period=50, crs_entry_threshold=0.0, require_crs_ema_align=False, ma_slope_bars=6, exit_mode="fast_smma")),
        "hyb_c_60": ("하이브리드 C-일봉환산 (CRS60±25 + 2중청산)", HybridCrsSmmaStrategy(crs_length=60, crs_avg_length=15, smma_period=7, ma_period=50, crs_entry_threshold=25.0, require_crs_ema_align=True, ma_slope_bars=None, exit_mode="confirm_rollover")),
    }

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
                    "entry_px": round(t.entry_price, 2),
                    "exit_px": round(t.exit_price, 2),
                    "ret_pct": round(t.return_on_margin_pct, 1),
                    "pnl_man": round(t.net_pnl / 10_000.0, 1),
                }
                for t in res.trades
            ],
        }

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
            "symbol": "TQQQ",
            "name": "ProShares UltraPro QQQ (나스닥100 3배 ETF)",
            "market": "US NASDAQ ETF",
            "eval_start": str(times[0])[:10],
            "eval_end": str(times[-1])[:10],
            "trading_days": len(times),
            "years": round((times[-1] - times[0]).total_seconds() / (86400.0 * 365.25), 2),
            "start_price_usd": round(float(closes[0]), 2),
            "end_price_usd": round(float(closes[-1]), 2),
            "min_price_usd": round(float(eval_df["low"].min()), 2),
            "max_price_usd": round(float(eval_df["high"].max()), 2),
            "max_price_date": str(eval_df.loc[eval_df["high"].idxmax(), "open_time"])[:10],
            "min_price_date": str(eval_df.loc[eval_df["low"].idxmin(), "open_time"])[:10],
            "initial_capital_krw": initial_capital,
            "position_size_pct": 1.00,
            "cost_note": "편도 0.07%(국내 증권사 미국주식 온라인 표준 수수료) + 슬리피지 2bps, 액면분할·배당 수정주가(Total Return) 기준 (환율 변동 미반영)",
        },
        "dates": [times[i].strftime("%Y-%m-%d") for i in sample_idx],
        "price_series": [round(float(closes[i]), 2) for i in sample_idx],
        "bh": {
            "label": "단순 홀딩 (Buy & Hold)",
            **bh_stats,
            "yearly": bh_yearly,
            "curve_man": [round(float(bh_eq[i]) / 10_000.0, 2) for i in sample_idx],
        },
        "strategies": results,
    }

    out_path = Path("reports/tqqq_results.json")
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nSaved {out_path}")
    print(f"\n=== TQQQ (NASDAQ 3x ETF) {times[0].strftime('%Y-%m-%d')} ~ {times[-1].strftime('%Y-%m-%d')} ({payload['meta']['years']}년, 100만원 · 시드 100%) ===")
    print(f"수정주가($): 시작 ${closes[0]:.2f} -> 종료 ${closes[-1]:.2f} | 저점 ${payload['meta']['min_price_usd']:.2f}({payload['meta']['min_price_date']}) | 고점 ${payload['meta']['max_price_usd']:.2f}({payload['meta']['max_price_date']})")
    print("-" * 118)
    print(f"{'전략':38s} | {'최종자산':>9} | {'누적수익률':>9} | {'CAGR':>7} | {'MDD':>7} | {'Sharpe':>6} | {'Calmar':>6} | {'거래':>4} | {'승률':>5} | {'PF':>5}")
    print("-" * 118)
    print(f"{'단순 홀딩 (Buy & Hold)':38s} | {bh_stats['final_man']:>7.1f}만 | {bh_stats['return_pct']:>+8.1f}% | {bh_stats['cagr_pct']:>+6.1f}% | {bh_stats['mdd_pct']:>6.1f}% | {bh_stats['sharpe']:>6.2f} | {bh_stats['calmar']:>6.2f} | {'1':>4} | {'-':>5} | {'-':>5}")
    for sk, r in results.items():
        print(
            f"{r['label']:38s} | {r['final_man']:>7.1f}만 | {r['return_pct']:>+8.1f}% | {r['cagr_pct']:>+6.1f}% | {r['mdd_pct']:>6.1f}% "
            f"| {r['sharpe']:>6.2f} | {r['calmar']:>6.2f} | {r['trades']:>4d} | {r['win_rate_pct']:>4.1f}% | {r['pf']:>5.2f}"
        )

    print("\n=== 연도별 수익률 비교 (2015 ~ 2026) ===")
    yrs = sorted(bh_yearly.keys())
    print("연도  :", " ".join(f"{y:>6s}" for y in yrs))
    for name, yd in [
        ("B&H  ", bh_yearly),
        ("S1   ", results["s1_slope6"]["yearly"]),
        ("S2   ", results["s2_crs365"]["yearly"]),
        ("HybA ", results["hyb_a_365"]["yearly"]),
        ("HybB ", results["hyb_b_365"]["yearly"]),
        ("HybC ", results["hyb_c_365"]["yearly"]),
        ("HybA6", results["hyb_a_60"]["yearly"]),
        ("HybC6", results["hyb_c_60"]["yearly"]),
    ]:
        print(f"{name} :", " ".join(f"{yd.get(y, 0):>+5.0f}%" for y in yrs))


if __name__ == "__main__":
    main()
