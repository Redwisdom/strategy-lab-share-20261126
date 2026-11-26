"""SMMA(7) / MA(50) Golden Cross & Dead Cross strategy with optional sideways-market filters."""

from __future__ import annotations

import numpy as np
import pandas as pd

from binance_lab.strategies.base import BaseStrategy


def compute_smma(close: pd.Series, period: int = 7) -> pd.Series:
    """TradingView-standard Smoothed Moving Average (SMMA / Wilder RMA).

    Initialized with the simple moving average of the first `period` bars:
        SMMA[period - 1] = mean(close[:period])
        SMMA[i] = (SMMA[i - 1] * (period - 1) + close[i]) / period
    """
    if period <= 0:
        raise ValueError("SMMA period must be positive")
    values = close.astype(float).to_numpy()
    out = np.full(len(values), np.nan, dtype=float)
    if len(values) < period:
        return pd.Series(out, index=close.index)

    out[period - 1] = float(np.mean(values[:period]))
    alpha = 1.0 / period
    for i in range(period, len(values)):
        out[i] = out[i - 1] * (1.0 - alpha) + values[i] * alpha
    return pd.Series(out, index=close.index)


def compute_atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    """Wilder-smoothed Average True Range (ATR)."""
    high = df["high"].astype(float)
    low = df["low"].astype(float)
    prev_close = df["close"].astype(float).shift(1)
    tr = pd.concat(
        [
            high - low,
            (high - prev_close).abs(),
            (low - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    return compute_smma(tr.fillna(high - low), period=period)


def compute_adx(df: pd.DataFrame, period: int = 14) -> pd.Series:
    """Wilder-smoothed Average Directional Index (ADX), matching TradingView `ta.dmi`."""
    high = df["high"].astype(float)
    low = df["low"].astype(float)
    up_move = high.diff()
    down_move = -low.diff()

    plus_dm = pd.Series(
        np.where((up_move > down_move) & (up_move > 0), up_move, 0.0),
        index=df.index,
    )
    minus_dm = pd.Series(
        np.where((down_move > up_move) & (down_move > 0), down_move, 0.0),
        index=df.index,
    )

    atr = compute_atr(df, period=period)
    smooth_plus = compute_smma(plus_dm, period=period)
    smooth_minus = compute_smma(minus_dm, period=period)

    plus_di = 100.0 * (smooth_plus / atr.replace(0.0, np.nan))
    minus_di = 100.0 * (smooth_minus / atr.replace(0.0, np.nan))
    dx = 100.0 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0.0, np.nan)
    return compute_smma(dx.fillna(0.0), period=period)


def compute_choppiness(df: pd.DataFrame, period: int = 14) -> pd.Series:
    """Choppiness Index (CHOP): high (~61.8+) = sideways chop, low (~38.2-) = strong trend."""
    high = df["high"].astype(float)
    low = df["low"].astype(float)
    prev_close = df["close"].astype(float).shift(1)
    tr = pd.concat(
        [
            high - low,
            (high - prev_close).abs(),
            (low - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)

    tr_sum = tr.rolling(period, min_periods=period).sum()
    highest_h = high.rolling(period, min_periods=period).max()
    lowest_l = low.rolling(period, min_periods=period).min()
    hl_range = (highest_h - lowest_l).replace(0.0, np.nan)
    ratio = (tr_sum / hl_range).clip(lower=1e-9)
    return 100.0 * np.log10(ratio) / np.log10(period)


class SmmaMaCrossStrategy(BaseStrategy):
    """SMMA(fast) / SMA(slow) Golden & Dead Cross with optional sideways-market filters.

    Supported sideways/chop filters (any combination can be enabled; default = None):
    - `adx_min`: Require `ADX(adx_period) >= adx_min` to open a new position.
    - `chop_max`: Require `CHOP(chop_period) <= chop_max` to open a new position.
    - `band_pct`: Deadband buffer around `MA(slow)` (e.g. `0.01` = ±1.0%).
      LONG requires `SMMA > MA * (1 + band_pct)`, SHORT requires `SMMA < MA * (1 - band_pct)`.
    - `atr_band_mult`: Volatility-adjusted deadband `|SMMA - MA| > atr_band_mult * ATR(14)`.
    - `ma_slope_bars`: Require `MA(slow)` slope to agree with trade direction over `ma_slope_bars`.
    - `confirm_bars`: Require SMMA to stay on the crossed side of MA for `confirm_bars` consecutive bars.

    Exit safety rule:
    - When an opposite cross occurs while a chop filter blocks new entry, the existing position
      is still CLOSED to FLAT (0) rather than staying trapped in a reversing trend.
    """

    name = "smma_ma_cross"
    description = "SMMA(7) & MA(50) 골든크로스(매수/롱) / 데드크로스(매도/숏) 전략 (횡보장 필터 지원)"

    def __init__(
        self,
        smma_period: int = 7,
        ma_period: int = 50,
        wait_for_cross: bool = True,
        adx_min: float | None = None,
        adx_period: int = 14,
        chop_max: float | None = None,
        chop_period: int = 14,
        band_pct: float | None = None,
        atr_band_mult: float | None = None,
        atr_period: int = 14,
        ma_slope_bars: int | None = None,
        confirm_bars: int = 1,
    ) -> None:
        if smma_period <= 0 or ma_period <= 0:
            raise ValueError("Periods must be positive")
        if smma_period >= ma_period:
            raise ValueError("smma_period must be smaller than ma_period")
        if confirm_bars < 1:
            raise ValueError("confirm_bars must be >= 1")
        self.smma_period = smma_period
        self.ma_period = ma_period
        self.wait_for_cross = wait_for_cross
        self.adx_min = adx_min
        self.adx_period = adx_period
        self.chop_max = chop_max
        self.chop_period = chop_period
        self.band_pct = band_pct
        self.atr_band_mult = atr_band_mult
        self.atr_period = atr_period
        self.ma_slope_bars = ma_slope_bars
        self.confirm_bars = confirm_bars

    def generate_signals(self, df: pd.DataFrame) -> pd.Series:
        close = df["close"].astype(float)
        smma = compute_smma(close, period=self.smma_period).to_numpy()
        ma = close.rolling(window=self.ma_period, min_periods=self.ma_period).mean().to_numpy()

        adx = compute_adx(df, period=self.adx_period).to_numpy() if self.adx_min is not None else None
        chop = compute_choppiness(df, period=self.chop_period).to_numpy() if self.chop_max is not None else None
        atr = compute_atr(df, period=self.atr_period).to_numpy() if self.atr_band_mult is not None else None

        n = len(df)
        signals = np.zeros(n, dtype=int)
        state = 0
        side_streak = 0
        last_side = 0
        seen_cross = not self.wait_for_cross

        def filters_allow(i: int, direction: int) -> bool:
            if adx is not None and (np.isnan(adx[i]) or adx[i] < self.adx_min):
                return False
            if chop is not None and (np.isnan(chop[i]) or chop[i] > self.chop_max):
                return False
            if self.band_pct is not None:
                if direction > 0 and smma[i] <= ma[i] * (1.0 + self.band_pct):
                    return False
                if direction < 0 and smma[i] >= ma[i] * (1.0 - self.band_pct):
                    return False
            if atr is not None and self.atr_band_mult is not None:
                if np.isnan(atr[i]):
                    return False
                threshold = self.atr_band_mult * atr[i]
                if direction > 0 and (smma[i] - ma[i]) <= threshold:
                    return False
                if direction < 0 and (ma[i] - smma[i]) <= threshold:
                    return False
            if self.ma_slope_bars is not None:
                prev_idx = i - self.ma_slope_bars
                if prev_idx < 0 or np.isnan(ma[prev_idx]):
                    return False
                if direction > 0 and ma[i] <= ma[prev_idx]:
                    return False
                if direction < 0 and ma[i] >= ma[prev_idx]:
                    return False
            return True

        for i in range(self.ma_period, n):
            if np.isnan(smma[i]) or np.isnan(ma[i]):
                continue

            cur_side = 1 if smma[i] > ma[i] else (-1 if smma[i] < ma[i] else 0)
            if cur_side == last_side and cur_side != 0:
                side_streak += 1
            elif cur_side != 0:
                side_streak = 1
                last_side = cur_side
            else:
                side_streak = 0
                last_side = 0

            # Detect cross against previous valid bar
            crossed_up = not np.isnan(smma[i - 1]) and not np.isnan(ma[i - 1]) and smma[i - 1] <= ma[i - 1] and smma[i] > ma[i]
            crossed_dn = not np.isnan(smma[i - 1]) and not np.isnan(ma[i - 1]) and smma[i - 1] >= ma[i - 1] and smma[i] < ma[i]
            if crossed_up or crossed_dn:
                seen_cross = True

            # 1. Exit safety: if currently in position and SMMA crosses back to opposite side, close to flat
            if state == 1 and cur_side < 0:
                state = 0
            elif state == -1 and cur_side > 0:
                state = 0

            # 2. Entry check: once cross has been seen and streak meets confirm_bars, check sideways filters
            if state == 0 and seen_cross and cur_side != 0 and side_streak >= self.confirm_bars:
                if filters_allow(i, cur_side):
                    state = cur_side

            signals[i] = state

        return pd.Series(signals, index=df.index, dtype=int)
