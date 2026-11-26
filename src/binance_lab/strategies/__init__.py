"""Strategy registry and custom Python strategy file loader."""

from __future__ import annotations

import importlib.util
import inspect
from pathlib import Path
from typing import Any

from binance_lab.strategies.base import BaseStrategy
from binance_lab.strategies.crs_trend import CrsTrendStrategy
from binance_lab.strategies.donchian import DonchianBreakoutStrategy
from binance_lab.strategies.ema_cross import EmaCrossStrategy
from binance_lab.strategies.four_stoch_ribbon import FourStochRibbonStrategy
from binance_lab.strategies.hybrid_crs_smma import HybridCrsSmmaStrategy
from binance_lab.strategies.rsi_reversion import RsiReversionStrategy
from binance_lab.strategies.smma_ma_cross import SmmaMaCrossStrategy

STRATEGY_REGISTRY: dict[str, type[BaseStrategy]] = {
    EmaCrossStrategy.name: EmaCrossStrategy,
    RsiReversionStrategy.name: RsiReversionStrategy,
    DonchianBreakoutStrategy.name: DonchianBreakoutStrategy,
    SmmaMaCrossStrategy.name: SmmaMaCrossStrategy,
    CrsTrendStrategy.name: CrsTrendStrategy,
    HybridCrsSmmaStrategy.name: HybridCrsSmmaStrategy,
    FourStochRibbonStrategy.name: FourStochRibbonStrategy,
}


def list_strategies() -> list[tuple[str, str]]:
    """Return `(name, description)` pairs for all built-in strategies."""
    return [(cls.name, cls.description) for cls in STRATEGY_REGISTRY.values()]


def load_strategy_from_file(file_path: str | Path, **kwargs: Any) -> BaseStrategy:
    """Dynamically load the first BaseStrategy subclass from a user `.py` file."""
    path = Path(file_path).resolve()
    if not path.exists():
        raise FileNotFoundError(f"Strategy file not found: {path}")

    spec = importlib.util.spec_from_file_location(f"custom_strategy_{path.stem}", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Could not load module from {path}")

    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    candidates = [
        obj
        for _, obj in inspect.getmembers(module, inspect.isclass)
        if issubclass(obj, BaseStrategy) and obj is not BaseStrategy and obj.__module__ == module.__name__
    ]
    if not candidates:
        raise ValueError(f"No BaseStrategy subclass found in {path}")
    return candidates[0](**kwargs)


def get_strategy(name_or_path: str, **kwargs: Any) -> BaseStrategy:
    """Instantiate a built-in strategy by name or a custom strategy from a `.py` path."""
    if name_or_path in STRATEGY_REGISTRY:
        return STRATEGY_REGISTRY[name_or_path](**kwargs)
    if name_or_path.endswith(".py") or Path(name_or_path).exists():
        return load_strategy_from_file(name_or_path, **kwargs)
    available = ", ".join(sorted(STRATEGY_REGISTRY))
    raise KeyError(f"Unknown strategy '{name_or_path}'. Built-in strategies: {available}")


__all__ = [
    "BaseStrategy",
    "CrsTrendStrategy",
    "DonchianBreakoutStrategy",
    "EmaCrossStrategy",
    "FourStochRibbonStrategy",
    "HybridCrsSmmaStrategy",
    "RsiReversionStrategy",
    "SmmaMaCrossStrategy",
    "STRATEGY_REGISTRY",
    "get_strategy",
    "list_strategies",
    "load_strategy_from_file",
]
