"""Base strategy interface for binance-strategy-lab."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

import pandas as pd


class BaseStrategy(ABC):
    """Abstract base class for all Binance Futures trading strategies.

    Subclasses only need to implement `generate_signals(df)` returning a Series
    aligned with `df` containing target position states:
        +1 : LONG
        -1 : SHORT
         0 : FLAT (close any open position)

    To prevent lookahead bias, the simulator executes `signal[i]` at bar `i + 1` open.
    """

    name: str = "base"
    description: str = ""

    @abstractmethod
    def generate_signals(self, df: pd.DataFrame) -> pd.Series:
        """Compute target position series (+1, 0, -1) using only causal data up to each bar."""

    def get_params(self) -> dict[str, Any]:
        """Return strategy hyperparameters for logging and reporting."""
        return {
            k: v
            for k, v in self.__dict__.items()
            if not k.startswith("_") and isinstance(v, (int, float, str, bool, type(None)))
        }
