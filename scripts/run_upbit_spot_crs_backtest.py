"""Upbit KRW Spot unified-period backtest for Strategy 02: CRS(365, 90) Band ±50.

Fetches genuine historical 4h (240m) KRW candles from Upbit Public API
for all 17 Upbit KRW markets listed in Sep–Oct 2017 (completing CRS 365/90
warmup before 2018-01-01 UTC), simulates Upbit KRW Spot rules
(Long-Only, 0.05% fee, 2 bps slippage, 0% funding, 0 liquidation),
and compares:
  1. spot_50 : 50% seed allocation (Shannon's Demon rebalancing)
  2. spot_100: 100% full spot allocation
  3. Buy & Hold (equal-weight 17-coin KRW spot)
over one unified 8.9-year period: 2018-01-01 ~ 2026-11-25 UTC.
"""

from __future__ import annotations

import argparse
import json
import math
import time
from pathlib import Path

import numpy as np
import pandas as pd

from binance_lab.data.upbit import fetch_upbit_krw_candles
from binance_lab.engine.models import BacktestConfig
from binance_lab.engine.simulator import FuturesBacktester
from binance_lab.strategies.crs_trend import CrsTrendStrategy, compute_crs, compute_tv_ema

# All 17 currently active Upbit KRW markets whose 4h data starts Sep–Oct 2017
# and finishes CRS(365, 90) 455-bar warmup before 2018-01-01 00:00 UTC.
UPBIT_2017_UNIVERSE: list[tuple[str, str, str]] = [
    ("KRW-BTC", "비트코인", "메이저 L1"),
    ("KRW-ETH", "이더리움", "메이저 L1"),
    ("KRW-XRP", "엑스알피(리플)", "결제/송금"),
    ("KRW-ADA", "에이다", "L1"),
    ("KRW-BCH", "비트코인캐시", "결제/포크"),
    ("KRW-XLM", "스텔라루멘", "결제/송금"),
    ("KRW-ETC", "이더리움클래식", "L1"),
    ("KRW-NEO", "네오", "L1"),
    ("KRW-QTUM", "퀀텀", "L1"),
    ("KRW-LSK", "리스크", "L1/L2"),
    ("KRW-WAVES", "웨이브", "L1"),
    ("KRW-SNT", "스테이터스", "인프라/웹3"),
    ("KRW-STEEM", "스팀", "소셜"),
    ("KRW-MTL", "메탈", "결제"),
    ("KRW-ARK", "아크", "인프라"),
    ("KRW-ARDR", "아더", "인프라"),
    ("KRW-STRAX", "스트라티스", "L1"),
]


def _compute_curve_stats(times: pd.DatetimeIndex, equity: np.ndarray) -> dict[str, float]:
    init_eq = float(equity[0])
    final_eq = float(equity[-1])
    ret_pct = ((final_eq / init_eq) - 1.0) * 100.0

    peaks = np.maximum.accumulate(equity)
    dd = np.where(peaks > 0, (equity - peaks) / peaks * 100.0, 0.0)
    mdd_pct = float(dd.min())

    elapsed_days = max(1.0, (times[-1] - times[0]).total_seconds() / 86400.0)
    if final_eq > 0 and init_eq > 0:
        log_cagr = (365.25 / elapsed_days) * math.log(final_eq / init_eq)
        cagr_pct = (math.exp(max(-50.0, min(15.0, log_cagr))) - 1.0) * 100.0
    else:
        cagr_pct = -100.0

    daily = pd.Series(equity, index=times).resample("1D").last().dropna()
    daily_rets = daily.pct_change().dropna()
    if len(daily_rets) > 1 and float(daily_rets.std(ddof=1)) > 0:
        sharpe = float((daily_rets.mean() / daily_rets.std(ddof=1)) * math.sqrt(365.0))
    else:
        sharpe = 0.0

    calmar = (cagr_pct / abs(mdd_pct)) if mdd_pct < -1e-9 else 0.0
    return {
        "final_equity": round(final_eq, 0),
        "total_return_pct": round(ret_pct, 2),
        "cagr_pct": round(cagr_pct, 2),
        "max_drawdown_pct": round(mdd_pct, 2),
        "sharpe_ratio": round(sharpe, 2),
        "calmar_ratio": round(calmar, 2),
    }


def _compute_yearly_returns(times: pd.DatetimeIndex, equity: np.ndarray) -> dict[str, float]:
    s = pd.Series(equity, index=times)
    years = sorted({int(ts.year) for ts in times})
    yearly: dict[str, float] = {}
    prev_end: float | None = None
    for y in years:
        sub = s[s.index.year == y]
        if sub.empty:
            continue
        start_val = prev_end if prev_end is not None else float(sub.iloc[0])
        end_val = float(sub.iloc[-1])
        yearly[str(y)] = round(((end_val / start_val) - 1.0) * 100.0, 2) if start_val > 0 else 0.0
        prev_end = end_val
    return yearly


def run_upbit_study(
    fetch_start: str = "2017-09-25T00:00:00Z",
    eval_start: str = "2018-01-01",
    end_utc: str = "2026-11-26T00:00:00Z",
    initial_capital_krw: float = 1_000_000.0,
    cache_dir: Path = Path("data_cache/upbit"),
    output_json: Path = Path("reports/upbit_spot_crs_band50_results.json"),
) -> dict[str, object]:
    t0 = time.time()
    n_coins = len(UPBIT_2017_UNIVERSE)
    print(f"[1/3] Fetching {n_coins} Upbit KRW Spot coins (240m, {fetch_start[:10]} ~ {end_utc[:10]})...", flush=True)

    from concurrent.futures import ThreadPoolExecutor, as_completed

    datasets: dict[str, pd.DataFrame] = {}

    def _fetch_coin(item: tuple[str, str, str]) -> tuple[str, str, pd.DataFrame, float]:
        mkt, kname, _ = item
        c_t0 = time.time()
        df = fetch_upbit_krw_candles(
            market=mkt,
            unit_minutes=240,
            start_utc=fetch_start,
            end_utc=end_utc,
            cache_dir=cache_dir,
            request_delay=0.118,
        )
        return mkt, kname, df, time.time() - c_t0

    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = [pool.submit(_fetch_coin, item) for item in UPBIT_2017_UNIVERSE]
        done_cnt = 0
        for fut in as_completed(futs):
            mkt, kname, df, dt = fut.result()
            datasets[mkt] = df
            done_cnt += 1
            print(
                f"  ({done_cnt:02d}/{n_coins}) {mkt:10s} ({kname}) bars={len(df):5d} "
                f"first={str(df['open_time'].iloc[0])[:16]} last={str(df['open_time'].iloc[-1])[:16]} "
                f"({dt:.1f}s)",
                flush=True,
            )

    print(f"[2/3] Verifying warmup & running Upbit Spot CRS(365, 90) Band ±50 >= {eval_start}...", flush=True)
    eval_ts = pd.Timestamp(eval_start, tz="UTC")
    strategy = CrsTrendStrategy(
        length=365,
        avg_length=90,
        neutral_zone=50.0,
        mode="band_breakout",
        exit_level=0.0,
        require_ma_align=True,
    )

    btc_eval = datasets["KRW-BTC"][datasets["KRW-BTC"]["open_time"] >= eval_ts]
    unified_index = pd.DatetimeIndex(btc_eval["open_time"])
    actual_start = str(unified_index[0])
    actual_end = str(unified_index[-1])

    bh_curves: dict[str, np.ndarray] = {}
    coin_meta: list[dict[str, object]] = []

    for rank, (mkt, kname, sector) in enumerate(UPBIT_2017_UNIVERSE, start=1):
        df = datasets[mkt]
        cr = compute_crs(df["close"], length=365)
        ma = compute_tv_ema(cr, period=90)
        eval_mask = df["open_time"] >= eval_ts
        first_eval_idx = int(np.flatnonzero(eval_mask.to_numpy())[0])
        if pd.isna(cr.iloc[first_eval_idx]) or pd.isna(ma.iloc[first_eval_idx]):
            raise RuntimeError(f"{mkt} CRS(365, 90) not warmed up by {eval_start}!")

        s_close = df.set_index("open_time")["close"].reindex(unified_index).ffill().bfill()
        close_arr = s_close.to_numpy(dtype=float)
        bh_eq = initial_capital_krw * (close_arr / close_arr[0])
        bh_curves[mkt] = bh_eq
        bh_stats = _compute_curve_stats(unified_index, bh_eq)

        coin_meta.append(
            {
                "rank": rank,
                "symbol": mkt,
                "name": kname,
                "sector": sector,
                "first_bar": str(df["open_time"].iloc[0])[:16],
                "eval_bars": int(eval_mask.sum()),
                "start_price": round(float(close_arr[0]), 2),
                "end_price": round(float(close_arr[-1]), 2),
                "bh_final_equity": round(float(bh_eq[-1]), 0),
                "bh_return_pct": bh_stats["total_return_pct"],
                "bh_cagr_pct": bh_stats["cagr_pct"],
                "bh_mdd_pct": bh_stats["max_drawdown_pct"],
            }
        )

    # Equal-weight 17-coin Buy & Hold portfolio (1,000,000 KRW x 17 = 17,000,000 KRW)
    bh_port_total = np.sum([bh_curves[m] for m, _, _ in UPBIT_2017_UNIVERSE], axis=0)
    bh_port_norm = bh_port_total / n_coins  # Normalized to 1,000,000 KRW per coin
    bh_port_stats = _compute_curve_stats(unified_index, bh_port_norm)
    bh_port_yearly = _compute_yearly_returns(unified_index, bh_port_norm)

    # Resample indices for chart curves
    daily_df = pd.DataFrame(index=unified_index)
    daily_df["idx"] = np.arange(len(unified_index))
    daily_idx = daily_df["idx"].resample("1D").last().dropna().astype(int).to_numpy()
    if daily_idx[-1] != len(unified_index) - 1:
        daily_idx = np.append(daily_idx, len(unified_index) - 1)
    coin_chart_idx = daily_idx[::5]
    if coin_chart_idx[-1] != len(unified_index) - 1:
        coin_chart_idx = np.append(coin_chart_idx, len(unified_index) - 1)

    mode_defs = [
        ("spot_50", "업비트 현물 50% 분할 (섀넌)", 0.50),
        ("spot_100", "업비트 현물 100% 전액 투입", 1.00),
    ]

    results_by_mode: dict[str, dict[str, object]] = {}

    for mode_key, mode_label, size_pct in mode_defs:
        coin_rows: list[dict[str, object]] = []
        eq_matrix: list[np.ndarray] = []
        coin_series: dict[str, dict[str, list[float]]] = {}

        for meta in coin_meta:
            mkt = str(meta["symbol"])
            df = datasets[mkt]
            cfg = BacktestConfig(
                symbol=mkt,
                interval="4h",
                initial_capital=initial_capital_krw,
                leverage=1.0,
                position_size_pct=size_pct,
                taker_fee=0.0005,  # Upbit KRW spot standard 0.05%
                maker_fee=0.0005,
                use_maker=False,
                slippage_bps=2.0,
                maintenance_margin_rate=0.0,  # Spot: zero liquidation
                enable_funding=False,  # Spot: zero funding fee
                allow_long=True,
                allow_short=False,  # Spot: long-only
            )
            res = FuturesBacktester(cfg).run(
                df,
                strategy,
                close_at_end=True,
                funding_coverage_note="업비트 현물 (펀딩비 0%, 공매도/청산 없음)",
                eval_start=eval_start,
            )
            m = res.metrics

            eq_s = (
                res.equity_curve.set_index("open_time")["equity"]
                .reindex(unified_index)
                .ffill()
                .bfill()
            )
            eq_arr = eq_s.to_numpy(dtype=float)
            eq_matrix.append(eq_arr)
            yearly_coin = _compute_yearly_returns(unified_index, eq_arr)

            pf_val = 999.0 if math.isinf(m.profit_factor) else round(float(m.profit_factor), 2)
            mdd_neg = -abs(round(m.max_drawdown_pct, 2))

            coin_rows.append(
                {
                    "rank": meta["rank"],
                    "symbol": mkt,
                    "name": meta["name"],
                    "sector": meta["sector"],
                    "start_price": meta["start_price"],
                    "end_price": meta["end_price"],
                    "final_equity": round(m.final_equity, 0),
                    "total_return_pct": round(m.total_return_pct, 2),
                    "cagr_pct": round(m.cagr_pct, 2),
                    "max_drawdown_pct": mdd_neg,
                    "sharpe_ratio": round(m.sharpe_ratio, 2),
                    "calmar_ratio": round(m.calmar_ratio, 2),
                    "bh_final_equity": meta["bh_final_equity"],
                    "bh_return_pct": meta["bh_return_pct"],
                    "bh_cagr_pct": meta["bh_cagr_pct"],
                    "bh_mdd_pct": meta["bh_mdd_pct"],
                    "alpha_vs_bh_pct": round(m.total_return_pct - float(meta["bh_return_pct"]), 2),
                    "total_trades": m.total_trades,
                    "win_rate_pct": round(m.win_rate_pct, 1),
                    "profit_factor": pf_val,
                    "total_fees": round(m.total_fees, 0),
                    "exposure_pct": round(m.exposure_pct, 1),
                    "yearly_returns": yearly_coin,
                }
            )

            # Store normalized index (100 = 1,000,000 KRW) for compact chart JSON
            coin_series[mkt] = {
                "eq": [round(float(v) / 10_000.0, 2) for v in eq_arr[coin_chart_idx]],  # 만원 단위 (100 = 100만원)
                "bh": [round(float(v) / 10_000.0, 2) for v in bh_curves[mkt][coin_chart_idx]],
            }

        port_total = np.sum(eq_matrix, axis=0)
        port_norm = port_total / n_coins
        port_stats = _compute_curve_stats(unified_index, port_norm)
        port_yearly = _compute_yearly_returns(unified_index, port_norm)

        crs_rets = [float(r["total_return_pct"]) for r in coin_rows]
        bh_rets_list = [float(r["bh_return_pct"]) for r in coin_rows]
        crs_mdds = [float(r["max_drawdown_pct"]) for r in coin_rows]
        bh_mdds_list = [float(r["bh_mdd_pct"]) for r in coin_rows]

        summary = {
            "mode": mode_key,
            "label": mode_label,
            "position_size_pct": size_pct,
            "portfolio_initial_krw": round(initial_capital_krw * n_coins, 0),
            "portfolio_final_krw": round(float(port_total[-1]), 0),
            "portfolio_bh_final_krw": round(float(bh_port_total[-1]), 0),
            "portfolio_normalized": port_stats,
            "portfolio_yearly": port_yearly,
            "profitable_coins": sum(1 for r in crs_rets if r > 0),
            "bh_profitable_coins": sum(1 for r in bh_rets_list if r > 0),
            "beat_bh_coins": sum(1 for r in coin_rows if float(r["total_return_pct"]) > float(r["bh_return_pct"])),
            "lower_mdd_than_bh_coins": sum(
                1 for r in coin_rows if abs(float(r["max_drawdown_pct"])) < abs(float(r["bh_mdd_pct"]))
            ),
            "mean_return_pct": round(float(np.mean(crs_rets)), 2),
            "median_return_pct": round(float(np.median(crs_rets)), 2),
            "bh_mean_return_pct": round(float(np.mean(bh_rets_list)), 2),
            "bh_median_return_pct": round(float(np.median(bh_rets_list)), 2),
            "mean_mdd_pct": round(float(np.mean(crs_mdds)), 2),
            "median_mdd_pct": round(float(np.median(crs_mdds)), 2),
            "bh_mean_mdd_pct": round(float(np.mean(bh_mdds_list)), 2),
            "bh_median_mdd_pct": round(float(np.median(bh_mdds_list)), 2),
            "total_trades_all": int(sum(int(r["total_trades"]) for r in coin_rows)),
            "avg_trades_per_coin": round(float(np.mean([int(r["total_trades"]) for r in coin_rows])), 1),
            "total_fees_krw": round(float(sum(float(r["total_fees"]) for r in coin_rows)), 0),
        }

        results_by_mode[mode_key] = {
            "summary": summary,
            "coins": coin_rows,
            "portfolio_curve": {
                "eq_manwon": [round(float(v) / 10_000.0, 2) for v in port_norm[daily_idx]],
            },
            "coin_series": coin_series,
        }

    payload: dict[str, object] = {
        "meta": {
            "exchange": "Upbit KRW Spot (업비트 원화 현물)",
            "strategy": "CRS(365, 90) Band ±50 (매수 CRS≥+50 & >EMA90, 매도 CRS≤0)",
            "interval": "4h (240m)",
            "warmup_start": "2017-09-26 UTC",
            "eval_start": actual_start,
            "eval_end": actual_end,
            "eval_days": round((unified_index[-1] - unified_index[0]).total_seconds() / 86400.0, 1),
            "eval_years": round((unified_index[-1] - unified_index[0]).total_seconds() / (86400.0 * 365.25), 2),
            "eval_bars": len(unified_index),
            "coin_count": n_coins,
            "initial_capital_per_coin_krw": initial_capital_krw,
            "portfolio_initial_krw": initial_capital_krw * n_coins,
            "fee_pct": 0.05,
            "slippage_bps": 2.0,
            "funding_pct": 0.0,
            "data_limit_note": (
                "업비트 원화마켓은 2017-09-25에 출범하여 2017-07-01 데이터는 존재하지 않습니다. "
                "현재 상장 유지 중인 301개 원화마켓 중 2017년 9~10월 상장되어 2018-01-01 이전 "
                "CRS(365,90) 455봉 워밍업을 완료하는 17종목 전수를 단일 공통기간(2018-01-01 ~ 2026-11-25, 8.90년)으로 검증했습니다. "
                "(2017-11-14 상장 KRW-POWR은 워밍업 완료가 2018-01-29여서 2018년 1월 폭락 누락을 막기 위해 제외; "
                "SOL·DOGE·AVAX·TRX·LINK·DOT 등은 2020~2021년 이후 원화 상장)"
            ),
        },
        "dates_daily": [ts.strftime("%Y-%m-%d") for ts in unified_index[daily_idx]],
        "dates_coin": [ts.strftime("%Y-%m-%d") for ts in unified_index[coin_chart_idx]],
        "bh_portfolio": {
            "stats": bh_port_stats,
            "yearly": bh_port_yearly,
            "eq_manwon": [round(float(v) / 10_000.0, 2) for v in bh_port_norm[daily_idx]],
        },
        "modes": results_by_mode,
    }

    output_json.parent.mkdir(parents=True, exist_ok=True)
    output_json.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    elapsed = time.time() - t0
    print(f"\n[3/3] Done in {elapsed:.1f}s -> saved {output_json}", flush=True)
    print(f"\n=== UPBIT KRW SPOT PORTFOLIO SUMMARY (2018-01-01 ~ {actual_end[:10]}, 17 Coins x 100만원 = 1,700만원) ===")
    print(
        f"  17-Coin B&H     : 1,700만원 -> {bh_port_total[-1]/10000:,.1f}만원 "
        f"(Return {bh_port_stats['total_return_pct']:+.2f}%, CAGR {bh_port_stats['cagr_pct']:+.2f}%, "
        f"MDD {bh_port_stats['max_drawdown_pct']:.2f}%)"
    )
    for mk in ("spot_50", "spot_100"):
        s = results_by_mode[mk]["summary"]
        pn = s["portfolio_normalized"]
        print(
            f"  CRS {mk:8s}    : 1,700만원 -> {s['portfolio_final_krw']/10000:,.1f}만원 "
            f"(Return {pn['total_return_pct']:+.2f}%, CAGR {pn['cagr_pct']:+.2f}%, "
            f"MDD {pn['max_drawdown_pct']:.2f}%, Sharpe {pn['sharpe_ratio']:.2f}) | "
            f"수익종목 {s['profitable_coins']}/{n_coins}, B&H초과 {s['beat_bh_coins']}/{n_coins}, "
            f"중앙값 {s['median_return_pct']:+.1f}% vs B&H {s['bh_median_return_pct']:+.1f}%"
        )

    print("\n=== YEARLY RETURNS (2018 ~ 2026) ===")
    print("  B&H     :", bh_port_yearly)
    print("  Spot 50%:", results_by_mode["spot_50"]["summary"]["portfolio_yearly"])
    print("  Spot100%:", results_by_mode["spot_100"]["summary"]["portfolio_yearly"])

    print("\n=== PER-COIN TABLE (종목당 100만원 시작, 단위: 만원 / %) ===")
    m50 = {r["symbol"]: r for r in results_by_mode["spot_50"]["coins"]}
    m100 = {r["symbol"]: r for r in results_by_mode["spot_100"]["coins"]}
    hdr = (
        f"{'#':>2} {'Market':10s} | {'50%(만)':>8} {'50%(%)':>9} {'50%MDD':>8} {'Trd':>4} {'WR%':>5} {'PF':>5} | "
        f"{'100%(만)':>9} {'100%(%)':>9} {'100%MDD':>8} | {'B&H(만)':>8} {'B&H(%)':>9} {'B&HMDD':>8}"
    )
    print(hdr)
    print("-" * len(hdr))
    for meta in coin_meta:
        mkt = str(meta["symbol"])
        a = m50[mkt]
        b = m100[mkt]
        print(
            f"{a['rank']:>2} {mkt:10s} | "
            f"{a['final_equity']/10000:>8.1f} {a['total_return_pct']:>+8.1f}% {a['max_drawdown_pct']:>7.1f}% "
            f"{a['total_trades']:>4d} {a['win_rate_pct']:>4.1f}% {a['profit_factor']:>5.2f} | "
            f"{b['final_equity']/10000:>9.1f} {b['total_return_pct']:>+8.1f}% {b['max_drawdown_pct']:>7.1f}% | "
            f"{a['bh_final_equity']/10000:>8.1f} {a['bh_return_pct']:>+8.1f}% {a['bh_mdd_pct']:>7.1f}%"
        )

    return payload


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Upbit KRW Spot CRS Band ±50 unified backtest.")
    parser.add_argument("--eval-start", default="2018-01-01")
    parser.add_argument("--capital", type=float, default=1_000_000.0)
    parser.add_argument("--output", default="reports/upbit_spot_crs_band50_results.json")
    args = parser.parse_args()
    run_upbit_study(
        eval_start=args.eval_start,
        initial_capital_krw=args.capital,
        output_json=Path(args.output),
    )


if __name__ == "__main__":
    main()
