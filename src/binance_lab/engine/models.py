"""Data structures for Binance USD-M Futures backtesting."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

import pandas as pd

Side = Literal["LONG", "SHORT"]
ExitReason = Literal["SIGNAL", "REVERSAL", "STOP_LOSS", "TAKE_PROFIT", "LIQUIDATION", "END_OF_DATA"]


@dataclass
class BacktestConfig:
    """Configuration for a USD-M Futures isolated-margin backtest."""

    symbol: str = "BTCUSDT"
    interval: str = "1h"
    initial_capital: float = 10_000.0
    leverage: float = 3.0
    position_size_pct: float = 0.95
    taker_fee: float = 0.0005  # 0.05% Binance USD-M VIP0 Taker
    maker_fee: float = 0.0002  # 0.02% Binance USD-M VIP0 Maker
    use_maker: bool = False
    slippage_bps: float = 2.0  # 2 bps = 0.02%
    maintenance_margin_rate: float = 0.004  # 0.4% Tier 1 BTC/ETH MMR
    enable_funding: bool = True
    stop_loss_pct: float | None = None
    take_profit_pct: float | None = None
    allow_long: bool = True
    allow_short: bool = True

    def __post_init__(self) -> None:
        if self.initial_capital <= 0:
            raise ValueError("initial_capital must be positive")
        if self.leverage < 1.0:
            raise ValueError("leverage must be >= 1.0")
        if not (0.0 < self.position_size_pct <= 1.0):
            raise ValueError("position_size_pct must be in (0, 1]")
        if self.taker_fee < 0 or self.maker_fee < 0:
            raise ValueError("fee rates must be non-negative")
        if self.slippage_bps < 0:
            raise ValueError("slippage_bps must be non-negative")
        if not (0.0 <= self.maintenance_margin_rate < 1.0):
            raise ValueError("maintenance_margin_rate must be in [0, 1)")
        if self.stop_loss_pct is not None and self.stop_loss_pct <= 0:
            raise ValueError("stop_loss_pct must be positive when set")
        if self.take_profit_pct is not None and self.take_profit_pct <= 0:
            raise ValueError("take_profit_pct must be positive when set")

    @property
    def fee_rate(self) -> float:
        return self.maker_fee if self.use_maker else self.taker_fee

    @property
    def slippage_rate(self) -> float:
        return self.slippage_bps / 10_000.0


@dataclass
class Position:
    """Open isolated-margin USD-M Futures position."""

    side: Side
    entry_time: pd.Timestamp
    entry_price: float
    qty: float
    leverage: float
    initial_margin: float
    margin: float  # Current isolated margin (adjusted by funding settlements)
    entry_fee: float
    maintenance_margin_rate: float
    funding_pnl: float = 0.0
    stop_loss_price: float | None = None
    take_profit_price: float | None = None

    @property
    def direction(self) -> int:
        return 1 if self.side == "LONG" else -1

    @property
    def entry_notional(self) -> float:
        return self.qty * self.entry_price

    @property
    def liquidation_price(self) -> float:
        """Isolated margin liquidation price for USD-M linear perpetuals.

        Liquidation occurs when:
            margin + unrealized_pnl <= qty * price * mmr
        """
        mmr = self.maintenance_margin_rate
        margin_per_unit = self.margin / self.qty
        if self.side == "LONG":
            raw = (self.entry_price - margin_per_unit) / (1.0 - mmr)
            return max(0.0, raw)
        return (self.entry_price + margin_per_unit) / (1.0 + mmr)

    def unrealized_pnl(self, mark_price: float) -> float:
        return self.direction * self.qty * (mark_price - self.entry_price)

    def equity_value(self, mark_price: float) -> float:
        """Current net value locked in this isolated position (clamped >= 0)."""
        return max(0.0, self.margin + self.unrealized_pnl(mark_price))


@dataclass
class Trade:
    """Completed round-trip futures trade record."""

    side: Side
    entry_time: pd.Timestamp
    exit_time: pd.Timestamp
    entry_price: float
    exit_price: float
    qty: float
    leverage: float
    initial_margin: float
    gross_pnl: float
    fees: float
    funding_pnl: float
    net_pnl: float
    return_on_margin_pct: float
    exit_reason: ExitReason
    liquidation_price: float
    bars_held: int = 0


@dataclass
class FundingEvent:
    """Recorded funding fee settlement while holding a position."""

    timestamp: pd.Timestamp
    side: Side
    mark_price: float
    notional: float
    funding_rate: float
    cashflow: float  # Positive = received, Negative = paid


@dataclass
class MetricsSummary:
    """Aggregated performance and risk statistics for a backtest run."""

    initial_capital: float
    final_equity: float
    net_profit: float
    total_return_pct: float
    buy_and_hold_return_pct: float
    cagr_pct: float
    max_drawdown_pct: float
    sharpe_ratio: float
    sortino_ratio: float
    calmar_ratio: float
    total_trades: int
    long_trades: int
    short_trades: int
    win_rate_pct: float
    profit_factor: float
    avg_trade_pnl: float
    avg_win: float
    avg_loss: float
    best_trade_pnl: float
    worst_trade_pnl: float
    avg_bars_held: float
    total_fees: float
    total_funding_pnl: float
    gross_trading_pnl: float
    liquidation_count: int
    exposure_pct: float


@dataclass
class BacktestResult:
    """Complete output of a single strategy backtest."""

    strategy_name: str
    strategy_params: dict[str, object]
    config: BacktestConfig
    metrics: MetricsSummary
    equity_curve: pd.DataFrame  # columns: open_time, close, equity, wallet_balance, drawdown_pct, position_side, position_qty, liq_price
    trades: list[Trade] = field(default_factory=list)
    funding_events: list[FundingEvent] = field(default_factory=list)
    data_start: pd.Timestamp | None = None
    data_end: pd.Timestamp | None = None
    funding_coverage_note: str = ""
