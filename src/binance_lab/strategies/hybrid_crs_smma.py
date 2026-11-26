"""Strategy 03: Hybrid S1 (SMMA7/MA50) + S2 (CRS 365/90) trend strategy."""

from __future__ import annotations

import numpy as np
import pandas as pd

from binance_lab.strategies.base import BaseStrategy
from binance_lab.strategies.crs_trend import compute_crs, compute_tv_ema
from binance_lab.strategies.smma_ma_cross import compute_smma


class HybridCrsSmmaStrategy(BaseStrategy):
    """Combines CRS(365, 90) macro trend regime with SMMA(7)/MA(50) tactical execution.

    Parameters
    ----------
    crs_length : int
        Lookback window for CRS (default 365).
    crs_avg_length : int
        EMA signal length on CRS (default 90).
    smma_period : int
        Fast SMMA/RMA period (default 7).
    ma_period : int
        Slow SMA period (default 50).
    crs_entry_threshold : float
        Minimum |CRS| required for entry (0.0 = macro sign regime, 25.0 = moderate, 50.0 = strict band).
    require_crs_ema_align : bool
        If True, LONG requires `CRS > CRS_EMA` and SHORT requires `CRS < CRS_EMA`.
    ma_slope_bars : int | None
        Optional MA(slow) slope confirmation over `ma_slope_bars` bars.
    exit_mode : str
        - `"fast_smma"`: Exit LONG immediately on `SMMA < MA` (or `CRS <= 0`); mirror for SHORT.
        - `"confirm_rollover"`: Exit LONG when (`SMMA < MA` AND `CRS < CRS_EMA`) OR `CRS <= 0`;
          avoids getting shaken out on shallow bull pullbacks while still exiting crashes early.
    """

    name = "hybrid_crs_smma"
    description = "Strategy 03: CRS(365,90) 거시 레짐 + SMMA(7)/MA(50) 실행 하이브리드 전략"

    def __init__(
        self,
        crs_length: int = 365,
        crs_avg_length: int = 90,
        smma_period: int = 7,
        ma_period: int = 50,
        crs_entry_threshold: float = 0.0,
        require_crs_ema_align: bool = False,
        ma_slope_bars: int | None = 6,
        exit_mode: str = "fast_smma",
    ) -> None:
        if crs_length <= 1 or crs_avg_length <= 1:
            raise ValueError("crs_length and crs_avg_length must be > 1")
        if smma_period <= 0 or ma_period <= smma_period:
            raise ValueError("Must satisfy 0 < smma_period < ma_period")
        if not (0.0 <= crs_entry_threshold < 100.0):
            raise ValueError("crs_entry_threshold must be in [0, 100)")
        if exit_mode not in ("fast_smma", "confirm_rollover"):
            raise ValueError("exit_mode must be 'fast_smma' or 'confirm_rollover'")

        self.crs_length = crs_length
        self.crs_avg_length = crs_avg_length
        self.smma_period = smma_period
        self.ma_period = ma_period
        self.crs_entry_threshold = crs_entry_threshold
        self.require_crs_ema_align = require_crs_ema_align
        self.ma_slope_bars = ma_slope_bars
        self.exit_mode = exit_mode

    def generate_signals(self, df: pd.DataFrame) -> pd.Series:
        close = df["close"].astype(float)
        cr = compute_crs(close, length=self.crs_length).to_numpy()
        cr_ema = compute_tv_ema(pd.Series(cr, index=df.index), period=self.crs_avg_length).to_numpy()
        smma = compute_smma(close, period=self.smma_period).to_numpy()
        ma = close.rolling(self.ma_period, min_periods=self.ma_period).mean().to_numpy()

        n = len(df)
        signals = np.zeros(n, dtype=int)
        state = 0
        slope_k = self.ma_slope_bars

        for i in range(1, n):
            c = cr[i]
            ce = cr_ema[i]
            s = smma[i]
            m = ma[i]
            if np.isnan(c) or np.isnan(ce) or np.isnan(s) or np.isnan(m):
                continue

            # 1. Exit rules
            if state == 1:
                if self.exit_mode == "fast_smma":
                    if s < m or c <= 0.0:
                        state = 0
                else:
                    if (s < m and c < ce) or c <= 0.0:
                        state = 0
            elif state == -1:
                if self.exit_mode == "fast_smma":
                    if s > m or c >= 0.0:
                        state = 0
                else:
                    if (s > m and c > ce) or c >= 0.0:
                        state = 0

            # 2. Entry rules (when flat)
            if state == 0:
                slope_up = True
                slope_dn = True
                if slope_k is not None and i >= slope_k and not np.isnan(ma[i - slope_k]):
                    slope_up = m > ma[i - slope_k]
                    slope_dn = m < ma[i - slope_k]
                elif slope_k is not None:
                    slope_up = False
                    slope_dn = False

                long_crs_ok = (c > self.crs_entry_threshold if self.crs_entry_threshold == 0.0 else c >= self.crs_entry_threshold)
                short_crs_ok = (c < -self.crs_entry_threshold if self.crs_entry_threshold == 0.0 else c <= -self.crs_entry_threshold)
                if self.require_crs_ema_align:
                    long_crs_ok = long_crs_ok and (c > ce)
                    short_crs_ok = short_crs_ok and (c < ce)

                if s > m and slope_up and long_crs_ok:
                    state = 1
                elif s < m and slope_dn and short_crs_ok:
                    state = -1

            signals[i] = state

        return pd.Series(signals, index=df.index, dtype=int)
