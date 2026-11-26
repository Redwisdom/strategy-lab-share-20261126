"""Tests for built-in strategies, custom file loading, and interactive HTML report generation."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from binance_lab.engine import BacktestConfig, FuturesBacktester
from binance_lab.report import generate_html_report
from binance_lab.strategies import get_strategy, list_strategies


def _synthetic_ohlcv(n: int = 300) -> pd.DataFrame:
    rng = np.random.default_rng(42)
    times = pd.date_range("2026-06-01 00:00:00+00:00", periods=n, freq="1h")
    # Sinusoidal trend + noise to trigger entries and exits cleanly
    t = np.linspace(0, 6 * np.pi, n)
    close = 60_000.0 + 4_000.0 * np.sin(t) + np.cumsum(rng.normal(0, 120, size=n))
    open_ = np.roll(close, 1)
    open_[0] = close[0]
    high = np.maximum(open_, close) + rng.uniform(50, 250, size=n)
    low = np.minimum(open_, close) - rng.uniform(50, 250, size=n)
    funding = np.where(np.arange(n) % 8 == 0, 0.0001, 0.0)
    return pd.DataFrame(
        {
            "open_time": times,
            "open": open_,
            "high": high,
            "low": low,
            "close": close,
            "volume": rng.uniform(100, 1000, size=n),
            "funding_rate": funding,
        }
    )


def test_builtin_strategies_and_comparison_report(tmp_path: Path) -> None:
    df = _synthetic_ohlcv(1600)
    cfg = BacktestConfig(symbol="BTCUSDT", interval="1h", leverage=3.0)
    bt = FuturesBacktester(cfg)

    names = [name for name, _ in list_strategies()]
    assert {"ema_cross", "rsi_reversion", "donchian_breakout", "smma_ma_cross", "crs_trend"}.issubset(set(names))

    results = []
    for name in names:
        strat = get_strategy(name)
        res = bt.run(df, strat)
        assert res.metrics.total_trades > 0
        assert res.metrics.final_equity > 0
        results.append(res)

    out_html = generate_html_report(results, tmp_path / "compare.html")
    html_text = out_html.read_text(encoding="utf-8")
    assert "ema_cross" in html_text
    assert "rsi_reversion" in html_text
    assert "donchian_breakout" in html_text
    assert "equityCanvas" in html_text


def test_load_custom_template_strategy() -> None:
    repo_root = Path(__file__).resolve().parents[1]
    template_path = repo_root / "strategies_custom" / "template_strategy.py"
    strat = get_strategy(str(template_path), window=15, num_std=1.8)
    assert strat.name == "my_custom_strategy"
    df = _synthetic_ohlcv(200)
    res = FuturesBacktester(BacktestConfig(leverage=2.0)).run(df, strat)
    assert len(res.equity_curve) == len(df)


def test_smma_calculation_and_cross_strategy() -> None:
    import pytest
    from binance_lab.strategies.smma_ma_cross import SmmaMaCrossStrategy, compute_smma

    prices = pd.Series([10.0, 12.0, 14.0, 16.0, 18.0, 20.0, 22.0, 29.0])
    smma7 = compute_smma(prices, period=7)
    assert pd.isna(smma7.iloc[5])
    # First SMMA value = mean(10,12,14,16,18,20,22) = 16.0
    assert smma7.iloc[6] == pytest.approx(16.0)
    # Next SMMA value = (16.0 * 6 + 29.0) / 7 = 125 / 7
    assert smma7.iloc[7] == pytest.approx(125.0 / 7.0)

    df = _synthetic_ohlcv(300)
    strat = SmmaMaCrossStrategy(smma_period=7, ma_period=50)
    signals = strat.generate_signals(df)
    assert set(signals.unique()).issubset({-1, 0, 1})
    assert (signals == 1).any() and (signals == -1).any()


def test_smma_ma_sideways_filters() -> None:
    from binance_lab.strategies.smma_ma_cross import (
        SmmaMaCrossStrategy,
        compute_adx,
        compute_atr,
        compute_choppiness,
    )

    df = _synthetic_ohlcv(300)
    atr = compute_atr(df, period=14)
    adx = compute_adx(df, period=14)
    chop = compute_choppiness(df, period=14)

    assert (atr.dropna() > 0).all()
    assert ((adx.dropna() >= 0) & (adx.dropna() <= 100)).all()
    assert ((chop.dropna() >= 0) & (chop.dropna() <= 100)).all()

    base = SmmaMaCrossStrategy(smma_period=7, ma_period=50)
    filtered = SmmaMaCrossStrategy(
        smma_period=7,
        ma_period=50,
        adx_min=20.0,
        atr_band_mult=0.5,
        ma_slope_bars=6,
    )
    sig_base = base.generate_signals(df)
    sig_filt = filtered.generate_signals(df)
    # Filtered strategy should spend at least as much time in cash (0) as unfiltered
    assert int((sig_filt == 0).sum()) >= int((sig_base == 0).sum())


def test_crs_calculation_matches_pine_formula() -> None:
    import pytest
    from binance_lab.strategies.crs_trend import CrsTrendStrategy, compute_crs

    prices = pd.Series([100.0, 102.0, 101.0, 105.0, 103.0, 108.0, 110.0, 104.0, 99.0])
    length = 4
    crs = compute_crs(prices, length=length)

    # Naive Pine Script v3 loop verification
    for t in range(length, len(prices)):
        total = sum(prices.iloc[t] - prices.iloc[t - i] for i in range(1, length + 1))
        absolute = sum(abs(prices.iloc[t] - prices.iloc[t - i]) for i in range(1, length + 1))
        expected = (total / absolute) * 100.0 if absolute > 0 else 0.0
        assert crs.iloc[t] == pytest.approx(expected)

    # New high across window -> exactly +100
    assert crs.iloc[6] == pytest.approx(100.0)
    # New low across window -> exactly -100
    assert crs.iloc[8] == pytest.approx(-100.0)

    df = _synthetic_ohlcv(500)
    strat = CrsTrendStrategy(length=50, avg_length=15, neutral_zone=25.0, mode="cross_zone")
    sig = strat.generate_signals(df)
    assert set(sig.unique()).issubset({-1, 0, 1})
    assert (sig == 1).any() and (sig == -1).any()


def test_hybrid_crs_smma_modes() -> None:
    from binance_lab.strategies.hybrid_crs_smma import HybridCrsSmmaStrategy

    df = _synthetic_ohlcv(600)
    s_fast = HybridCrsSmmaStrategy(
        crs_length=50, crs_avg_length=15, smma_period=7, ma_period=30,
        crs_entry_threshold=0.0, exit_mode="fast_smma",
    )
    s_conf = HybridCrsSmmaStrategy(
        crs_length=50, crs_avg_length=15, smma_period=7, ma_period=30,
        crs_entry_threshold=25.0, require_crs_ema_align=True, exit_mode="confirm_rollover",
    )
    sig_fast = s_fast.generate_signals(df)
    sig_conf = s_conf.generate_signals(df)
    assert len(sig_fast) == len(df) and len(sig_conf) == len(df)
    assert set(sig_fast.unique()).issubset({-1, 0, 1})
    assert set(sig_conf.unique()).issubset({-1, 0, 1})
    assert (sig_fast == 1).any() and (sig_fast == -1).any()
    assert (sig_conf == 1).any() and (sig_conf == -1).any()


def test_four_stoch_ribbon_modes() -> None:
    from binance_lab.strategies.four_stoch_ribbon import FourStochRibbonStrategy

    df = _synthetic_ohlcv(500)
    for mode in ("ribbon_fast", "ribbon_trend", "pullback_swing", "macro_cross"):
        strat = FourStochRibbonStrategy(
            period_k=60, period_d3=5, period_d2=10, period_d1=25, period_d4=50,
            mode=mode, pullback_lookback=15,
        )
        sig = strat.generate_signals(df)
        assert len(sig) == len(df)
        assert set(sig.unique()).issubset({-1, 0, 1})
        assert (sig != 0).any(), f"Mode {mode} produced no trades"



