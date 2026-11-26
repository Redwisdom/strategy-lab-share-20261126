"""Unit tests for the USD-M Futures isolated-margin simulator."""

from __future__ import annotations

import pandas as pd
import pytest

from binance_lab.engine import BacktestConfig, FuturesBacktester
from binance_lab.strategies.base import BaseStrategy


class StaticSignalStrategy(BaseStrategy):
    name = "static_signal"

    def __init__(self, signals: list[int]) -> None:
        self._signals = signals

    def generate_signals(self, df: pd.DataFrame) -> pd.Series:
        return pd.Series(self._signals, index=df.index, dtype=int)


def _make_df(rows: list[dict[str, float]]) -> pd.DataFrame:
    times = pd.date_range("2026-01-01 00:00:00+00:00", periods=len(rows), freq="1h")
    records = []
    for t, r in zip(times, rows):
        records.append(
            {
                "open_time": t,
                "open": r["open"],
                "high": r.get("high", max(r["open"], r["close"])),
                "low": r.get("low", min(r["open"], r["close"])),
                "close": r["close"],
                "volume": r.get("volume", 100.0),
                "funding_rate": r.get("funding_rate", 0.0),
            }
        )
    return pd.DataFrame(records)


def test_no_lookahead_and_exact_long_pnl_with_fees_and_slippage() -> None:
    # Signal +1 on bar 0 close -> executes at bar 1 open (100.0)
    # Signal  0 on bar 1 close -> closes at bar 2 open (110.0)
    df = _make_df(
        [
            {"open": 95.0, "close": 98.0},
            {"open": 100.0, "close": 105.0},
            {"open": 110.0, "close": 112.0},
        ]
    )
    cfg = BacktestConfig(
        initial_capital=1000.0,
        leverage=2.0,
        position_size_pct=1.0,
        taker_fee=0.001,  # 0.1%
        slippage_bps=10.0,  # 0.1%
        enable_funding=False,
    )
    res = FuturesBacktester(cfg).run(df, StaticSignalStrategy([1, 0, 0]))

    assert len(res.trades) == 1
    t = res.trades[0]
    assert t.side == "LONG"
    assert t.entry_time == df["open_time"].iloc[1]
    assert t.exit_time == df["open_time"].iloc[2]
    assert t.entry_price == pytest.approx(100.0 * 1.001)
    assert t.exit_price == pytest.approx(110.0 * 0.999)
    # Exact accounting invariant: initial_capital + sum(net_pnl) == final_equity
    assert cfg.initial_capital + t.net_pnl == pytest.approx(res.metrics.final_equity)
    assert t.gross_pnl - t.fees + t.funding_pnl == pytest.approx(t.net_pnl)


def test_maker_fee_reduces_costs_versus_taker_fee() -> None:
    df = _make_df(
        [
            {"open": 100.0, "close": 100.0},
            {"open": 100.0, "close": 105.0},
            {"open": 105.0, "close": 105.0},
        ]
    )
    strat = StaticSignalStrategy([1, 0, 0])
    res_taker = FuturesBacktester(
        BacktestConfig(initial_capital=1000.0, leverage=3.0, taker_fee=0.0005, maker_fee=0.0002, use_maker=False, slippage_bps=0.0)
    ).run(df, strat)
    res_maker = FuturesBacktester(
        BacktestConfig(initial_capital=1000.0, leverage=3.0, taker_fee=0.0005, maker_fee=0.0002, use_maker=True, slippage_bps=0.0)
    ).run(df, strat)

    assert res_maker.metrics.total_fees < res_taker.metrics.total_fees
    assert res_maker.metrics.final_equity > res_taker.metrics.final_equity


def test_isolated_long_liquidation_preserves_unallocated_wallet() -> None:
    # 10x long entered at 100.0 with MMR=0.004 -> liq_price = (100 - 10) / (1 - 0.004) = 90.3614...
    # Bar 2 drops intrabar to low=89.0 -> must liquidate!
    # position_size_pct=0.5 -> 500 USDT allocated, 500 USDT remains untouched in wallet.
    df = _make_df(
        [
            {"open": 100.0, "close": 100.0},
            {"open": 100.0, "high": 101.0, "low": 99.0, "close": 99.5},
            {"open": 99.0, "high": 99.5, "low": 89.0, "close": 95.0},
            {"open": 95.0, "close": 96.0},
        ]
    )
    cfg = BacktestConfig(
        initial_capital=1000.0,
        leverage=10.0,
        position_size_pct=0.5,
        taker_fee=0.0,
        slippage_bps=0.0,
        maintenance_margin_rate=0.004,
        enable_funding=False,
    )
    res = FuturesBacktester(cfg).run(df, StaticSignalStrategy([1, 1, 1, 0]))

    assert res.metrics.liquidation_count == 1
    assert len(res.trades) == 1
    t = res.trades[0]
    assert t.exit_reason == "LIQUIDATION"
    assert t.liquidation_price == pytest.approx(90.0 / 0.996, rel=1e-4)
    # Isolated margin loss capped at 500; unallocated 500 stays safe
    assert res.metrics.final_equity == pytest.approx(500.0)
    assert cfg.initial_capital + t.net_pnl == pytest.approx(res.metrics.final_equity)
    assert t.gross_pnl - t.fees + t.funding_pnl == pytest.approx(t.net_pnl)


def test_isolated_short_liquidation() -> None:
    # 10x short entered at 100.0 with MMR=0.004 -> liq_price = (100 + 10) / (1 + 0.004) = 109.5617...
    df = _make_df(
        [
            {"open": 100.0, "close": 100.0},
            {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5},
            {"open": 101.0, "high": 111.0, "low": 100.0, "close": 105.0},
        ]
    )
    cfg = BacktestConfig(
        initial_capital=1000.0,
        leverage=10.0,
        position_size_pct=0.8,
        taker_fee=0.0,
        slippage_bps=0.0,
        maintenance_margin_rate=0.004,
        enable_funding=False,
    )
    res = FuturesBacktester(cfg).run(df, StaticSignalStrategy([-1, -1, 0]))

    assert res.metrics.liquidation_count == 1
    assert res.trades[0].exit_reason == "LIQUIDATION"
    assert res.trades[0].liquidation_price == pytest.approx(110.0 / 1.004, rel=1e-4)
    assert res.metrics.final_equity == pytest.approx(200.0)


def test_funding_rate_sign_for_long_and_short() -> None:
    # Bar 1 enters at 100.0 with 5x leverage on 1000 USDT -> notional = 5000 USDT
    # Bar 2 settles funding_rate = +0.001 (0.1%) at open=100.0 -> notional=5000 -> cashflow = +-5.0 USDT
    # Bar 3 settles funding_rate = -0.0004 at open=100.0 -> cashflow = -+2.0 USDT
    # Net funding: LONG pays 5.0 and receives 2.0 => -3.0 USDT; SHORT receives 5.0 and pays 2.0 => +3.0 USDT
    df = _make_df(
        [
            {"open": 100.0, "close": 100.0, "funding_rate": 0.0},
            {"open": 100.0, "close": 100.0, "funding_rate": 0.0},
            {"open": 100.0, "close": 100.0, "funding_rate": 0.001},
            {"open": 100.0, "close": 100.0, "funding_rate": -0.0004},
            {"open": 100.0, "close": 100.0, "funding_rate": 0.0},
        ]
    )
    cfg = BacktestConfig(
        initial_capital=1000.0,
        leverage=5.0,
        position_size_pct=1.0,
        taker_fee=0.0,
        slippage_bps=0.0,
        enable_funding=True,
    )
    res_long = FuturesBacktester(cfg).run(df, StaticSignalStrategy([1, 1, 1, 0, 0]))
    res_short = FuturesBacktester(cfg).run(df, StaticSignalStrategy([-1, -1, -1, 0, 0]))

    assert res_long.metrics.total_funding_pnl == pytest.approx(-3.0)
    assert res_long.metrics.final_equity == pytest.approx(997.0)
    assert res_short.metrics.total_funding_pnl == pytest.approx(3.0)
    assert res_short.metrics.final_equity == pytest.approx(1003.0)


def test_stop_loss_and_take_profit_execution() -> None:
    df = _make_df(
        [
            {"open": 100.0, "close": 100.0},
            {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0},
            {"open": 100.0, "high": 106.0, "low": 99.5, "close": 104.0},
        ]
    )
    cfg = BacktestConfig(
        initial_capital=1000.0,
        leverage=2.0,
        position_size_pct=1.0,
        taker_fee=0.0,
        slippage_bps=0.0,
        take_profit_pct=0.05,  # TP at 105
        stop_loss_pct=0.03,
        enable_funding=False,
    )
    res = FuturesBacktester(cfg).run(df, StaticSignalStrategy([1, 1, 1]))
    assert len(res.trades) == 1
    assert res.trades[0].exit_reason == "TAKE_PROFIT"
    assert res.trades[0].exit_price == pytest.approx(105.0)
    assert res.metrics.final_equity == pytest.approx(1100.0)


def test_eval_start_uses_warmup_bars_without_trading_early() -> None:
    df = _make_df(
        [
            {"open": 100.0, "close": 100.0},
            {"open": 100.0, "close": 102.0},
            {"open": 102.0, "close": 104.0},
            {"open": 104.0, "close": 108.0},
            {"open": 108.0, "close": 110.0},
        ]
    )
    cfg = BacktestConfig(initial_capital=100.0, leverage=1.0, position_size_pct=0.5, taker_fee=0.0, slippage_bps=0.0)
    # Signal flips to +1 on bar 2 (02:00 UTC), which is the first eval bar -> enters on bar 3 (03:00 UTC)
    res = FuturesBacktester(cfg).run(
        df,
        StaticSignalStrategy([1, 1, 1, 0, 0]),
        eval_start="2026-01-01 02:00:00+00:00",
    )
    assert len(res.equity_curve) == 3
    assert res.data_start == df["open_time"].iloc[2]
    assert len(res.trades) == 1
    assert res.trades[0].entry_time == df["open_time"].iloc[3]

