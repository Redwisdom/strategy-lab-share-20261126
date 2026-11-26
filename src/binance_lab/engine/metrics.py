"""Performance and risk metric calculations for futures backtests."""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

from binance_lab.engine.models import FundingEvent, MetricsSummary, Trade

SECONDS_PER_YEAR = 365.25 * 24.0 * 3600.0


def _infer_periods_per_year(timestamps: pd.Series) -> float:
    if len(timestamps) < 2:
        return 365.25
    diffs = timestamps.diff().dropna().dt.total_seconds()
    positive_diffs = diffs[diffs > 0]
    if positive_diffs.empty:
        return 365.25
    median_sec = float(positive_diffs.median())
    return SECONDS_PER_YEAR / median_sec


def compute_metrics(
    initial_capital: float,
    equity_curve: pd.DataFrame,
    trades: list[Trade],
    funding_events: list[FundingEvent],
) -> MetricsSummary:
    """Compute comprehensive return, risk, and cost metrics from backtest outputs."""
    if equity_curve.empty:
        return MetricsSummary(
            initial_capital=initial_capital,
            final_equity=initial_capital,
            net_profit=0.0,
            total_return_pct=0.0,
            buy_and_hold_return_pct=0.0,
            cagr_pct=0.0,
            max_drawdown_pct=0.0,
            sharpe_ratio=0.0,
            sortino_ratio=0.0,
            calmar_ratio=0.0,
            total_trades=0,
            long_trades=0,
            short_trades=0,
            win_rate_pct=0.0,
            profit_factor=0.0,
            avg_trade_pnl=0.0,
            avg_win=0.0,
            avg_loss=0.0,
            best_trade_pnl=0.0,
            worst_trade_pnl=0.0,
            avg_bars_held=0.0,
            total_fees=0.0,
            total_funding_pnl=0.0,
            gross_trading_pnl=0.0,
            liquidation_count=0,
            exposure_pct=0.0,
        )

    final_equity = float(equity_curve["equity"].iloc[-1])
    net_profit = final_equity - initial_capital
    total_return_pct = (net_profit / initial_capital) * 100.0

    first_close = float(equity_curve["close"].iloc[0])
    last_close = float(equity_curve["close"].iloc[-1])
    buy_and_hold_return_pct = ((last_close / first_close) - 1.0) * 100.0 if first_close > 0 else 0.0

    # CAGR (computed in log-space to avoid float overflow on short windows)
    t0 = equity_curve["open_time"].iloc[0]
    t1 = equity_curve["open_time"].iloc[-1]
    elapsed_days = (t1 - t0).total_seconds() / 86400.0
    if elapsed_days >= 1.0 and final_equity > 0:
        log_growth = math.log(final_equity / initial_capital) * (365.25 / elapsed_days)
        log_growth = max(-50.0, min(15.0, log_growth))
        cagr_pct = math.expm1(log_growth) * 100.0
    elif final_equity <= 0:
        cagr_pct = -100.0
    else:
        cagr_pct = total_return_pct

    # Max drawdown (positive magnitude in %)
    max_drawdown_pct = float(abs(equity_curve["drawdown_pct"].min()))

    # Bar-by-bar returns for Sharpe & Sortino
    eq_series = equity_curve["equity"].astype(float)
    bar_returns = eq_series.pct_change().replace([np.inf, -np.inf], np.nan).dropna()
    periods_per_year = _infer_periods_per_year(equity_curve["open_time"])

    if len(bar_returns) >= 2 and bar_returns.std(ddof=1) > 0:
        mean_r = float(bar_returns.mean())
        std_r = float(bar_returns.std(ddof=1))
        sharpe_ratio = (mean_r / std_r) * math.sqrt(periods_per_year)
    else:
        sharpe_ratio = 0.0

    downside = bar_returns[bar_returns < 0]
    if len(downside) >= 2:
        downside_dev = float(np.sqrt(np.mean(np.square(downside))))
        sortino_ratio = (float(bar_returns.mean()) / downside_dev) * math.sqrt(periods_per_year) if downside_dev > 0 else 0.0
    else:
        sortino_ratio = 0.0

    calmar_ratio = (cagr_pct / max_drawdown_pct) if max_drawdown_pct > 0 else 0.0

    # Trade stats
    total_trades = len(trades)
    long_trades = sum(1 for t in trades if t.side == "LONG")
    short_trades = sum(1 for t in trades if t.side == "SHORT")
    wins = [t.net_pnl for t in trades if t.net_pnl > 0]
    losses = [t.net_pnl for t in trades if t.net_pnl <= 0]

    win_rate_pct = (len(wins) / total_trades * 100.0) if total_trades > 0 else 0.0
    sum_wins = sum(wins)
    sum_losses_abs = abs(sum(losses))
    if sum_losses_abs > 0:
        profit_factor = sum_wins / sum_losses_abs
    elif sum_wins > 0:
        profit_factor = float("inf")
    else:
        profit_factor = 0.0

    avg_trade_pnl = (sum(t.net_pnl for t in trades) / total_trades) if total_trades > 0 else 0.0
    avg_win = (sum_wins / len(wins)) if wins else 0.0
    avg_loss = (sum(losses) / len(losses)) if losses else 0.0
    best_trade_pnl = max((t.net_pnl for t in trades), default=0.0)
    worst_trade_pnl = min((t.net_pnl for t in trades), default=0.0)
    avg_bars_held = (sum(t.bars_held for t in trades) / total_trades) if total_trades > 0 else 0.0

    total_fees = sum(t.fees for t in trades)
    total_funding_pnl = sum(f.cashflow for f in funding_events)
    gross_trading_pnl = sum(t.gross_pnl for t in trades)
    liquidation_count = sum(1 for t in trades if t.exit_reason == "LIQUIDATION")

    in_position_bars = int((equity_curve["position_side"] != "FLAT").sum())
    exposure_pct = (in_position_bars / len(equity_curve)) * 100.0

    return MetricsSummary(
        initial_capital=initial_capital,
        final_equity=final_equity,
        net_profit=net_profit,
        total_return_pct=total_return_pct,
        buy_and_hold_return_pct=buy_and_hold_return_pct,
        cagr_pct=cagr_pct,
        max_drawdown_pct=max_drawdown_pct,
        sharpe_ratio=sharpe_ratio,
        sortino_ratio=sortino_ratio,
        calmar_ratio=calmar_ratio,
        total_trades=total_trades,
        long_trades=long_trades,
        short_trades=short_trades,
        win_rate_pct=win_rate_pct,
        profit_factor=profit_factor,
        avg_trade_pnl=avg_trade_pnl,
        avg_win=avg_win,
        avg_loss=avg_loss,
        best_trade_pnl=best_trade_pnl,
        worst_trade_pnl=worst_trade_pnl,
        avg_bars_held=avg_bars_held,
        total_fees=total_fees,
        total_funding_pnl=total_funding_pnl,
        gross_trading_pnl=gross_trading_pnl,
        liquidation_count=liquidation_count,
        exposure_pct=exposure_pct,
    )
