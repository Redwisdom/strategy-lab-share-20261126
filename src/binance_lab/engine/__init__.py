"""Futures backtesting engine package."""

from binance_lab.engine.metrics import compute_metrics
from binance_lab.engine.models import (
    BacktestConfig,
    BacktestResult,
    FundingEvent,
    MetricsSummary,
    Position,
    Trade,
)
from binance_lab.engine.simulator import FuturesBacktester

__all__ = [
    "BacktestConfig",
    "BacktestResult",
    "FundingEvent",
    "FuturesBacktester",
    "MetricsSummary",
    "Position",
    "Trade",
    "compute_metrics",
]
