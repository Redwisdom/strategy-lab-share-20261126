"""Bithumb KRW Spot backtest (100% full spot allocation primary + 50% reference)
comparing Strategy 01, Strategy 02, and Strategy 03 (S1+S2 Hybrids & Ensemble)
across three clean unified windows:
  1. 2017-07-01 ~ 2026-11-26 (9.40y): KRW-BTC & KRW-ETH (Bithumb pre-2017 history!)
  2. 2018-01-01 ~ 2026-11-26 (8.90y): 5 Bithumb 2017-launch majors (BTC, ETH, XRP, ETC, BCH)
  3. 2021-01-01 ~ 2026-11-26 (5.90y): 20 major Bithumb KRW coins (same window as Binance Top-20)

Bithumb KRW Spot realistic assumptions:
  - Standard coupon fee 0.04% (taker=maker=0.0004), slippage 2 bps
  - Long-only spot (allow_short=False, leverage=1x, MMR=0%, funding=0%)
  - Initial capital: 1,000,000 KRW (100만원) per coin
"""

from __future__ import annotations

import json
import math
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import numpy as np
import pandas as pd

from binance_lab.data.bithumb import fetch_bithumb_krw_candles
from binance_lab.engine.models import BacktestConfig
from binance_lab.engine.simulator import FuturesBacktester
from binance_lab.strategies.crs_trend import CrsTrendStrategy, compute_crs, compute_tv_ema
from binance_lab.strategies.hybrid_crs_smma import HybridCrsSmmaStrategy
from binance_lab.strategies.smma_ma_cross import SmmaMaCrossStrategy

# (market, korean_name, fetch_start_utc)
BITHUMB_20_UNIVERSE: list[tuple[str, str, str]] = [
    ("KRW-BTC",   "비트코인",       "2017-03-01T00:00:00Z"),
    ("KRW-ETH",   "이더리움",       "2017-03-01T00:00:00Z"),
    ("KRW-XRP",   "엑스알피(리플)", "2017-06-01T00:00:00Z"),
    ("KRW-ETC",   "이더리움클래식", "2017-06-01T00:00:00Z"),
    ("KRW-BCH",   "비트코인캐시",   "2017-08-01T00:00:00Z"),
    ("KRW-ADA",   "에이다",         "2020-10-01T00:00:00Z"),
    ("KRW-TRX",   "트론",           "2020-10-01T00:00:00Z"),
    ("KRW-LINK",  "체인링크",       "2020-10-01T00:00:00Z"),
    ("KRW-XLM",   "스텔라루멘",     "2020-10-01T00:00:00Z"),
    ("KRW-DOT",   "폴카닷",         "2020-10-01T00:00:00Z"),
    ("KRW-UNI",   "유니스왑",       "2020-10-01T00:00:00Z"),
    ("KRW-VET",   "비체인",         "2020-10-01T00:00:00Z"),
    ("KRW-THETA", "쎄타토큰",       "2020-10-01T00:00:00Z"),
    ("KRW-ALGO",  "알고랜드",       "2020-10-01T00:00:00Z"),
    ("KRW-QTUM",  "퀀텀",           "2020-10-01T00:00:00Z"),
    ("KRW-BAT",   "베이직어텐션",   "2020-10-01T00:00:00Z"),
    ("KRW-ZRX",   "제로엑스",       "2020-10-01T00:00:00Z"),
    ("KRW-ENJ",   "엔진코인",       "2020-10-01T00:00:00Z"),
    ("KRW-WAVES", "웨이브",         "2020-10-01T00:00:00Z"),
    ("KRW-A",     "볼타(구EOS)",    "2020-10-01T00:00:00Z"),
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


def _run_window(
    datasets: dict[str, pd.DataFrame],
    markets: list[str],
    eval_start: str,
    strategies: dict[str, tuple[str, object]],
    size_pct: float = 1.00,
    initial_capital_krw: float = 1_000_000.0,
) -> dict[str, object]:
    eval_ts = pd.Timestamp(eval_start, tz="UTC")
    btc_eval = datasets["KRW-BTC"][datasets["KRW-BTC"]["open_time"] >= eval_ts]
    idx = pd.DatetimeIndex(btc_eval["open_time"])

    # Verify CRS(365, 90) warmup for every market in this window
    bh_mat = []
    bh_rets = []
    bh_coins: dict[str, dict[str, float]] = {}
    for m in markets:
        df = datasets[m]
        cr = compute_crs(df["close"], length=365)
        ma = compute_tv_ema(cr, period=90)
        emask = df["open_time"] >= eval_ts
        fidx = int(np.flatnonzero(emask.to_numpy())[0])
        if pd.isna(cr.iloc[fidx]) or pd.isna(ma.iloc[fidx]):
            raise RuntimeError(f"Bithumb {m} not warmed up by {eval_start}! first={df['open_time'].iloc[0]}")
        cl = df.set_index("open_time")["close"].reindex(idx).ffill().bfill().to_numpy(dtype=float)
        eq = initial_capital_krw * (cl / cl[0])
        bh_mat.append(eq)
        st = _curve_stats(idx, eq)
        bh_rets.append(st["return_pct"])
        bh_coins[m] = st

    bh_port = np.sum(bh_mat, axis=0)
    out: dict[str, object] = {
        "eval_start": str(idx[0])[:16],
        "eval_end": str(idx[-1])[:16],
        "years": round((idx[-1] - idx[0]).total_seconds() / (86400.0 * 365.25), 2),
        "coin_count": len(markets),
        "initial_total_man": round(initial_capital_krw * len(markets) / 10_000.0, 1),
        "bh": {
            **_curve_stats(idx, bh_port),
            "profitable": sum(1 for r in bh_rets if r > 0),
            "median_ret": round(float(np.median(bh_rets)), 1),
            "yearly": _yearly(idx, bh_port),
            "coins": bh_coins,
        },
        "strategies": {},
    }

    port_curves: dict[str, np.ndarray] = {}
    coin_curves: dict[str, dict[str, np.ndarray]] = {}

    for sk, (_, strat) in strategies.items():
        eq_mat = []
        rets = []
        beat_bh = 0
        trades_sum = 0
        fees_sum = 0.0
        coin_detail: dict[str, dict[str, object]] = {}
        coin_curves[sk] = {}

        for i_m, m in enumerate(markets):
            cfg = BacktestConfig(
                symbol=m, interval="4h", initial_capital=initial_capital_krw,
                leverage=1.0, position_size_pct=size_pct,
                taker_fee=0.0004, maker_fee=0.0004,  # Bithumb KRW coupon fee 0.04%
                use_maker=False, slippage_bps=2.0,
                maintenance_margin_rate=0.0, enable_funding=False,
                allow_long=True, allow_short=False,
            )
            res = FuturesBacktester(cfg).run(datasets[m], strat, eval_start=eval_start)
            eq = res.equity_curve.set_index("open_time")["equity"].reindex(idx).ffill().bfill().to_numpy(dtype=float)
            eq_mat.append(eq)
            coin_curves[sk][m] = eq
            st = _curve_stats(idx, eq)
            rets.append(st["return_pct"])
            if st["return_pct"] > bh_rets[i_m]:
                beat_bh += 1
            trades_sum += res.metrics.total_trades
            fees_sum += res.metrics.total_fees
            pf = 999.0 if math.isinf(res.metrics.profit_factor) else round(float(res.metrics.profit_factor), 2)
            coin_detail[m] = {
                **st,
                "bh_return_pct": bh_rets[i_m],
                "bh_mdd_pct": bh_coins[m]["mdd_pct"],
                "trades": res.metrics.total_trades,
                "win_rate": round(res.metrics.win_rate_pct, 1),
                "pf": pf,
                "fees_man": round(res.metrics.total_fees / 10_000.0, 2),
            }

        port_eq = np.sum(eq_mat, axis=0)
        port_curves[sk] = port_eq
        out["strategies"][sk] = {
            **_curve_stats(idx, port_eq),
            "profitable": sum(1 for r in rets if r > 0),
            "beat_bh": beat_bh,
            "median_ret": round(float(np.median(rets)), 1),
            "avg_trades": round(trades_sum / len(markets), 1),
            "total_fees_man": round(fees_sum / 10_000.0, 1),
            "yearly": _yearly(idx, port_eq),
            "coins": coin_detail,
        }

    # 50:50 Ensemble (S1 + S2)
    ens_port = 0.5 * port_curves["s1_slope6"] + 0.5 * port_curves["s2_crs50"]
    ens_coins = {}
    ens_rets = []
    ens_beat = 0
    for i_m, m in enumerate(markets):
        ceq = 0.5 * coin_curves["s1_slope6"][m] + 0.5 * coin_curves["s2_crs50"][m]
        st = _curve_stats(idx, ceq)
        ens_coins[m] = {**st, "bh_return_pct": bh_rets[i_m], "bh_mdd_pct": bh_coins[m]["mdd_pct"]}
        ens_rets.append(st["return_pct"])
        if st["return_pct"] > bh_rets[i_m]:
            ens_beat += 1

    out["strategies"]["ens_50_50"] = {
        **_curve_stats(idx, ens_port),
        "profitable": sum(1 for r in ens_rets if r > 0),
        "beat_bh": ens_beat,
        "median_ret": round(float(np.median(ens_rets)), 1),
        "avg_trades": round((out["strategies"]["s1_slope6"]["avg_trades"] + out["strategies"]["s2_crs50"]["avg_trades"]) / 2, 1),
        "total_fees_man": round(0.5 * (out["strategies"]["s1_slope6"]["total_fees_man"] + out["strategies"]["s2_crs50"]["total_fees_man"]), 1),
        "yearly": _yearly(idx, ens_port),
        "coins": ens_coins,
    }
    return out


def main() -> None:
    t0 = time.time()
    print(f"[1/2] Fetching {len(BITHUMB_20_UNIVERSE)} Bithumb KRW Spot markets (240m)...", flush=True)
    datasets: dict[str, pd.DataFrame] = {}

    def _fetch_one(item: tuple[str, str, str]) -> tuple[str, str, pd.DataFrame, float]:
        mkt, kn, st_utc = item
        ct = time.time()
        df = fetch_bithumb_krw_candles(mkt, unit_minutes=240, start_utc=st_utc, end_utc="2026-11-26T23:59:59Z")
        return mkt, kn, df, time.time() - ct

    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = [pool.submit(_fetch_one, it) for it in BITHUMB_20_UNIVERSE]
        done = 0
        for fut in as_completed(futs):
            mkt, kn, df, dt = fut.result()
            datasets[mkt] = df
            done += 1
            print(f"  ({done:02d}/20) {mkt:10s} ({kn}) bars={len(df):5d} first={str(df['open_time'].iloc[0])[:16]} last={str(df['open_time'].iloc[-1])[:16]} ({dt:.1f}s)", flush=True)

    strategies = {
        "s1_slope6": ("S1 단독 (SMMA7/MA50 기울기6봉)", SmmaMaCrossStrategy(smma_period=7, ma_period=50, ma_slope_bars=6)),
        "s2_crs50": ("S2 단독 (CRS 365/90 밴드 ±50)", CrsTrendStrategy(length=365, avg_length=90, neutral_zone=50.0, mode="band_breakout", exit_level=0.0, require_ma_align=True)),
        "hyb_a_regime": ("하이브리드 A (CRS>0 레짐 + S1 실행)", HybridCrsSmmaStrategy(crs_entry_threshold=0.0, require_crs_ema_align=False, ma_slope_bars=6, exit_mode="fast_smma")),
        "hyb_b_fast_exit": ("하이브리드 B (CRS±50 진입 + S1 빠른청산)", HybridCrsSmmaStrategy(crs_entry_threshold=50.0, require_crs_ema_align=True, ma_slope_bars=None, exit_mode="fast_smma")),
        "hyb_c_confirm": ("하이브리드 C (CRS±25·EMA + 2중확인 청산)", HybridCrsSmmaStrategy(crs_entry_threshold=25.0, require_crs_ema_align=True, ma_slope_bars=None, exit_mode="confirm_rollover")),
    }

    print("[2/2] Running Bithumb Spot 100% (primary) & 50% (reference) across 3 windows...", flush=True)
    m_2017_07 = ["KRW-BTC", "KRW-ETH"]
    m_2018_01 = ["KRW-BTC", "KRW-ETH", "KRW-XRP", "KRW-ETC", "KRW-BCH"]
    m_2021_01 = [m for m, _, _ in BITHUMB_20_UNIVERSE]

    payload = {
        "meta": {
            "exchange": "Bithumb KRW Spot (빗썸 원화 현물)",
            "fee_pct": 0.04,
            "slippage_bps": 2.0,
            "funding_pct": 0.0,
            "initial_capital_per_coin_krw": 1_000_000,
        },
        "win_2017_07_btc_eth_100": _run_window(datasets, m_2017_07, "2017-07-01", strategies, size_pct=1.00),
        "win_2018_01_5coins_100":  _run_window(datasets, m_2018_01, "2018-01-01", strategies, size_pct=1.00),
        "win_2018_01_5coins_50":   _run_window(datasets, m_2018_01, "2018-01-01", strategies, size_pct=0.50),
        "win_2021_01_20coins_100": _run_window(datasets, m_2021_01, "2021-01-01", strategies, size_pct=1.00),
        "win_2021_01_20coins_50":  _run_window(datasets, m_2021_01, "2021-01-01", strategies, size_pct=0.50),
    }

    out_path = Path("reports/bithumb_spot_100_results.json")
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nDone in {time.time() - t0:.1f}s -> {out_path}\n", flush=True)

    order = ["s1_slope6", "s2_crs50", "hyb_a_regime", "hyb_b_fast_exit", "hyb_c_confirm", "ens_50_50"]

    for title, key in [
        ("[A] 빗썸 2017-07-01 ~ 2026-11 (9.4년) BTC·ETH 2대장 — 시드 100% (총 200만원)", "win_2017_07_btc_eth_100"),
        ("[B] 빗썸 2018-01-01 ~ 2026-11 (8.9년) 원년 5종목 — 시드 100% (총 500만원)", "win_2018_01_5coins_100"),
        ("[C] 빗썸 2021-01-01 ~ 2026-11 (5.9년) 주요 20종목 — 시드 100% (총 2,000만원)", "win_2021_01_20coins_100"),
        ("[C-ref] 빗썸 2021-01-01 ~ 2026-11 (5.9년) 주요 20종목 — 시드 50% 참고", "win_2021_01_20coins_50"),
    ]:
        w = payload[key]
        bh = w["bh"]
        print(f"=== {title} ===")
        print(f"  B&H             | {bh['final_man']:>9,.1f}만 ({bh['return_pct']:>+8.1f}%, CAGR {bh['cagr_pct']:>+5.1f}%) | MDD {bh['mdd_pct']:>6.1f}% | Prof {bh['profitable']}/{w['coin_count']} Med {bh['median_ret']:>+6.1f}%")
        for sk in order:
            r = w["strategies"][sk]
            print(
                f"  {sk:15s} | {r['final_man']:>9,.1f}만 ({r['return_pct']:>+8.1f}%, CAGR {r['cagr_pct']:>+5.1f}%) "
                f"| MDD {r['mdd_pct']:>6.1f}% | Shp {r['sharpe']:.2f} Cal {r['calmar']:.2f} "
                f"| Prof {r['profitable']:2d}/{w['coin_count']} BeatBH {r['beat_bh']:2d}/{w['coin_count']} Med {r['median_ret']:>+7.1f}%"
            )
        print()

    print("=== [A-detail] 빗썸 2017-07-01 ~ 2026-11 BTC / ETH 개별 (100만원 시작, 시드 100%) ===")
    w17 = payload["win_2017_07_btc_eth_100"]
    print(f"  B&H             | BTC {w17['bh']['coins']['KRW-BTC']['final_man']:>8,.1f}만 ({w17['bh']['coins']['KRW-BTC']['return_pct']:>+8.1f}%, MDD {w17['bh']['coins']['KRW-BTC']['mdd_pct']:>5.1f}%) | ETH {w17['bh']['coins']['KRW-ETH']['final_man']:>8,.1f}만 ({w17['bh']['coins']['KRW-ETH']['return_pct']:>+8.1f}%, MDD {w17['bh']['coins']['KRW-ETH']['mdd_pct']:>5.1f}%)")
    for sk in order:
        bc = w17["strategies"][sk]["coins"]["KRW-BTC"]
        ec = w17["strategies"][sk]["coins"]["KRW-ETH"]
        print(f"  {sk:15s} | BTC {bc['final_man']:>8,.1f}만 ({bc['return_pct']:>+8.1f}%, MDD {bc['mdd_pct']:>5.1f}%) | ETH {ec['final_man']:>8,.1f}만 ({ec['return_pct']:>+8.1f}%, MDD {ec['mdd_pct']:>5.1f}%)")

    print("\n=== [C-detail] 빗썸 20종목 (2021~2026, 100만원 시작, 시드 100%) — Hyb A vs Hyb C vs S2 CRS vs B&H ===")
    w21 = payload["win_2021_01_20coins_100"]
    for m, kn, _ in BITHUMB_20_UNIVERSE:
        bhc = w21["bh"]["coins"][m]
        s2c = w21["strategies"]["s2_crs50"]["coins"][m]
        hac = w21["strategies"]["hyb_a_regime"]["coins"][m]
        hcc = w21["strategies"]["hyb_c_confirm"]["coins"][m]
        s1c = w21["strategies"]["s1_slope6"]["coins"][m]
        print(
            f"  {m:10s} | S1 {s1c['final_man']:>7,.0f}만({s1c['mdd_pct']:>5.1f}%) "
            f"| S2 {s2c['final_man']:>7,.0f}만({s2c['mdd_pct']:>5.1f}%) "
            f"| HybA {hac['final_man']:>7,.0f}만({hac['mdd_pct']:>5.1f}%) "
            f"| HybC {hcc['final_man']:>7,.0f}만({hcc['mdd_pct']:>5.1f}%) "
            f"| B&H {bhc['final_man']:>6,.0f}만({bhc['mdd_pct']:>5.1f}%)"
        )


if __name__ == "__main__":
    main()
