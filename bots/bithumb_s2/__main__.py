"""CLI entrypoint for the Bithumb S2 automated trading bot."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from bots.bithumb_s2.config import BotConfig
from bots.bithumb_s2.runner import BithumbS2Runner


def _setup_logging(log_path: Path) -> None:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    fmt = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
    logging.basicConfig(
        level=logging.INFO,
        format=fmt,
        handlers=[
            logging.StreamHandler(sys.stdout),
            logging.FileHandler(log_path, encoding="utf-8"),
        ],
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Bithumb S2 (CRS 365/90 ±50) Spot Trading Bot")
    parser.add_argument("--env", type=str, default=None, help="Path to .env file")
    parser.add_argument("--once", action="store_true", help="Evaluate latest closed 4h bars once and exit")
    parser.add_argument("--check-signal", action="store_true", help="Print current S2 CRS signal without trading")
    parser.add_argument("--test-telegram", action="store_true", help="Send a test Telegram message and exit")
    args = parser.parse_args(argv)

    cfg = BotConfig.from_env(args.env)
    _setup_logging(cfg.log_path)
    runner = BithumbS2Runner(cfg)

    if args.test_telegram:
        ok = runner.notifier.send(f"[{runner.mode_tag}] 빗썸 S2 봇 텔레그램 연동 테스트 성공!")
        print("Telegram send:", "OK" if ok else "FAILED")
        runner.storage.close()
        return 0 if ok else 1

    if args.check_signal:
        for market in cfg.markets:
            df = runner.client.get_candles(market, unit_minutes=cfg.candle_unit_minutes, count=cfg.warmup_bars)
            from bots.bithumb_s2.strategy import evaluate_s2_long_only

            snap = evaluate_s2_long_only(
                market,
                df,
                crs_length=cfg.crs_length,
                crs_ema_length=cfg.crs_ema_length,
                entry_band=cfg.entry_band,
                exit_level=cfg.exit_level,
            )
            state_txt = "LONG" if snap.state == 1 else "FLAT"
            print(
                f"{snap.market} | bar={snap.bar_open_time_utc} | close={snap.close_price:,.0f} KRW | "
                f"CRS={snap.crs:.2f} | EMA={snap.crs_ema:.2f} | state={state_txt}"
            )
        runner.storage.close()
        return 0

    if args.once:
        runner.evaluate_all_markets(is_startup=True)
        print(runner._build_status_message())
        runner.storage.close()
        return 0

    runner.run_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
