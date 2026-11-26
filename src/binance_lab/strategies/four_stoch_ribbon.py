"""Strategy 04: 4 Stochastics Ribbon (YSLee) multi-horizon trend & pullback strategy."""

from __future__ import annotations

import numpy as np
import pandas as pd

from binance_lab.strategies.base import BaseStrategy
from binance_lab.strategies.crs_trend import compute_tv_ema


def compute_stoch_raw(
    close: pd.Series,
    high: pd.Series,
    low: pd.Series,
    length: int,
) -> pd.Series:
    """TradingView `ta.stoch(close, high, low, length)` exact formula."""
    ll = low.rolling(length, min_periods=length).min()
    hh = high.rolling(length, min_periods=length).max()
    denom = hh - ll
    raw = np.where(denom > 0.0, (close - ll) / denom * 100.0, 50.0)
    out = pd.Series(raw, index=close.index, dtype=float)
    return out.where(ll.notna() & hh.notna())


def compute_four_stochastics(
    df: pd.DataFrame,
    period_k: int = 676,
    period_d1: int = 156,
    period_d2: int = 38,
    period_d3: int = 19,
    period_d4: int = 500,
    smooth_k1: int = 1,
    smooth_k_other: int = 1,
) -> dict[str, pd.Series]:
    """Compute `%K1` and `%D3(19) / %D2(38) / %D1(156) / %D4(500)` matching YSLee's indicator."""
    close = df["close"].astype(float)
    high = df["high"].astype(float)
    low = df["low"].astype(float)

    raw = compute_stoch_raw(close, high, low, period_k)
    k1 = raw if smooth_k1 <= 1 else compute_tv_ema(raw, period=smooth_k1)
    k_other = raw if smooth_k_other <= 1 else raw.rolling(smooth_k_other, min_periods=smooth_k_other).mean()

    d3 = k_other.rolling(period_d3, min_periods=period_d3).mean()
    d2 = k_other.rolling(period_d2, min_periods=period_d2).mean()
    d1 = k1.rolling(period_d1, min_periods=period_d1).mean()
    d4 = k_other.rolling(period_d4, min_periods=period_d4).mean()

    return {"k1": k1, "d3": d3, "d2": d2, "d1": d1, "d4": d4}


class FourStochRibbonStrategy(BaseStrategy):
    """4 Stochastics Ribbon strategy based on YSLee's `676 / (19, 38, 156, 500)` indicator.

    Modes
    -----
    - ``ribbon_fast`` (M1): Macro filter `D1 > D4`, enter LONG on `D3 > D2` & `K1 > D3`,
      exit on `D3 < D2` or `D1 < D4` (mirror for SHORT).
    - ``ribbon_trend`` (M2): Macro filter `D1 > D4`, enter LONG on `D3 > D2` & `K1 > D3`,
      hold large waves until `D2 < D1` or `D1 < D4` (mirror for SHORT).
    - ``pullback_swing`` (M3): Macro filter `D1 > D4`, enter LONG when `D3` dipped to
      `<= pullback_low` within the last `pullback_lookback` bars and crosses back above `D2`;
      exit after `D3 >= overbought` followed by `D3 < D2`, or macro breakdown `D1 < D4`.
    - ``macro_cross`` (M4): Slow low-frequency trend riding `D2 > D1` and `D1 > D4`,
      exiting on `D2 < D1` (mirror for SHORT).
    """

    name = "four_stoch_ribbon"
    description = "Strategy 04: 4 Stochastics 리본 (K=676, D=19/38/156/500) 다중 추세 전략"

    def __init__(
        self,
        period_k: int = 676,
        period_d3: int = 19,
        period_d2: int = 38,
        period_d1: int = 156,
        period_d4: int = 500,
        smooth_k1: int = 1,
        smooth_k_other: int = 1,
        mode: str = "ribbon_trend",
        pullback_low: float = 40.0,
        pullback_overbought: float = 80.0,
        pullback_lookback: int = 30,
    ) -> None:
        if mode not in ("ribbon_fast", "ribbon_trend", "pullback_swing", "macro_cross"):
            raise ValueError(f"Unsupported mode: {mode}")
        self.period_k = period_k
        self.period_d3 = period_d3
        self.period_d2 = period_d2
        self.period_d1 = period_d1
        self.period_d4 = period_d4
        self.smooth_k1 = smooth_k1
        self.smooth_k_other = smooth_k_other
        self.mode = mode
        self.pullback_low = pullback_low
        self.pullback_overbought = pullback_overbought
        self.pullback_lookback = pullback_lookback

    def generate_signals(self, df: pd.DataFrame) -> pd.Series:
        ind = compute_four_stochastics(
            df,
            period_k=self.period_k,
            period_d1=self.period_d1,
            period_d2=self.period_d2,
            period_d3=self.period_d3,
            period_d4=self.period_d4,
            smooth_k1=self.smooth_k1,
            smooth_k_other=self.smooth_k_other,
        )
        k1 = ind["k1"].to_numpy()
        d3 = ind["d3"].to_numpy()
        d2 = ind["d2"].to_numpy()
        d1 = ind["d1"].to_numpy()
        d4 = ind["d4"].to_numpy()

        # Precompute rolling min/max of D3 for pullback_swing mode
        d3_min_win = ind["d3"].rolling(self.pullback_lookback, min_periods=1).min().to_numpy()
        d3_max_win = ind["d3"].rolling(self.pullback_lookback, min_periods=1).max().to_numpy()

        n = len(df)
        signals = np.zeros(n, dtype=int)
        state = 0
        reached_extreme = False

        for i in range(1, n):
            kv = k1[i]
            v3 = d3[i]
            v2 = d2[i]
            v1 = d1[i]
            v4 = d4[i]
            p3 = d3[i - 1]
            p2 = d2[i - 1]
            if np.isnan(kv) or np.isnan(v3) or np.isnan(v2) or np.isnan(v1) or np.isnan(v4):
                continue

            macro_up = v1 > v4
            macro_dn = v1 < v4

            # 1. Exit rules
            if state == 1:
                if self.mode == "ribbon_fast":
                    if v3 < v2 or not macro_up:
                        state = 0
                elif self.mode == "ribbon_trend":
                    if v2 < v1 or not macro_up:
                        state = 0
                elif self.mode == "pullback_swing":
                    if v3 >= self.pullback_overbought:
                        reached_extreme = True
                    if (reached_extreme and v3 < v2) or not macro_up:
                        state = 0
                        reached_extreme = False
                elif self.mode == "macro_cross":
                    if v2 < v1 or not macro_up:
                        state = 0
            elif state == -1:
                if self.mode == "ribbon_fast":
                    if v3 > v2 or not macro_dn:
                        state = 0
                elif self.mode == "ribbon_trend":
                    if v2 > v1 or not macro_dn:
                        state = 0
                elif self.mode == "pullback_swing":
                    if v3 <= (100.0 - self.pullback_overbought):
                        reached_extreme = True
                    if (reached_extreme and v3 > v2) or not macro_dn:
                        state = 0
                        reached_extreme = False
                elif self.mode == "macro_cross":
                    if v2 > v1 or not macro_dn:
                        state = 0

            # 2. Entry rules
            if state == 0:
                if self.mode in ("ribbon_fast", "ribbon_trend"):
                    if macro_up and v3 > v2 and kv > v3:
                        state = 1
                    elif macro_dn and v3 < v2 and kv < v3:
                        state = -1
                elif self.mode == "pullback_swing":
                    cross_up = (not np.isnan(p3)) and (not np.isnan(p2)) and (p3 <= p2) and (v3 > v2)
                    cross_dn = (not np.isnan(p3)) and (not np.isnan(p2)) and (p3 >= p2) and (v3 < v2)
                    if macro_up and cross_up and d3_min_win[i] <= self.pullback_low:
                        state = 1
                        reached_extreme = v3 >= self.pullback_overbought
                    elif macro_dn and cross_dn and d3_max_win[i] >= (100.0 - self.pullback_low):
                        state = -1
                        reached_extreme = v3 <= (100.0 - self.pullback_overbought)
                elif self.mode == "macro_cross":
                    if macro_up and v2 > v1:
                        state = 1
                    elif macro_dn and v2 < v1:
                        state = -1

            signals[i] = state

        return pd.Series(signals, index=df.index, name="signal", dtype=int)
