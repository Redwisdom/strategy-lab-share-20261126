"""Donchian Channel Breakout (Turtle-style) futures strategy."""

from __future__ import annotations

import numpy as np
import pandas as pd

from binance_lab.strategies.base import BaseStrategy


class DonchianBreakoutStrategy(BaseStrategy):
    """Breakout above N-bar high -> LONG; below N-bar low -> SHORT; exit on M-bar channel."""

    name = "donchian_breakout"
    description = "돈치안 채널 돌파(터틀) 추세추종 전략"

    def __init__(self, entry_period: int = 24, exit_period: int = 12) -> None:
        if entry_period <= 1 or exit_period <= 1:
            raise ValueError("entry_period and exit_period must be > 1")
        self.entry_period = entry_period
        self.exit_period = exit_period

    def generate_signals(self, df: pd.DataFrame) -> pd.Series:
        high = df["high"].astype(float)
        low = df["low"].astype(float)
        close = df["close"].astype(float).to_numpy()

        # Shift by 1 so the channel uses strictly prior bars (no self-inclusion)
        entry_high = high.rolling(self.entry_period).max().shift(1).to_numpy()
        entry_low = low.rolling(self.entry_period).min().shift(1).to_numpy()
        exit_low = low.rolling(self.exit_period).min().shift(1).to_numpy()
        exit_high = high.rolling(self.exit_period).max().shift(1).to_numpy()

        signals = np.zeros(len(df), dtype=int)
        state = 0
        warmup = max(self.entry_period, self.exit_period)

        for i in range(warmup, len(df)):
            c = close[i]
            if state == 0:
                if c > entry_high[i]:
                    state = 1
                elif c < entry_low[i]:
                    state = -1
            elif state == 1:
                if c < entry_low[i]:
                    state = -1
                elif c < exit_low[i]:
                    state = 0
            elif state == -1:
                if c > entry_high[i]:
                    state = 1
                elif c > exit_high[i]:
                    state = 0
            signals[i] = state

        return pd.Series(signals, index=df.index, dtype=int)
