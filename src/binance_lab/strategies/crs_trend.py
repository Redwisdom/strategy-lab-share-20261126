"""Strategy 02: Compounded Risk Score (CRS) trend strategy with sideways-zone filtering."""

from __future__ import annotations

import numpy as np
import pandas as pd
from numpy.lib.stride_tricks import sliding_window_view

from binance_lab.strategies.base import BaseStrategy


def compute_tv_ema(series: pd.Series, period: int) -> pd.Series:
    """TradingView-standard EMA initialized with SMA of the first `period` valid values."""
    if period <= 0:
        raise ValueError("EMA period must be positive")
    values = series.astype(float).to_numpy()
    out = np.full(len(values), np.nan, dtype=float)
    valid_idx = np.flatnonzero(~np.isnan(values))
    if len(valid_idx) < period:
        return pd.Series(out, index=series.index)

    start = int(valid_idx[0])
    seed_end = start + period
    if seed_end > len(values):
        return pd.Series(out, index=series.index)

    out[seed_end - 1] = float(np.nanmean(values[start:seed_end]))
    alpha = 2.0 / (period + 1.0)
    for i in range(seed_end, len(values)):
        if np.isnan(values[i]):
            out[i] = out[i - 1]
        else:
            out[i] = alpha * values[i] + (1.0 - alpha) * out[i - 1]
    return pd.Series(out, index=series.index)


def compute_crs(close: pd.Series, length: int = 365) -> pd.Series:
    """Compounded Risk Score (CRS), matching YSLee's Pine Script formula 1:1.

    For bar `t >= length`:
        total_t    = sum_{i=1..length} (close[t] - close[t - i])
        absolute_t = sum_{i=1..length} |close[t] - close[t - i]|
        CRS_t      = 100 * (total_t / absolute_t)   (0.0 when absolute_t == 0)
    """
    if length <= 0:
        raise ValueError("CRS length must be positive")
    values = close.astype(float).to_numpy()
    n = len(values)
    out = np.full(n, np.nan, dtype=float)
    if n <= length:
        return pd.Series(out, index=close.index)

    # Row k holds [values[k], ..., values[k + length - 1]] = prior `length` closes for bar t = k + length
    windows = sliding_window_view(values[:-1], window_shape=length)
    m = len(windows)
    chunk = 8192
    for start in range(0, m, chunk):
        end = min(m, start + chunk)
        w = windows[start:end]
        cur = values[length + start : length + end, None]
        diffs = cur - w
        total = diffs.sum(axis=1)
        absolute = np.abs(diffs).sum(axis=1)
        out[length + start : length + end] = np.where(absolute > 0.0, (total / absolute) * 100.0, 0.0)
    return pd.Series(out, index=close.index)


class CrsTrendStrategy(BaseStrategy):
    """Compounded Risk Score (CRS) trend strategy with neutral/sideways-zone filtering.

    Modes (`mode`):
    - `"cross_zone"` (default):
        - LONG entry when `cr > ma` AND `cr >= neutral_zone` (e.g., +25 or +50).
        - SHORT entry when `cr < ma` AND `cr <= -neutral_zone`.
        - Exit to FLAT (cash) when `cr` crosses back across `ma` (or optionally crosses `exit_level`).
    - `"band_breakout"`:
        - LONG entry when `cr >= neutral_zone` (and `cr > ma` if `require_ma_align=True`).
        - SHORT entry when `cr <= -neutral_zone` (and `cr < ma` if `require_ma_align=True`).
        - Exit to FLAT (cash) when `cr` crosses back across `exit_level` (default `0.0`).
    """

    name = "crs_trend"
    description = "CRS(Compounded Risk Score) 365/90 + 횡보 구간 필터 추세 전략"

    def __init__(
        self,
        length: int = 365,
        avg_length: int = 90,
        neutral_zone: float = 25.0,
        mode: str = "cross_zone",
        exit_level: float = 0.0,
        require_ma_align: bool = True,
    ) -> None:
        if length <= 1 or avg_length <= 1:
            raise ValueError("length and avg_length must be > 1")
        if not (0.0 <= neutral_zone < 100.0):
            raise ValueError("neutral_zone must be in [0, 100)")
        if mode not in ("cross_zone", "band_breakout"):
            raise ValueError("mode must be 'cross_zone' or 'band_breakout'")
        self.length = length
        self.avg_length = avg_length
        self.neutral_zone = neutral_zone
        self.mode = mode
        self.exit_level = exit_level
        self.require_ma_align = require_ma_align

    def generate_signals(self, df: pd.DataFrame) -> pd.Series:
        close = df["close"].astype(float)
        cr = compute_crs(close, length=self.length).to_numpy()
        ma = compute_tv_ema(pd.Series(cr, index=df.index), period=self.avg_length).to_numpy()

        n = len(df)
        signals = np.zeros(n, dtype=int)
        state = 0

        for i in range(1, n):
            c = cr[i]
            m = ma[i]
            if np.isnan(c) or np.isnan(m):
                continue

            if self.mode == "cross_zone":
                # 1. Exit safety: close position if CRS crosses opposite side of signal EMA
                if state == 1 and c < m:
                    state = 0
                elif state == -1 and c > m:
                    state = 0

                # 2. Entry: require directional alignment with EMA AND outside sideways zone
                if state == 0:
                    if c > m and c >= self.neutral_zone:
                        state = 1
                    elif c < m and c <= -self.neutral_zone:
                        state = -1
            else:
                # band_breakout mode: enter outside ±neutral_zone, exit on return to ±exit_level
                if state == 1 and c <= self.exit_level:
                    state = 0
                elif state == -1 and c >= -self.exit_level:
                    state = 0

                if state == 0:
                    long_ok = c >= self.neutral_zone and (not self.require_ma_align or c > m)
                    short_ok = c <= -self.neutral_zone and (not self.require_ma_align or c < m)
                    if long_ok:
                        state = 1
                    elif short_ok:
                        state = -1

            signals[i] = state

        return pd.Series(signals, index=df.index, dtype=int)
