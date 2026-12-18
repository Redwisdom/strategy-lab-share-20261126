"""S2 (CRS 365/90 ±50, 0-line exit) Long-Only Signal Evaluator.

Reuses `compute_crs` and `compute_tv_ema` directly from `binance_lab.strategies.crs_trend`
so live bot signals match the backtest engine and Pine Script v6 1:1.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from binance_lab.strategies.crs_trend import compute_crs, compute_tv_ema
from binance_lab.strategies.smma_ma_cross import compute_smma


@dataclass(frozen=True)
class S2SignalSnapshot:
    market: str
    bar_open_time_utc: str
    close_price: float
    crs: float
    crs_ema: float
    prev_state: int  # 0 (FLAT) or 1 (LONG) on bar t-1
    state: int       # 0 (FLAT) or 1 (LONG) on bar t (latest closed bar)
    smma: float | None = None
    ma: float | None = None

    @property
    def is_new_long(self) -> bool:
        return self.prev_state == 0 and self.state == 1

    @property
    def is_exit_long(self) -> bool:
        return self.prev_state == 1 and self.state == 0


def evaluate_s2_long_only(
    market: str,
    df: pd.DataFrame,
    *,
    crs_length: int = 365,
    crs_ema_length: int = 90,
    entry_band: float = 50.0,
    exit_level: float = 0.0,
) -> S2SignalSnapshot:
    """Run the S2 Long-Only state machine over closed candles and return the latest bar snapshot.

    Rules (identical to Pine Script v6 & CrsTrendStrategy band_breakout):
    - LONG entry (when FLAT): `crs >= entry_band` AND `crs > crs_ema`
    - EXIT to FLAT (when LONG): `crs <= exit_level`
    """
    min_bars = crs_length + crs_ema_length + 2
    if len(df) < min_bars:
        raise ValueError(
            f"{market}: need at least {min_bars} closed candles for CRS({crs_length},{crs_ema_length}), got {len(df)}"
        )

    close = df["close"].astype(float)
    cr = compute_crs(close, length=crs_length).to_numpy()
    cr_ema = compute_tv_ema(pd.Series(cr, index=df.index), period=crs_ema_length).to_numpy()

    state = 0
    prev_state = 0
    for i in range(len(df)):
        c = cr[i]
        m = cr_ema[i]
        prev_state = state
        if np.isnan(c) or np.isnan(m):
            continue
        if state == 1:
            if c <= exit_level:
                state = 0
        if state == 0:
            if c >= entry_band and c > m:
                state = 1

    last_idx = len(df) - 1
    bar_ts = pd.Timestamp(df["open_time"].iloc[last_idx])
    if bar_ts.tzinfo is None:
        bar_ts = bar_ts.tz_localize("UTC")

    return S2SignalSnapshot(
        market=market.upper(),
        bar_open_time_utc=bar_ts.strftime("%Y-%m-%dT%H:%M:%SZ"),
        close_price=float(close.iloc[last_idx]),
        crs=float(cr[last_idx]),
        crs_ema=float(cr_ema[last_idx]),
        prev_state=prev_state,
        state=state,
    )


def evaluate_hybrid_c_long_only(
    market: str,
    df: pd.DataFrame,
    *,
    crs_length: int = 365,
    crs_ema_length: int = 90,
    smma_length: int = 7,
    ma_length: int = 50,
    entry_band: float = 25.0,
    exit_level: float = 0.0,
) -> S2SignalSnapshot:
    """Run Hybrid C Long-Only state machine (CRS ±25·EMA + SMMA7/MA50 dual-confirm exit).

    Rules (identical to Pine Script v6 & HybridCrsSmmaStrategy mode C):
    - LONG entry (when FLAT): `smma > ma` AND `crs >= 25.0` AND `crs > crs_ema`
    - EXIT to FLAT (when LONG): `(smma < ma AND crs < crs_ema)` OR `crs <= 0.0`
    """
    min_bars = max(crs_length + crs_ema_length + 2, ma_length + 2)
    if len(df) < min_bars:
        raise ValueError(
            f"{market}: need at least {min_bars} closed candles for Hybrid C, got {len(df)}"
        )

    close = df["close"].astype(float)
    cr = compute_crs(close, length=crs_length).to_numpy()
    cr_ema = compute_tv_ema(pd.Series(cr, index=df.index), period=crs_ema_length).to_numpy()
    smma = compute_smma(close, period=smma_length).to_numpy()
    ma = close.rolling(ma_length, min_periods=ma_length).mean().to_numpy()

    state = 0
    prev_state = 0
    for i in range(len(df)):
        c = cr[i]
        ce = cr_ema[i]
        s = smma[i]
        m = ma[i]
        prev_state = state
        if np.isnan(c) or np.isnan(ce) or np.isnan(s) or np.isnan(m):
            continue
        if state == 1:
            if (s < m and c < ce) or c <= exit_level:
                state = 0
        if state == 0:
            if s > m and c >= entry_band and c > ce:
                state = 1

    last_idx = len(df) - 1
    bar_ts = pd.Timestamp(df["open_time"].iloc[last_idx])
    if bar_ts.tzinfo is None:
        bar_ts = bar_ts.tz_localize("UTC")

    return S2SignalSnapshot(
        market=market.upper(),
        bar_open_time_utc=bar_ts.strftime("%Y-%m-%dT%H:%M:%SZ"),
        close_price=float(close.iloc[last_idx]),
        crs=float(cr[last_idx]),
        crs_ema=float(cr_ema[last_idx]),
        prev_state=prev_state,
        state=state,
        smma=float(smma[last_idx]),
        ma=float(ma[last_idx]),
    )
