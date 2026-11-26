"""Unified-period 20-coin backtest for Strategy 02: CRS(365, 90) Band ±50.

Downloads Binance Vision USD-M Futures 4h klines + historical funding rates
for 20 major top-market-cap non-stablecoin cryptocurrencies that share full
warmup + evaluation coverage, runs CRS Band ±50 (both Long/Short 1x and
Long-Only 1x) on one unified evaluation period (2021-01-01 ~ 2026-11-24 UTC),
and writes a structured JSON summary for reporting and visualization.
"""

from __future__ import annotations

import argparse
import json
import math
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import numpy as np
import pandas as pd

from binance_lab.data.binance_vision import fetch_futures_dataset
from binance_lab.engine.models import BacktestConfig
from binance_lab.engine.simulator import FuturesBacktester
from binance_lab.strategies.crs_trend import CrsTrendStrategy, compute_crs, compute_tv_ema

TOP20_UNIVERSE: list[tuple[str, str, str]] = [
    ("BTCUSDT", "Bitcoin", "L1"),
    ("ETHUSDT", "Ethereum", "L1"),
    ("BNBUSDT", "BNB", "Exchange/L1"),
    ("XRPUSDT", "XRP", "Payment"),
    ("SOLUSDT", "Solana", "L1"),
    ("TRXUSDT", "TRON", "L1"),
    ("DOGEUSDT", "Dogecoin", "Meme"),
    ("ADAUSDT", "Cardano", "L1"),
    ("BCHUSDT", "Bitcoin Cash", "Payment"),
    ("LINKUSDT", "Chainlink", "Oracle/DeFi"),
    ("XLMUSDT", "Stellar", "Payment"),
    ("ZECUSDT", "Zcash", "Privacy"),
    ("AVAXUSDT", "Avalanche", "L1"),
    ("LTCUSDT", "Litecoin", "Payment"),
    ("NEARUSDT", "NEAR", "L1"),
    ("UNIUSDT", "Uniswap", "DeFi"),
    ("AAVEUSDT", "Aave", "DeFi"),
    ("DOTUSDT", "Polkadot", "L1"),
    ("ETCUSDT", "Ethereum Classic", "L1"),
    ("ATOMUSDT", "Cosmos", "L1"),
]

EXCLUDED_NEWER_COINS: list[dict[str, str]] = [
    {"symbol": "HYPEUSDT", "name": "Hyperliquid", "earliest": "2025-05"},
    {"symbol": "TAOUSDT", "name": "Bittensor", "earliest": "2024-04"},
    {"symbol": "TONUSDT", "name": "Toncoin", "earliest": "2024-03"},
    {"symbol": "SUIUSDT", "name": "Sui", "earliest": "2023-05"},
    {"symbol": "ICPUSDT", "name": "Internet Computer", "earliest": "2021-05"},
    {"symbol": "HBARUSDT", "name": "Hedera", "earliest": "2021-03"},
]


def _compute_curve_stats(times: pd.DatetimeIndex, equity: np.ndarray) -> dict[str, float]:
    """Compute return, CAGR, MDD, Sharpe, and Calmar from an equity curve."""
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

    # Daily resampled Sharpe for clean cross-asset comparison
    daily = pd.Series(equity, index=times).resample("1D").last().dropna()
    daily_rets = daily.pct_change().dropna()
    if len(daily_rets) > 1 and float(daily_rets.std(ddof=1)) > 0:
        sharpe = float((daily_rets.mean() / daily_rets.std(ddof=1)) * math.sqrt(365.0))
    else:
        sharpe = 0.0

    calmar = (cagr_pct / abs(mdd_pct)) if mdd_pct < -1e-9 else 0.0
    return {
        "final_equity": round(final_eq, 2),
        "total_return_pct": round(ret_pct, 2),
        "cagr_pct": round(cagr_pct, 2),
        "max_drawdown_pct": round(mdd_pct, 2),
        "sharpe_ratio": round(sharpe, 2),
        "calmar_ratio": round(calmar, 2),
    }


def _compute_yearly_returns(times: pd.DatetimeIndex, equity: np.ndarray) -> dict[str, float]:
    """Compute calendar-year percentage returns for an equity curve."""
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


def _fetch_one(
    symbol: str,
    interval: str,
    fetch_start: str,
    fetch_end: str,
    cache_dir: Path,
) -> tuple[str, pd.DataFrame, str]:
    df, note = fetch_futures_dataset(
        symbol=symbol,
        interval=interval,
        start_date=fetch_start,
        end_date=fetch_end,
        cache_dir=cache_dir,
        include_funding=True,
    )
    return symbol, df, note


def run_top20_study(
    fetch_start: str = "2020-10-01",
    eval_start: str = "2021-01-01",
    end_date: str = "2026-11-25",
    interval: str = "4h",
    initial_capital: float = 100.0,
    leverage: float = 1.0,
    position_size_pct: float = 0.50,
    cache_dir: Path = Path("data_cache"),
    output_json: Path = Path("reports/top20_crs_band50_results.json"),
) -> dict[str, object]:
    t0 = time.time()
    print(f"[1/3] Fetching 20 coins ({interval}, {fetch_start} ~ {end_date}) from Binance Vision...")

    datasets: dict[str, pd.DataFrame] = {}
    funding_notes: dict[str, str] = {}

    # Parallel across symbols (4 concurrent symbols x 8 internal threads = 32 connections)
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = {
            pool.submit(_fetch_one, sym, interval, fetch_start, end_date, cache_dir): sym
            for sym, _, _ in TOP20_UNIVERSE
        }
        done_cnt = 0
        for fut in as_completed(futures):
            sym, df, note = fut.result()
            datasets[sym] = df
            funding_notes[sym] = note
            done_cnt += 1
            print(
                f"  ({done_cnt:02d}/20) {sym:10s} bars={len(df):5d} "
                f"first={str(df['open_time'].iloc[0])[:16]} last={str(df['open_time'].iloc[-1])[:16]}"
            )

    print(f"[2/3] Verifying warmup & running CRS(365, 90) Band ±50 on unified window >= {eval_start}...")
    eval_ts = pd.Timestamp(eval_start, tz="UTC")
    strategy = CrsTrendStrategy(
        length=365,
        avg_length=90,
        neutral_zone=50.0,
        mode="band_breakout",
        exit_level=0.0,
        require_ma_align=True,
    )

    # Use BTCUSDT eval timestamps as canonical unified grid
    btc_eval = datasets["BTCUSDT"][datasets["BTCUSDT"]["open_time"] >= eval_ts]
    unified_index = pd.DatetimeIndex(btc_eval["open_time"])
    actual_start = str(unified_index[0])
    actual_end = str(unified_index[-1])

    mode_defs = [
        ("both", "양방향 1x (롱/숏)", True),
        ("long_only", "롱전용 1x (매수/현금)", False),
    ]

    results_by_mode: dict[str, dict[str, object]] = {}

    # Compute Buy & Hold curves on unified grid once
    bh_curves: dict[str, np.ndarray] = {}
    bh_mdd: dict[str, float] = {}
    bh_ret: dict[str, float] = {}
    bh_cagr: dict[str, float] = {}
    coin_meta: list[dict[str, object]] = []

    for rank, (sym, name, sector) in enumerate(TOP20_UNIVERSE, start=1):
        df = datasets[sym]
        # Verify CRS(365) & EMA(90) are non-NaN at eval_start
        cr = compute_crs(df["close"], length=365)
        ma = compute_tv_ema(cr, period=90)
        eval_mask = df["open_time"] >= eval_ts
        first_eval_idx = int(np.flatnonzero(eval_mask.to_numpy())[0])
        if pd.isna(cr.iloc[first_eval_idx]) or pd.isna(ma.iloc[first_eval_idx]):
            raise RuntimeError(
                f"{sym} CRS(365, 90) not warmed up by {eval_start}! "
                f"first bar={df['open_time'].iloc[0]}, warmup bars={first_eval_idx}"
            )

        s_close = df.set_index("open_time")["close"].reindex(unified_index).ffill().bfill()
        close_arr = s_close.to_numpy(dtype=float)
        bh_eq = initial_capital * (close_arr / close_arr[0])
        bh_curves[sym] = bh_eq
        bh_stats = _compute_curve_stats(unified_index, bh_eq)
        bh_mdd[sym] = bh_stats["max_drawdown_pct"]
        bh_ret[sym] = bh_stats["total_return_pct"]
        bh_cagr[sym] = bh_stats["cagr_pct"]

        coin_meta.append(
            {
                "rank": rank,
                "symbol": sym,
                "name": name,
                "sector": sector,
                "first_bar": str(df["open_time"].iloc[0])[:16],
                "eval_bars": int(eval_mask.sum()),
                "start_price": round(float(close_arr[0]), 6),
                "end_price": round(float(close_arr[-1]), 6),
                "bh_final_equity": round(float(bh_eq[-1]), 2),
                "bh_return_pct": bh_ret[sym],
                "bh_cagr_pct": bh_cagr[sym],
                "bh_mdd_pct": bh_mdd[sym],
            }
        )

    # Equal-weight 20-coin Buy & Hold portfolio ($100 x 20 = $2,000 total, normalized to $100)
    bh_port_2000 = np.sum([bh_curves[sym] for sym, _, _ in TOP20_UNIVERSE], axis=0)
    bh_port_100 = bh_port_2000 / len(TOP20_UNIVERSE)
    bh_port_stats = _compute_curve_stats(unified_index, bh_port_100)
    bh_port_yearly = _compute_yearly_returns(unified_index, bh_port_100)

    # Downsample indices for chart payloads
    # Daily timestamps for portfolio curve (~2155 pts -> every 2 days ~1078 pts)
    daily_df = pd.DataFrame(index=unified_index)
    daily_df["idx"] = np.arange(len(unified_index))
    daily_idx = daily_df["idx"].resample("1D").last().dropna().astype(int).to_numpy()
    if daily_idx[-1] != len(unified_index) - 1:
        daily_idx = np.append(daily_idx, len(unified_index) - 1)
    # Every 3rd day for compact per-coin curves (~720 pts)
    coin_chart_idx = daily_idx[::3]
    if coin_chart_idx[-1] != len(unified_index) - 1:
        coin_chart_idx = np.append(coin_chart_idx, len(unified_index) - 1)

    for mode_key, mode_label, allow_short in mode_defs:
        coin_rows: list[dict[str, object]] = []
        eq_matrix: list[np.ndarray] = []
        coin_series: dict[str, dict[str, list[float]]] = {}

        for meta in coin_meta:
            sym = str(meta["symbol"])
            df = datasets[sym]
            cfg = BacktestConfig(
                symbol=sym,
                interval=interval,
                initial_capital=initial_capital,
                leverage=leverage,
                position_size_pct=position_size_pct,
                taker_fee=0.0005,
                maker_fee=0.0002,
                use_maker=False,
                slippage_bps=2.0,
                maintenance_margin_rate=0.004,
                enable_funding=True,
                allow_long=True,
                allow_short=allow_short,
            )
            res = FuturesBacktester(cfg).run(
                df,
                strategy,
                close_at_end=True,
                funding_coverage_note=funding_notes[sym],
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
                    "symbol": sym,
                    "name": meta["name"],
                    "sector": meta["sector"],
                    "final_equity": round(m.final_equity, 2),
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
                    "long_trades": m.long_trades,
                    "short_trades": m.short_trades,
                    "win_rate_pct": round(m.win_rate_pct, 1),
                    "profit_factor": pf_val,
                    "total_fees": round(m.total_fees, 2),
                    "total_funding_pnl": round(m.total_funding_pnl, 2),
                    "liquidation_count": m.liquidation_count,
                    "exposure_pct": round(m.exposure_pct, 1),
                    "yearly_returns": yearly_coin,
                }
            )

            # Compact per-coin curves (CRS & B&H, base $100)
            peaks = np.maximum.accumulate(eq_arr)
            dd_arr = np.where(peaks > 0, (eq_arr - peaks) / peaks * 100.0, 0.0)
            coin_series[sym] = {
                "eq": [round(float(v), 2) for v in eq_arr[coin_chart_idx]],
                "bh": [round(float(v), 2) for v in bh_curves[sym][coin_chart_idx]],
                "dd": [round(float(v), 2) for v in dd_arr[coin_chart_idx]],
            }

        # Equal-weight 20-coin portfolio ($100 x 20 = $2,000 total, normalized to $100)
        port_2000 = np.sum(eq_matrix, axis=0)
        port_100 = port_2000 / len(TOP20_UNIVERSE)
        port_stats = _compute_curve_stats(unified_index, port_100)
        port_yearly = _compute_yearly_returns(unified_index, port_100)

        port_peaks = np.maximum.accumulate(port_100)
        port_dd = np.where(port_peaks > 0, (port_100 - port_peaks) / port_peaks * 100.0, 0.0)

        crs_rets = [float(r["total_return_pct"]) for r in coin_rows]
        bh_rets_list = [float(r["bh_return_pct"]) for r in coin_rows]
        crs_mdds = [float(r["max_drawdown_pct"]) for r in coin_rows]
        bh_mdds_list = [float(r["bh_mdd_pct"]) for r in coin_rows]

        summary = {
            "mode": mode_key,
            "label": mode_label,
            "portfolio_initial_2000": round(initial_capital * len(TOP20_UNIVERSE), 2),
            "portfolio_final_2000": round(float(port_2000[-1]), 2),
            "portfolio_bh_final_2000": round(float(bh_port_2000[-1]), 2),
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
            "total_fees_all": round(float(sum(float(r["total_fees"]) for r in coin_rows)), 2),
            "total_funding_all": round(float(sum(float(r["total_funding_pnl"]) for r in coin_rows)), 2),
            "total_liquidations_all": int(sum(int(r["liquidation_count"]) for r in coin_rows)),
        }

        results_by_mode[mode_key] = {
            "summary": summary,
            "coins": coin_rows,
            "portfolio_curve": {
                "eq": [round(float(v), 2) for v in port_100[daily_idx]],
                "dd": [round(float(v), 2) for v in port_dd[daily_idx]],
            },
            "coin_series": coin_series,
        }

    bh_port_peaks = np.maximum.accumulate(bh_port_100)
    bh_port_dd = np.where(bh_port_peaks > 0, (bh_port_100 - bh_port_peaks) / bh_port_peaks * 100.0, 0.0)

    payload: dict[str, object] = {
        "meta": {
            "strategy": "CRS(365, 90) Band ±50 (0-line Exit, EMA Aligned)",
            "interval": interval,
            "warmup_fetch_start": fetch_start,
            "eval_start": actual_start,
            "eval_end": actual_end,
            "eval_days": round((unified_index[-1] - unified_index[0]).total_seconds() / 86400.0, 1),
            "eval_years": round((unified_index[-1] - unified_index[0]).total_seconds() / (86400.0 * 365.25), 2),
            "eval_bars": len(unified_index),
            "coin_count": len(TOP20_UNIVERSE),
            "initial_capital_per_coin": initial_capital,
            "portfolio_initial_capital": initial_capital * len(TOP20_UNIVERSE),
            "leverage": leverage,
            "position_size_pct": position_size_pct,
            "taker_fee_pct": 0.05,
            "slippage_bps": 2.0,
            "mmr_pct": 0.40,
            "funding_note": "Binance Vision 실제 월간 펀딩비 적용 (미발행 월 2026-11은 0% 처리)",
            "data_limit_note": (
                "바이낸스 현물은 2017-08, USD-M 선물은 2020-01부터 제공됩니다. "
                "시총 상위 20종목(SOL/AVAX/UNI/NEAR/AAVE 포함) + CRS(365,90) 76일 워밍업을 "
                "모두 충족하는 최장 단일 공통기간은 2021-01-01 ~ 2026-11-24 UTC입니다."
            ),
            "excluded_newer_coins": EXCLUDED_NEWER_COINS,
        },
        "dates_daily": [ts.strftime("%Y-%m-%d") for ts in unified_index[daily_idx]],
        "dates_coin": [ts.strftime("%Y-%m-%d") for ts in unified_index[coin_chart_idx]],
        "bh_portfolio": {
            "stats": bh_port_stats,
            "yearly": bh_port_yearly,
            "eq": [round(float(v), 2) for v in bh_port_100[daily_idx]],
            "dd": [round(float(v), 2) for v in bh_port_dd[daily_idx]],
        },
        "modes": results_by_mode,
    }

    output_json.parent.mkdir(parents=True, exist_ok=True)
    output_json.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    elapsed = time.time() - t0
    print(f"[3/3] Done in {elapsed:.1f}s -> saved {output_json}")
    print("\n=== PORTFOLIO SUMMARY (Unified: 2021-01-01 ~ 2026-11-24, 20 Coins Equal-Weight) ===")
    print(
        f"  20-Coin B&H     : $2,000 -> ${bh_port_2000[-1]:,.2f} "
        f"(Return {bh_port_stats['total_return_pct']:+.2f}%, CAGR {bh_port_stats['cagr_pct']:+.2f}%, "
        f"MDD {bh_port_stats['max_drawdown_pct']:.2f}%)"
    )
    for mode_key in ("both", "long_only"):
        s = results_by_mode[mode_key]["summary"]
        pn = s["portfolio_normalized"]
        print(
            f"  CRS {mode_key:9s} : $2,000 -> ${s['portfolio_final_2000']:,.2f} "
            f"(Return {pn['total_return_pct']:+.2f}%, CAGR {pn['cagr_pct']:+.2f}%, "
            f"MDD {pn['max_drawdown_pct']:.2f}%, Sharpe {pn['sharpe_ratio']:.2f}) | "
            f"수익종목 {s['profitable_coins']}/20, B&H초과 {s['beat_bh_coins']}/20, "
            f"중앙값 {s['median_return_pct']:+.1f}% vs B&H {s['bh_median_return_pct']:+.1f}%"
        )

    print("\n=== PER-COIN TABLE (양방향 1x vs 롱전용 1x vs B&H) ===")
    both_map = {r["symbol"]: r for r in results_by_mode["both"]["coins"]}
    long_map = {r["symbol"]: r for r in results_by_mode["long_only"]["coins"]}
    header = (
        f"{'#':>2} {'Symbol':10s} | {'Both($)':>9} {'Both(%)':>9} {'BothMDD':>8} {'Trd':>4} {'WR%':>5} {'PF':>5} | "
        f"{'Long($)':>9} {'Long(%)':>9} {'LongMDD':>8} | {'B&H($)':>9} {'B&H(%)':>9} {'B&HMDD':>8}"
    )
    print(header)
    print("-" * len(header))
    for meta in coin_meta:
        sym = str(meta["symbol"])
        b = both_map[sym]
        l = long_map[sym]
        print(
            f"{b['rank']:>2} {sym:10s} | "
            f"{b['final_equity']:>9.2f} {b['total_return_pct']:>+8.1f}% {b['max_drawdown_pct']:>7.1f}% "
            f"{b['total_trades']:>4d} {b['win_rate_pct']:>4.1f}% {b['profit_factor']:>5.2f} | "
            f"{l['final_equity']:>9.2f} {l['total_return_pct']:>+8.1f}% {l['max_drawdown_pct']:>7.1f}% | "
            f"{b['bh_final_equity']:>9.2f} {b['bh_return_pct']:>+8.1f}% {b['bh_mdd_pct']:>7.1f}%"
        )

    return payload


def main() -> None:
    parser = argparse.ArgumentParser(description="Run unified 20-coin CRS Band ±50 backtest.")
    parser.add_argument("--fetch-start", default="2020-10-01")
    parser.add_argument("--eval-start", default="2021-01-01")
    parser.add_argument("--end-date", default="2026-11-25")
    parser.add_argument("--interval", default="4h")
    parser.add_argument("--capital", type=float, default=100.0)
    parser.add_argument("--leverage", type=float, default=1.0)
    parser.add_argument("--size", type=float, default=0.50)
    parser.add_argument("--output", default="reports/top20_crs_band50_results.json")
    args = parser.parse_args()

    run_top20_study(
        fetch_start=args.fetch_start,
        eval_start=args.eval_start,
        end_date=args.end_date,
        interval=args.interval,
        initial_capital=args.capital,
        leverage=args.leverage,
        position_size_pct=args.size,
        output_json=Path(args.output),
    )


if __name__ == "__main__":
    main()
