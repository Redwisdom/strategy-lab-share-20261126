"""RSI Mean Reversion futures strategy."""

from __future__ import annotations

import numpy as np
import pandas as pd

from binance_lab.strategies.base import BaseStrategy


def compute_rsi(close: pd.Series, period: int = 14) -> pd.Series:
    """Wilder-smoothed Relative Strength Index (RSI)."""
    delta = close.diff()
    gain = delta.clip(lower=0.0)
    loss = (-delta).clip(lower=0.0)
    avg_gain = gain.ewm(alpha=1.0 / period, min_periods=period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1.0 / period, min_periods=period, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0.0, np.nan)
    rsi = 100.0 - (100.0 / (1.0 + rs))
    return rsi.fillna(50.0)


class RsiReversionStrategy(BaseStrategy):
    """Enter LONG when RSI < oversold, SHORT when RSI > overbought, exit on midline cross."""

    name = "rsi_reversion"
    description = "RSI 과매도 롱 / 과매수 숏 평균회귀 전략"

    def __init__(
        self,
        period: int = 14,
        oversold: float = 30.0,
        overbought: float = 70.0,
        exit_mid: float = 50.0,
    ) -> None:
        if period <= 1:
            raise ValueError("RSI period must be > 1")
        if not (0 < oversold < exit_mid < overbought < 100):
            raise ValueError("Must satisfy 0 < oversold < exit_mid < overbought < 100")
        self.period = period
        self.oversold = oversold
        self.overbought = overbought
        self.exit_mid = exit_mid

    def generate_signals(self, df: pd.DataFrame) -> pd.Series:
        rsi = compute_rsi(df["close"].astype(float), period=self.period).to_numpy()
        signals = np.zeros(len(df), dtype=int)
        state = 0

        for i in range(self.period, len(df)):
            val = rsi[i]
            if state == 0:
                if val <= self.oversold:
                    state = 1
                elif val >= self.overbought:
                    state = -1
            elif state == 1:
                if val >= self.overbought:
                    state = -1
                elif val >= self.exit_mid:
                    state = 0
            elif state == -1:
                if val <= self.oversold:
                    state = 1
                elif val <= self.exit_mid:
                    state = 0
            signals[i] = state

        return pd.Series(signals, index=df.index, dtype=int)
