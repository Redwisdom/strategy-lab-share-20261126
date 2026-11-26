"""EMA Crossover trend-following strategy."""

from __future__ import annotations

import pandas as pd

from binance_lab.strategies.base import BaseStrategy


class EmaCrossStrategy(BaseStrategy):
    """Go LONG when fast EMA > slow EMA, SHORT when fast EMA < slow EMA."""

    name = "ema_cross"
    description = "지수이동평균(EMA) 골든/데드 크로스 추세추종 전략"

    def __init__(self, fast_period: int = 20, slow_period: int = 60) -> None:
        if fast_period <= 0 or slow_period <= 0:
            raise ValueError("EMA periods must be positive")
        if fast_period >= slow_period:
            raise ValueError("fast_period must be smaller than slow_period")
        self.fast_period = fast_period
        self.slow_period = slow_period

    def generate_signals(self, df: pd.DataFrame) -> pd.Series:
        close = df["close"].astype(float)
        fast = close.ewm(span=self.fast_period, adjust=False).mean()
        slow = close.ewm(span=self.slow_period, adjust=False).mean()

        signals = pd.Series(0, index=df.index, dtype=int)
        valid = df.index >= self.slow_period
        signals = signals.where(~(valid & (fast > slow)), 1)
        signals = signals.where(~(valid & (fast < slow)), -1)
        return signals
