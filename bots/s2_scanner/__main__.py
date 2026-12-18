"""CLI entrypoint for the multi-market 4h S2 Watchlist Scanner."""

from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path

from bots.bithumb_s2.config import load_dotenv
from bots.s2_scanner.scanner import run_scanner


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Multi-market 4h S2 (CRS 365/90 ±50) Watchlist Scanner")
    parser.add_argument("--watchlists", type=str, default="watchlists", help="Directory containing TradingView .txt files")
    parser.add_argument("--group", choices=("all", "crypto", "kr", "us"), default="all", help="Market group to scan")
    parser.add_argument("--strategy", choices=("both", "s2", "hybrid_c"), default="both", help="Strategy mode to evaluate")
    parser.add_argument("--env", type=str, default=None, help="Optional .env file for local runs")
    parser.add_argument("--send-summary", action="store_true", help="Include full active LONG cycle summary")
    parser.add_argument("--always-notify", action="store_true", help="Send message even if no new signals triggered")
    parser.add_argument("--dry-run", action="store_true", help="Print output to stdout instead of sending Telegram")
    parser.add_argument("--limit", type=int, default=None, help="Scan only the first N symbols (for quick testing)")
    parser.add_argument("--save-krx-cache", action="store_true", help="Persist resolved KRX .KS/.KQ symbol cache")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=[logging.StreamHandler(sys.stdout)],
    )

    if args.env:
        load_dotenv(args.env)
    else:
        default_env = Path(__file__).resolve().parent / ".env"
        if default_env.exists():
            load_dotenv(default_env)

    token = os.getenv("SCANNER_TELEGRAM_BOT_TOKEN") or os.getenv("TELEGRAM_BOT_TOKEN", "")
    chat_id = os.getenv("SCANNER_TELEGRAM_CHAT_ID") or os.getenv("TELEGRAM_CHAT_ID", "")

    run_scanner(
        watchlists_dir=args.watchlists,
        group=args.group,
        strategy_mode=args.strategy,
        telegram_bot_token=token.strip(),
        telegram_chat_id=chat_id.strip(),
        include_long_summary=args.send_summary,
        always_notify=args.always_notify,
        dry_run=args.dry_run,
        limit=args.limit,
        save_krx_cache=args.save_krx_cache,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
