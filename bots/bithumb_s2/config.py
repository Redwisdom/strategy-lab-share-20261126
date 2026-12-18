"""Configuration loader for the Bithumb S2 automated trading bot."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def load_dotenv(path: str | Path) -> dict[str, str]:
    """Minimal zero-dependency .env parser (does not overwrite existing env vars)."""
    env_path = Path(path)
    loaded: dict[str, str] = {}
    if not env_path.exists():
        return loaded
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        loaded[key] = value
        os.environ.setdefault(key, value)
    return loaded


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in ("1", "true", "yes", "y", "on")


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return float(raw.strip())


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return int(raw.strip())


@dataclass
class BotConfig:
    """Runtime settings for Bithumb S2 (CRS 365/90 ±50, 0-line exit) spot bot."""

    dry_run: bool = True
    enter_if_in_cycle: bool = True

    bithumb_access_key: str = ""
    bithumb_secret_key: str = ""

    telegram_bot_token: str = ""
    telegram_chat_id: str = ""

    markets: tuple[str, ...] = ("KRW-BTC", "KRW-ETH")
    weights: dict[str, float] = field(default_factory=lambda: {"KRW-BTC": 0.5, "KRW-ETH": 0.5})
    initial_capital_krw: float = 3_000_000.0
    order_alloc_ratio: float = 0.995
    fee_rate: float = 0.0004
    min_order_krw: float = 5_000.0

    # Strategy S2 parameters
    candle_unit_minutes: int = 240
    crs_length: int = 365
    crs_ema_length: int = 90
    entry_band: float = 50.0
    exit_level: float = 0.0
    warmup_bars: int = 700

    # Schedule & storage
    db_path: Path = Path("bot_data/bithumb_s2.db")
    log_path: Path = Path("logs/bithumb_s2.log")
    report_hour_kst: int = 9
    report_minute_kst: int = 5
    candle_close_delay_sec: int = 25
    poll_interval_sec: int = 3
    ip_check_interval_sec: int = 1800

    @classmethod
    def from_env(cls, env_file: str | Path | None = None) -> "BotConfig":
        if env_file is not None:
            load_dotenv(env_file)
        else:
            default_env = Path(__file__).resolve().parent / ".env"
            if default_env.exists():
                load_dotenv(default_env)

        markets_raw = os.getenv("MARKETS", "KRW-BTC,KRW-ETH")
        markets = tuple(m.strip().upper() for m in markets_raw.split(",") if m.strip())
        if not markets:
            markets = ("KRW-BTC", "KRW-ETH")

        weights_raw = os.getenv("MARKET_WEIGHTS", "")
        weights: dict[str, float] = {}
        if weights_raw.strip():
            for item in weights_raw.split(","):
                if ":" in item:
                    m, w = item.split(":", 1)
                    weights[m.strip().upper()] = float(w.strip())
        if not weights:
            equal = 1.0 / len(markets)
            weights = {m: equal for m in markets}

        weight_sum = sum(weights.values())
        if weight_sum <= 0:
            raise ValueError("Sum of MARKET_WEIGHTS must be positive")
        weights = {m: weights[m] / weight_sum for m in markets}

        cfg = cls(
            dry_run=_env_bool("DRY_RUN", True),
            enter_if_in_cycle=_env_bool("ENTER_IF_IN_CYCLE", True),
            bithumb_access_key=os.getenv("BITHUMB_ACCESS_KEY", "").strip(),
            bithumb_secret_key=os.getenv("BITHUMB_SECRET_KEY", "").strip(),
            telegram_bot_token=os.getenv("TELEGRAM_BOT_TOKEN", "").strip(),
            telegram_chat_id=os.getenv("TELEGRAM_CHAT_ID", "").strip(),
            markets=markets,
            weights=weights,
            initial_capital_krw=_env_float("INITIAL_CAPITAL_KRW", 3_000_000.0),
            order_alloc_ratio=_env_float("ORDER_ALLOC_RATIO", 0.995),
            fee_rate=_env_float("FEE_RATE", 0.0004),
            min_order_krw=_env_float("MIN_ORDER_KRW", 5_000.0),
            candle_unit_minutes=_env_int("CANDLE_UNIT_MINUTES", 240),
            crs_length=_env_int("CRS_LENGTH", 365),
            crs_ema_length=_env_int("CRS_EMA_LENGTH", 90),
            entry_band=_env_float("ENTRY_BAND", 50.0),
            exit_level=_env_float("EXIT_LEVEL", 0.0),
            warmup_bars=_env_int("WARMUP_BARS", 700),
            db_path=Path(os.getenv("DB_PATH", "bot_data/bithumb_s2.db")),
            log_path=Path(os.getenv("LOG_PATH", "logs/bithumb_s2.log")),
            report_hour_kst=_env_int("REPORT_HOUR_KST", 9),
            report_minute_kst=_env_int("REPORT_MINUTE_KST", 5),
            candle_close_delay_sec=_env_int("CANDLE_CLOSE_DELAY_SEC", 25),
            poll_interval_sec=_env_int("POLL_INTERVAL_SEC", 3),
            ip_check_interval_sec=_env_int("IP_CHECK_INTERVAL_SEC", 1800),
        )
        cfg.validate()
        return cfg

    def validate(self) -> None:
        if not (0.1 <= self.order_alloc_ratio <= 0.999):
            raise ValueError("ORDER_ALLOC_RATIO must be between 0.1 and 0.999")
        if self.initial_capital_krw <= 0:
            raise ValueError("INITIAL_CAPITAL_KRW must be positive")
        if not self.dry_run:
            if not self.bithumb_access_key or not self.bithumb_secret_key:
                raise ValueError(
                    "LIVE mode (DRY_RUN=false) requires BITHUMB_ACCESS_KEY and BITHUMB_SECRET_KEY"
                )
