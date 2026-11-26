"""Strategy 04 (4 Stochastics Ribbon by YSLee) Multi-Market Backtest & Benchmark Comparison.

Evaluates 4 trading rules built on YSLee's 4 Stochastics (`K=676, D=19/38/156/500`) across:
  1. Crypto Futures — Binance USD-M Futures (4h, Long/Short 1x, actual funding + 0.04% taker + 3bps)
     - BTC & ETH (3.9y: 2023-01-01 ~ 2026-11-24, 50% & 100% seed)
     - Top-20 Portfolio (5.9y: 2021-01-01 ~ 2026-11-24, 50% & 100% seed)
  2. Crypto Spot — Upbit KRW Spot (4h / 240m, Long-Only 1x, 0.05% fee + 5bps)
     - 17-Coin Portfolio & BTC/ETH (8.9y: 2018-01-01 ~ 2026-11-25, 50% & 100% seed)
  3. US NASDAQ 3x ETF — TQQQ (11.9y: 2015-01-02 ~ 2026-11-25, 100만원 · 100% seed, 0.07% + 2bps)
     - Original bars (676 / 19·38·156·500), 4h->1D US-session scaled (÷2), and 24h-4h->1D scaled (÷6)

Compares directly against S2 (CRS ±50), Hybrid A, Hybrid C, and Buy & Hold.
"""

from __future__ import annotations

import json
import math
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from binance_lab.data.binance_vision import fetch_futures_dataset
from binance_lab.data.upbit import fetch_upbit_krw_candles
from binance_lab.engine.models import BacktestConfig
from binance_lab.engine.simulator import FuturesBacktester
from binance_lab.strategies.crs_trend import CrsTrendStrategy
from binance_lab.strategies.four_stoch_ribbon import FourStochRibbonStrategy
from binance_lab.strategies.hybrid_crs_smma import HybridCrsSmmaStrategy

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


def fetch_yahoo_daily(symbol: str = "TQQQ", start_ymd: str = "2010-02-11", end_ymd: str = "2026-11-25") -> pd.DataFrame:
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
        ratio = ac / c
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
    print(f"Fetched Yahoo {symbol}: {len(df)} trading days ({str(df['open_time'].iloc[0])[:10]} ~ {str(df['open_time'].iloc[-1])[:10]})", flush=True)
    return df


def _curve_stats(times: pd.DatetimeIndex, eq: np.ndarray, ann_days: float = 365.0) -> dict[str, float]:
    init_v = float(eq[0])
    final_v = float(eq[-1])
    ret = ((final_v / init_v) - 1.0) * 100.0
    peaks = np.maximum.accumulate(eq)
    mdd = float(np.where(peaks > 0, (eq - peaks) / peaks * 100.0, 0.0).min())
    days = max(1.0, (times[-1] - times[0]).total_seconds() / 86400.0)
    cagr = (math.exp(max(-50.0, min(15.0, (365.25 / days) * math.log(max(1e-9, final_v / init_v))))) - 1.0) * 100.0
    daily = pd.Series(eq, index=times).resample("1D").last().dropna()
    d_ret = daily.pct_change().dropna()
    sharpe = float((d_ret.mean() / d_ret.std(ddof=1)) * math.sqrt(ann_days)) if len(d_ret) > 1 and float(d_ret.std(ddof=1)) > 0 else 0.0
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


def _sample(arr: np.ndarray, n: int = 240) -> list[float]:
    if len(arr) <= n:
        return [round(float(v), 2) for v in arr]
    idx = np.linspace(0, len(arr) - 1, n).astype(int)
    return [round(float(arr[i]), 2) for i in idx]


from binance_lab.strategies.base import BaseStrategy


class _PrecomputedStrategy(BaseStrategy):
    def __init__(self, sig: pd.Series, name: str, params_dict: dict) -> None:
        self._sig = sig
        self.name = name
        self._params = params_dict

    def get_params(self) -> dict:
        return self._params

    def generate_signals(self, df: pd.DataFrame) -> pd.Series:
        return self._sig


def _run_portfolio(
    datasets: dict[str, pd.DataFrame],
    eval_start: pd.Timestamp,
    unified_idx: pd.DatetimeIndex,
    strategy,
    cfg_builder,
    init_total: float,
) -> dict:
    n_assets = len(datasets)
    per_asset_cap = init_total / n_assets
    port_curve = np.zeros(len(unified_idx), dtype=float)
    trades_sum = 0
    wins_sum = 0
    gross_win = 0.0
    gross_loss = 0.0
    per_asset_summary = {}

    for sym, df in datasets.items():
        sig_full = strategy.generate_signals(df)
        mask = df["open_time"] >= eval_start
        sub_df = df.loc[mask].reset_index(drop=True)
        sub_sig = sig_full.loc[mask].reset_index(drop=True)
        if len(sub_df) < 5:
            port_curve += per_asset_cap
            continue
        cfg = cfg_builder(sym, per_asset_cap)
        wrapped = _PrecomputedStrategy(sub_sig, strategy.name, strategy.get_params())
        res = FuturesBacktester(cfg).run(sub_df, wrapped)

        eq_s = pd.Series(res.equity_curve["equity"].to_numpy(dtype=float), index=pd.DatetimeIndex(sub_df["open_time"]))
        aligned = eq_s.reindex(unified_idx).ffill().fillna(per_asset_cap).to_numpy(dtype=float)
        port_curve += aligned

        trades_sum += res.metrics.total_trades
        for tr in res.trades:
            if tr.net_pnl > 0:
                wins_sum += 1
                gross_win += tr.net_pnl
            elif tr.net_pnl < 0:
                gross_loss += abs(tr.net_pnl)

        per_asset_summary[sym] = {
            "return_pct": round(res.metrics.total_return_pct, 1),
            "mdd_pct": round(-abs(res.metrics.max_drawdown_pct), 1),
            "trades": res.metrics.total_trades,
            "win_rate_pct": round(res.metrics.win_rate_pct, 1),
        }

    st = _curve_stats(unified_idx, port_curve)
    wr = (wins_sum / trades_sum * 100.0) if trades_sum > 0 else 0.0
    pf = (gross_win / gross_loss) if gross_loss > 0 else (99.0 if gross_win > 0 else 0.0)
    st.update(
        {
            "trades": trades_sum,
            "win_rate_pct": round(wr, 1),
            "pf": round(min(pf, 99.0), 2),
            "yearly": _yearly(unified_idx, port_curve),
            "curve": _sample(port_curve),
            "dd": _sample(np.where(np.maximum.accumulate(port_curve) > 0, (port_curve - np.maximum.accumulate(port_curve)) / np.maximum.accumulate(port_curve) * 100.0, 0.0)),
            "per_asset": per_asset_summary,
        }
    )
    return st


def _bh_portfolio(datasets: dict[str, pd.DataFrame], eval_start: pd.Timestamp, unified_idx: pd.DatetimeIndex, init_total: float) -> dict:
    per_asset_cap = init_total / len(datasets)
    port_curve = np.zeros(len(unified_idx), dtype=float)
    per_asset = {}
    for sym, df in datasets.items():
        sub = df.loc[df["open_time"] >= eval_start]
        if len(sub) < 2:
            port_curve += per_asset_cap
            continue
        px = sub["close"].to_numpy(dtype=float)
        eq = per_asset_cap * (px / px[0])
        eq_s = pd.Series(eq, index=pd.DatetimeIndex(sub["open_time"]))
        aligned = eq_s.reindex(unified_idx).ffill().fillna(per_asset_cap).to_numpy(dtype=float)
        port_curve += aligned
        pk = np.maximum.accumulate(eq)
        per_asset[sym] = {
            "return_pct": round(((px[-1] / px[0]) - 1.0) * 100.0, 1),
            "mdd_pct": round(float(((eq - pk) / pk * 100.0).min()), 1),
        }
    st = _curve_stats(unified_idx, port_curve)
    st.update(
        {
            "trades": len(datasets),
            "win_rate_pct": 0.0,
            "pf": 0.0,
            "yearly": _yearly(unified_idx, port_curve),
            "curve": _sample(port_curve),
            "dd": _sample(np.where(np.maximum.accumulate(port_curve) > 0, (port_curve - np.maximum.accumulate(port_curve)) / np.maximum.accumulate(port_curve) * 100.0, 0.0)),
            "per_asset": per_asset,
        }
    )
    return st


def main() -> None:
    t0 = time.time()

    strategies_4h = {
        "m1_ribbon_fast": ("4Stoch M1 (리본 정배열·빠른청산)", FourStochRibbonStrategy(mode="ribbon_fast")),
        "m2_ribbon_trend": ("4Stoch M2 (리본 중기홀딩·D2×D1)", FourStochRibbonStrategy(mode="ribbon_trend")),
        "m3_pullback": ("4Stoch M3 (강세장 눌림목 스윙)", FourStochRibbonStrategy(mode="pullback_swing", pullback_low=40.0, pullback_overbought=80.0, pullback_lookback=30)),
        "m4_macro_cross": ("4Stoch M4 (D2×D1·D4 대추세)", FourStochRibbonStrategy(mode="macro_cross")),
        "bench_s2_crs50": ("[비교] S2 단독 (CRS 365/90 ±50)", CrsTrendStrategy(length=365, avg_length=90, neutral_zone=50.0, mode="band_breakout", exit_level=0.0, require_ma_align=True)),
        "bench_hyb_a": ("[비교] 하이브리드 A (CRS>0 + S1)", HybridCrsSmmaStrategy(crs_entry_threshold=0.0, require_crs_ema_align=False, ma_slope_bars=6, exit_mode="fast_smma")),
        "bench_hyb_c": ("[비교] 하이브리드 C (CRS±25 + 2중청산)", HybridCrsSmmaStrategy(crs_entry_threshold=25.0, require_crs_ema_align=True, ma_slope_bars=None, exit_mode="confirm_rollover")),
    }

    print("[1/4] Loading Binance Futures 4h (20 coins, warmup from 2020-05-01, parallel)...", flush=True)
    from concurrent.futures import ThreadPoolExecutor

    def _load_bf(sym: str) -> tuple[str, pd.DataFrame]:
        df, _ = fetch_futures_dataset(sym, "4h", "2020-05-01", "2026-11-25", cache_dir="data_cache")
        return sym, df

    with ThreadPoolExecutor(max_workers=6) as ex:
        bf_data = dict(ex.map(_load_bf, TOP20_SYMBOLS))

    print("[2/4] Loading Upbit KRW Spot 4h (17 coins, 2017-09 ~ 2026-11)...", flush=True)
    up_data: dict[str, pd.DataFrame] = {}
    for mkt in UPBIT_17_MARKETS:
        up_data[mkt] = fetch_upbit_krw_candles(mkt, 240, "2017-09-25T00:00:00Z", "2026-11-26T00:00:00Z")

    print("[3/4] Loading US NASDAQ TQQQ daily (2010-02-11 IPO ~ 2026-11-25)...", flush=True)
    tqqq_df = fetch_yahoo_daily("TQQQ", "2010-02-11", "2026-11-25")

    bf_eval_59 = pd.Timestamp("2021-01-01", tz="UTC")
    bf_eval_4y = pd.Timestamp("2023-01-01", tz="UTC")
    up_eval_89 = pd.Timestamp("2018-01-01", tz="UTC")
    tqqq_eval = pd.Timestamp("2015-01-02", tz="UTC")

    bf_idx_59 = pd.DatetimeIndex(bf_data["BTCUSDT"].loc[bf_data["BTCUSDT"]["open_time"] >= bf_eval_59, "open_time"])
    bf_idx_4y = pd.DatetimeIndex(bf_data["BTCUSDT"].loc[bf_data["BTCUSDT"]["open_time"] >= bf_eval_4y, "open_time"])
    up_idx_89 = pd.DatetimeIndex(up_data["KRW-BTC"].loc[up_data["KRW-BTC"]["open_time"] >= up_eval_89, "open_time"])
    tqqq_idx = pd.DatetimeIndex(tqqq_df.loc[tqqq_df["open_time"] >= tqqq_eval, "open_time"])

    payload: dict[str, object] = {
        "labels": {
            **{k: v[0] for k, v in strategies_4h.items()},
            "bh": "단순 홀딩 (Buy & Hold)",
        },
        "dates": {
            "bf_59": [bf_idx_59[i].strftime("%Y-%m-%d") for i in np.linspace(0, len(bf_idx_59) - 1, 240).astype(int)],
            "up_89": [up_idx_89[i].strftime("%Y-%m-%d") for i in np.linspace(0, len(up_idx_89) - 1, 240).astype(int)],
            "tqqq": [tqqq_idx[i].strftime("%Y-%m-%d") for i in np.linspace(0, len(tqqq_idx) - 1, 240).astype(int)],
        },
    }

    # ------------------------------------------------------------------
    # MARKET 1: Binance Futures (4h, Long/Short 1x, 50% & 100% seed)
    # ------------------------------------------------------------------
    print("[4/4] Running backtests across Futures, Spot, and TQQQ...", flush=True)
    bf_top20_res: dict[str, dict] = {}
    bf_btc_eth_res: dict[str, dict] = {}

    for pos_key, pos_pct in [("p50", 0.50), ("p100", 1.00)]:
        def _bf_cfg(sym: str, cap: float, pp: float = pos_pct) -> BacktestConfig:
            return BacktestConfig(
                symbol=sym, interval="4h", initial_capital=cap, leverage=1.0,
                position_size_pct=pp, taker_fee=0.0005, slippage_bps=2.0,
                maintenance_margin_rate=0.004, allow_long=True, allow_short=True,
                enable_funding=True,
            )

        bf_top20_res[pos_key] = {"bh": _bh_portfolio(bf_data, bf_eval_59, bf_idx_59, 1000.0)}
        for skey, (_, strat) in strategies_4h.items():
            bf_top20_res[pos_key][skey] = _run_portfolio(bf_data, bf_eval_59, bf_idx_59, strat, _bf_cfg, 1000.0)

        # BTC & ETH 4y (2023~2026, $100 start each)
        bf_btc_eth_res[pos_key] = {}
        for coin in ("BTCUSDT", "ETHUSDT"):
            sub_map = {coin: bf_data[coin]}
            bf_btc_eth_res[pos_key][coin] = {"bh": _bh_portfolio(sub_map, bf_eval_4y, bf_idx_4y, 100.0)}
            for skey, (_, strat) in strategies_4h.items():
                bf_btc_eth_res[pos_key][coin][skey] = _run_portfolio(sub_map, bf_eval_4y, bf_idx_4y, strat, _bf_cfg, 100.0)

    payload["binance_futures_top20"] = bf_top20_res
    payload["binance_futures_btc_eth"] = bf_btc_eth_res

    # ------------------------------------------------------------------
    # MARKET 2: Upbit KRW Spot (4h, Long-Only 1x, 50% & 100% seed)
    # ------------------------------------------------------------------
    up_17_res: dict[str, dict] = {}
    up_btc_eth_res: dict[str, dict] = {}
    for pos_key, pos_pct in [("p50", 0.50), ("p100", 1.00)]:
        def _up_cfg(sym: str, cap: float, pp: float = pos_pct) -> BacktestConfig:
            return BacktestConfig(
                symbol=sym, interval="4h", initial_capital=cap, leverage=1.0,
                position_size_pct=pp, taker_fee=0.0005, slippage_bps=5.0,
                maintenance_margin_rate=0.0, allow_long=True, allow_short=False,
                enable_funding=False,
            )

        up_17_res[pos_key] = {"bh": _bh_portfolio(up_data, up_eval_89, up_idx_89, 1000.0)}  # 1,000만원
        for skey, (_, strat) in strategies_4h.items():
            up_17_res[pos_key][skey] = _run_portfolio(up_data, up_eval_89, up_idx_89, strat, _up_cfg, 1000.0)

        up_btc_eth_res[pos_key] = {}
        for mkt in ("KRW-BTC", "KRW-ETH"):
            sub_map = {mkt: up_data[mkt]}
            up_btc_eth_res[pos_key][mkt] = {"bh": _bh_portfolio(sub_map, up_eval_89, up_idx_89, 100.0)}
            for skey, (_, strat) in strategies_4h.items():
                up_btc_eth_res[pos_key][mkt][skey] = _run_portfolio(sub_map, up_eval_89, up_idx_89, strat, _up_cfg, 100.0)

    payload["upbit_spot_17"] = up_17_res
    payload["upbit_spot_btc_eth"] = up_btc_eth_res

    # ------------------------------------------------------------------
    # MARKET 3: US NASDAQ TQQQ (2015-01-02 ~ 2026-11-25, 100만원 · 100% seed)
    # Test Original (676/19·38·156·500), 4h->1D US-Session (÷2), and 4h->1D 24h-Scaled (÷6)
    # ------------------------------------------------------------------
    tqqq_strats = {
        # Original bar counts (warmup from 2010-02-11: 1,231 bars before 2015-01-02!)
        "m1_orig": ("4Stoch M1 원본 (676/19·38·156·500)", FourStochRibbonStrategy(mode="ribbon_fast")),
        "m2_orig": ("4Stoch M2 원본 (리본 중기홀딩)", FourStochRibbonStrategy(mode="ribbon_trend")),
        "m3_orig": ("4Stoch M3 원본 (강세 눌림목)", FourStochRibbonStrategy(mode="pullback_swing", pullback_low=40.0, pullback_overbought=80.0, pullback_lookback=30)),
        "m4_orig": ("4Stoch M4 원본 (D2×D1 대추세)", FourStochRibbonStrategy(mode="macro_cross")),
        # US regular session 6.5h ≈ 2x 4h bars -> ÷2
        "m1_div2": ("4Stoch M1 4h환산÷2 (338/10·19·78·250)", FourStochRibbonStrategy(period_k=338, period_d3=10, period_d2=19, period_d1=78, period_d4=250, mode="ribbon_fast")),
        "m2_div2": ("4Stoch M2 4h환산÷2 (리본 중기홀딩)", FourStochRibbonStrategy(period_k=338, period_d3=10, period_d2=19, period_d1=78, period_d4=250, mode="ribbon_trend")),
        "m3_div2": ("4Stoch M3 4h환산÷2 (강세 눌림목)", FourStochRibbonStrategy(period_k=338, period_d3=10, period_d2=19, period_d1=78, period_d4=250, mode="pullback_swing", pullback_low=40.0, pullback_overbought=80.0, pullback_lookback=15)),
        "m4_div2": ("4Stoch M4 4h환산÷2 (D2×D1 대추세)", FourStochRibbonStrategy(period_k=338, period_d3=10, period_d2=19, period_d1=78, period_d4=250, mode="macro_cross")),
        # 24h 4h -> 1D calendar-day scaled -> ÷6
        "m2_div6": ("4Stoch M2 일봉환산÷6 (113/3·6·26·83)", FourStochRibbonStrategy(period_k=113, period_d3=3, period_d2=6, period_d1=26, period_d4=83, mode="ribbon_trend")),
        "m4_div6": ("4Stoch M4 일봉환산÷6 (D2×D1 대추세)", FourStochRibbonStrategy(period_k=113, period_d3=3, period_d2=6, period_d1=26, period_d4=83, mode="macro_cross")),
        # Benchmarks
        "bench_s2_crs50": ("[비교] S2 단독 (CRS 365/90 ±50)", CrsTrendStrategy(length=365, avg_length=90, neutral_zone=50.0, mode="band_breakout", exit_level=0.0, require_ma_align=True)),
        "bench_hyb_c": ("[비교] 하이브리드 C (CRS365±25 + 2중청산)", HybridCrsSmmaStrategy(crs_entry_threshold=25.0, require_crs_ema_align=True, ma_slope_bars=None, exit_mode="confirm_rollover")),
    }

    def _tqqq_cfg(sym: str, cap: float) -> BacktestConfig:
        return BacktestConfig(
            symbol=sym, interval="1d", initial_capital=cap, leverage=1.0,
            position_size_pct=1.0, taker_fee=0.0007, slippage_bps=2.0,
            maintenance_margin_rate=0.0, allow_long=True, allow_short=False,
            enable_funding=False,
        )

    tqqq_map = {"TQQQ": tqqq_df}
    tqqq_res: dict[str, dict] = {"bh": _bh_portfolio(tqqq_map, tqqq_eval, tqqq_idx, 100.0)}  # 100만원
    tqqq_labels = {"bh": "단순 홀딩 (Buy & Hold)"}
    for skey, (lbl, strat) in tqqq_strats.items():
        tqqq_labels[skey] = lbl
        r = _run_portfolio(tqqq_map, tqqq_eval, tqqq_idx, strat, _tqqq_cfg, 100.0)
        # Recompute Sharpe with 252 trading days for US equity
        tqqq_res[skey] = r
    payload["tqqq"] = tqqq_res
    payload["tqqq_labels"] = tqqq_labels

    out_path = Path("reports/four_stoch_results.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    # Print crisp console summary tables
    print(f"\nDone in {time.time() - t0:.1f}s -> saved {out_path}\n")

    def _print_table(title: str, data: dict, labels: dict, unit: str) -> None:
        print(f"=== {title} ===")
        print(f"{'Strategy':40s} | {'Final':>10s} | {'Return':>9s} | {'CAGR':>7s} | {'MDD':>8s} | {'Sharpe':>6s} | {'Calmar':>6s} | {'Trades':>6s} | {'WR':>5s} | {'PF':>5s}")
        print("-" * 126)
        for k, r in data.items():
            lbl = labels.get(k, k)
            print(
                f"{lbl:40s} | {r['final']:8.1f}{unit:2s} | {r['return_pct']:+8.1f}% | {r['cagr_pct']:+6.1f}% | "
                f"{r['mdd_pct']:7.1f}% | {r['sharpe']:6.2f} | {r['calmar']:6.2f} | {r['trades']:6d} | {r['win_rate_pct']:4.1f}% | {r['pf']:5.2f}"
            )
        print()

    _print_table("1A. Binance Futures Top-20 (4h, 2021~2026, $1,000, Seed 100%)", bf_top20_res["p100"], payload["labels"], "$")
    _print_table("1B. Binance Futures Top-20 (4h, 2021~2026, $1,000, Seed 50%)", bf_top20_res["p50"], payload["labels"], "$")
    _print_table("1C. Binance Futures BTC (4h, 2023~2026, $100, Seed 100%)", bf_btc_eth_res["p100"]["BTCUSDT"], payload["labels"], "$")
    _print_table("1D. Binance Futures ETH (4h, 2023~2026, $100, Seed 100%)", bf_btc_eth_res["p100"]["ETHUSDT"], payload["labels"], "$")
    _print_table("2A. Upbit KRW Spot 17-Coin (4h, 2018~2026, 1,000만원, Seed 100%)", up_17_res["p100"], payload["labels"], "만")
    _print_table("2B. Upbit KRW Spot 17-Coin (4h, 2018~2026, 1,000만원, Seed 50%)", up_17_res["p50"], payload["labels"], "만")
    _print_table("2C. Upbit KRW-BTC Spot (4h, 2018~2026, 100만원, Seed 100%)", up_btc_eth_res["p100"]["KRW-BTC"], payload["labels"], "만")
    _print_table("3.  US NASDAQ TQQQ (2015~2026, 100만원, Seed 100%)", tqqq_res, tqqq_labels, "만")


if __name__ == "__main__":
    main()
