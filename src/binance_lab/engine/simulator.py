"""Isolated-margin Binance USD-M Futures bar-by-bar backtesting simulator."""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np
import pandas as pd

from binance_lab.engine.metrics import compute_metrics
from binance_lab.engine.models import (
    BacktestConfig,
    BacktestResult,
    ExitReason,
    FundingEvent,
    Position,
    Side,
    Trade,
)

if TYPE_CHECKING:
    from binance_lab.strategies.base import BaseStrategy


REQUIRED_COLUMNS = {"open_time", "open", "high", "low", "close", "volume"}


class FuturesBacktester:
    """Bar-by-bar USD-M Futures simulator with fees, slippage, leverage, liquidation, and funding."""

    def __init__(self, config: BacktestConfig | None = None) -> None:
        self.config = config or BacktestConfig()

    def run(
        self,
        df: pd.DataFrame,
        strategy: BaseStrategy,
        close_at_end: bool = True,
        funding_coverage_note: str = "",
        eval_start: pd.Timestamp | str | None = None,
    ) -> BacktestResult:
        """Execute a backtest on OHLCV (+ optional funding_rate) DataFrame.

        Execution rules (zero lookahead):
        - Strategy produces target position series at bar `i` close: `+1` (LONG), `-1` (SHORT), `0` (FLAT).
        - If `eval_start` is provided, indicators/signals are computed on the full DataFrame
          (for clean indicator warmup) and simulation starts at `open_time >= eval_start`.
        - Pending signal from bar `i - 1` executes at bar `i` open (with slippage and fees).
        - Funding rate (column `funding_rate`, if present) settles at bar `i` open for any open position.
        - Intrabar risk checks run in conservative order: Liquidation -> Stop Loss -> Take Profit.
        """
        missing = REQUIRED_COLUMNS - set(df.columns)
        if missing:
            raise ValueError(f"Input DataFrame missing required columns: {sorted(missing)}")
        if df.empty:
            raise ValueError("Input DataFrame is empty")

        data = df.sort_values("open_time").reset_index(drop=True).copy()
        if not pd.api.types.is_datetime64_any_dtype(data["open_time"]):
            data["open_time"] = pd.to_datetime(data["open_time"], utc=True)

        raw_signals = strategy.generate_signals(data)
        if len(raw_signals) != len(data):
            raise ValueError(
                f"Strategy '{strategy.name}' returned {len(raw_signals)} signals for {len(data)} bars"
            )
        signals = pd.Series(raw_signals).fillna(0).astype(int).to_numpy()
        signals = np.clip(signals, -1, 1)

        if eval_start is not None:
            start_ts = pd.Timestamp(eval_start)
            if start_ts.tzinfo is None:
                start_ts = start_ts.tz_localize("UTC")
            mask = (data["open_time"] >= start_ts).to_numpy()
            if not mask.any():
                raise ValueError(f"No bars on or after eval_start={start_ts}")
            data = data.loc[mask].reset_index(drop=True)
            signals = signals[mask]

        has_funding_col = "funding_rate" in data.columns
        funding_rates = (
            data["funding_rate"].fillna(0.0).astype(float).to_numpy()
            if has_funding_col
            else np.zeros(len(data), dtype=float)
        )

        cfg = self.config
        wallet_balance = float(cfg.initial_capital)
        position: Position | None = None
        entry_bar_idx: int = -1
        pending_target: int | None = None
        blocked_direction: int | None = None

        trades: list[Trade] = []
        funding_events: list[FundingEvent] = []
        equity_rows: list[dict[str, object]] = []

        open_times = data["open_time"].tolist()
        opens = data["open"].astype(float).to_numpy()
        highs = data["high"].astype(float).to_numpy()
        lows = data["low"].astype(float).to_numpy()
        closes = data["close"].astype(float).to_numpy()

        def apply_slippage(price: float, is_buy: bool) -> float:
            slip = cfg.slippage_rate
            return price * (1.0 + slip) if is_buy else price * (1.0 - slip)

        def open_position(side: Side, bar_idx: int, raw_price: float) -> Position | None:
            nonlocal wallet_balance, entry_bar_idx
            if wallet_balance <= 1e-8 or raw_price <= 0:
                return None
            allocated = wallet_balance * cfg.position_size_pct
            if allocated <= 1e-8:
                return None

            is_buy = side == "LONG"
            fill_price = apply_slippage(raw_price, is_buy=is_buy)
            # allocated = initial_margin + entry_fee = notional * (1/leverage + fee_rate)
            notional = allocated / ((1.0 / cfg.leverage) + cfg.fee_rate)
            qty = notional / fill_price
            initial_margin = notional / cfg.leverage
            entry_fee = notional * cfg.fee_rate

            wallet_balance -= initial_margin + entry_fee
            if abs(wallet_balance) < 1e-10:
                wallet_balance = 0.0

            sl_price: float | None = None
            tp_price: float | None = None
            if cfg.stop_loss_pct is not None:
                sl_price = (
                    fill_price * (1.0 - cfg.stop_loss_pct)
                    if side == "LONG"
                    else fill_price * (1.0 + cfg.stop_loss_pct)
                )
            if cfg.take_profit_pct is not None:
                tp_price = (
                    fill_price * (1.0 + cfg.take_profit_pct)
                    if side == "LONG"
                    else fill_price * (1.0 - cfg.take_profit_pct)
                )

            entry_bar_idx = bar_idx
            return Position(
                side=side,
                entry_time=open_times[bar_idx],
                entry_price=fill_price,
                qty=qty,
                leverage=cfg.leverage,
                initial_margin=initial_margin,
                margin=initial_margin,
                entry_fee=entry_fee,
                maintenance_margin_rate=cfg.maintenance_margin_rate,
                funding_pnl=0.0,
                stop_loss_price=sl_price,
                take_profit_price=tp_price,
            )

        def close_position(
            pos: Position,
            bar_idx: int,
            raw_exit_price: float,
            reason: ExitReason,
            apply_exit_slippage: bool = True,
        ) -> None:
            nonlocal wallet_balance, position, blocked_direction
            is_buy_to_close = pos.side == "SHORT"
            exit_price = (
                apply_slippage(raw_exit_price, is_buy=is_buy_to_close)
                if apply_exit_slippage
                else raw_exit_price
            )
            gross_pnl = pos.unrealized_pnl(exit_price)
            exit_fee = pos.qty * exit_price * cfg.fee_rate
            total_fees = pos.entry_fee + exit_fee

            released = pos.margin + gross_pnl - exit_fee
            if released < 0.0:
                # Isolated margin caps loss at allocated margin; remaining wallet stays safe
                released = 0.0
            wallet_balance += released

            net_pnl = released - (pos.initial_margin + pos.entry_fee)
            rom_pct = (net_pnl / pos.initial_margin) * 100.0 if pos.initial_margin > 0 else 0.0

            trades.append(
                Trade(
                    side=pos.side,
                    entry_time=pos.entry_time,
                    exit_time=open_times[bar_idx],
                    entry_price=pos.entry_price,
                    exit_price=exit_price,
                    qty=pos.qty,
                    leverage=pos.leverage,
                    initial_margin=pos.initial_margin,
                    gross_pnl=gross_pnl,
                    fees=total_fees,
                    funding_pnl=pos.funding_pnl,
                    net_pnl=net_pnl,
                    return_on_margin_pct=rom_pct,
                    exit_reason=reason,
                    liquidation_price=pos.liquidation_price,
                    bars_held=max(0, bar_idx - entry_bar_idx),
                )
            )
            if reason in ("STOP_LOSS", "TAKE_PROFIT"):
                blocked_direction = pos.direction
            position = None

        def liquidate_position(pos: Position, bar_idx: int, liq_exec_price: float) -> None:
            nonlocal position, blocked_direction
            gross_pnl = pos.unrealized_pnl(liq_exec_price)
            # In isolated margin liquidation, entire isolated margin is forfeited (residual goes to clearance/insurance fund)
            liq_clearance_fee = max(0.0, pos.margin + gross_pnl)
            total_fees = pos.entry_fee + liq_clearance_fee
            net_pnl = -(pos.initial_margin + pos.entry_fee)
            rom_pct = (net_pnl / pos.initial_margin) * 100.0 if pos.initial_margin > 0 else -100.0

            trades.append(
                Trade(
                    side=pos.side,
                    entry_time=pos.entry_time,
                    exit_time=open_times[bar_idx],
                    entry_price=pos.entry_price,
                    exit_price=liq_exec_price,
                    qty=pos.qty,
                    leverage=pos.leverage,
                    initial_margin=pos.initial_margin,
                    gross_pnl=gross_pnl,
                    fees=total_fees,
                    funding_pnl=pos.funding_pnl,
                    net_pnl=net_pnl,
                    return_on_margin_pct=rom_pct,
                    exit_reason="LIQUIDATION",
                    liquidation_price=liq_exec_price,
                    bars_held=max(0, bar_idx - entry_bar_idx),
                )
            )
            blocked_direction = pos.direction
            position = None

        def normalize_target(sig: int) -> int:
            if sig > 0 and not cfg.allow_long:
                return 0
            if sig < 0 and not cfg.allow_short:
                return 0
            return sig

        n_bars = len(data)
        for i in range(n_bars):
            bar_open = float(opens[i])
            bar_high = float(highs[i])
            bar_low = float(lows[i])
            bar_close = float(closes[i])
            bar_time = open_times[i]

            # 1. Execute pending signal from previous bar's close at current bar open
            if pending_target is not None:
                target = normalize_target(pending_target)
                if blocked_direction is not None:
                    if target == blocked_direction:
                        target = 0
                    else:
                        blocked_direction = None

                current_dir = position.direction if position is not None else 0
                if target != current_dir:
                    if position is not None:
                        reason: ExitReason = "REVERSAL" if target != 0 else "SIGNAL"
                        close_position(position, i, bar_open, reason=reason, apply_exit_slippage=True)
                    if target != 0:
                        new_side: Side = "LONG" if target > 0 else "SHORT"
                        position = open_position(new_side, i, bar_open)
                pending_target = None

            # 2. Apply funding rate settlement at bar open (matches Binance 00:00/08:00/16:00 UTC)
            if cfg.enable_funding and position is not None:
                rate = float(funding_rates[i])
                if rate != 0.0:
                    notional = position.qty * bar_open
                    # Positive rate: LONG pays SHORT; negative rate: SHORT pays LONG
                    cashflow = -position.direction * notional * rate
                    position.margin += cashflow
                    position.funding_pnl += cashflow
                    funding_events.append(
                        FundingEvent(
                            timestamp=bar_time,
                            side=position.side,
                            mark_price=bar_open,
                            notional=notional,
                            funding_rate=rate,
                            cashflow=cashflow,
                        )
                    )
                    # Check if funding deduction pushes isolated margin below maintenance margin
                    mm_required = notional * cfg.maintenance_margin_rate
                    if position.margin + position.unrealized_pnl(bar_open) <= mm_required:
                        liquidate_position(position, i, bar_open)

            # 3. Intrabar risk checks (conservative priority: Liquidation -> Stop Loss -> Take Profit)
            if position is not None:
                liq_price = position.liquidation_price
                is_liq = (
                    (position.side == "LONG" and bar_low <= liq_price)
                    or (position.side == "SHORT" and bar_high >= liq_price)
                )
                if is_liq:
                    # If bar opened beyond liquidation price (gap), execute at open; otherwise at liq_price
                    if position.side == "LONG":
                        exec_liq = min(bar_open, liq_price)
                    else:
                        exec_liq = max(bar_open, liq_price)
                    liquidate_position(position, i, exec_liq)

            if position is not None and position.stop_loss_price is not None:
                sl = position.stop_loss_price
                hit_sl = (
                    (position.side == "LONG" and bar_low <= sl)
                    or (position.side == "SHORT" and bar_high >= sl)
                )
                if hit_sl:
                    trigger_px = min(bar_open, sl) if position.side == "LONG" else max(bar_open, sl)
                    close_position(position, i, trigger_px, reason="STOP_LOSS", apply_exit_slippage=True)

            if position is not None and position.take_profit_price is not None:
                tp = position.take_profit_price
                hit_tp = (
                    (position.side == "LONG" and bar_high >= tp)
                    or (position.side == "SHORT" and bar_low <= tp)
                )
                if hit_tp:
                    trigger_px = max(bar_open, tp) if position.side == "LONG" else min(bar_open, tp)
                    close_position(position, i, trigger_px, reason="TAKE_PROFIT", apply_exit_slippage=False)

            # 4. Close open position on the very last bar if requested
            if i == n_bars - 1 and close_at_end and position is not None:
                close_position(position, i, bar_close, reason="END_OF_DATA", apply_exit_slippage=True)

            # 5. Record mark-to-market snapshot at bar close
            pos_equity = position.equity_value(bar_close) if position is not None else 0.0
            total_equity = wallet_balance + pos_equity
            equity_rows.append(
                {
                    "open_time": bar_time,
                    "open": bar_open,
                    "high": bar_high,
                    "low": bar_low,
                    "close": bar_close,
                    "equity": total_equity,
                    "wallet_balance": wallet_balance,
                    "position_side": position.side if position is not None else "FLAT",
                    "position_qty": position.qty if position is not None else 0.0,
                    "liq_price": position.liquidation_price if position is not None else np.nan,
                    "funding_rate": float(funding_rates[i]),
                }
            )

            # 6. Queue signal from bar `i` close to execute on bar `i + 1` open
            pending_target = int(signals[i])

        equity_df = pd.DataFrame(equity_rows)
        running_peak = equity_df["equity"].cummax()
        equity_df["drawdown_pct"] = np.where(
            running_peak > 0,
            ((equity_df["equity"] - running_peak) / running_peak) * 100.0,
            0.0,
        )

        metrics = compute_metrics(
            initial_capital=cfg.initial_capital,
            equity_curve=equity_df,
            trades=trades,
            funding_events=funding_events,
        )

        return BacktestResult(
            strategy_name=strategy.name,
            strategy_params=strategy.get_params(),
            config=cfg,
            metrics=metrics,
            equity_curve=equity_df,
            trades=trades,
            funding_events=funding_events,
            data_start=open_times[0],
            data_end=open_times[-1],
            funding_coverage_note=funding_coverage_note,
        )
