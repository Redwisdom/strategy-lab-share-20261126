"""Post the formatted KR / US / Upbit watchlist notice blocks directly to the Telegram channel."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path


def extract_notice_blocks(md_path: Path) -> list[str]:
    text = md_path.read_text(encoding="utf-8")
    blocks = re.findall(r"```text\r?\n(.*?)\r?\n```", text, flags=re.DOTALL)
    return [b.strip() for b in blocks if b.strip()]


def send_telegram_message(bot_token: str, chat_id: str, text: str) -> bool:
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    payload = json.dumps(
        {
            "chat_id": chat_id,
            "text": text,
            "disable_web_page_preview": True,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            res = json.loads(resp.read().decode("utf-8"))
            if not res.get("ok"):
                print(f"Telegram API error: {res}", file=sys.stderr)
                return False
            return True
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        print(f"Telegram HTTP {exc.code}: {body}", file=sys.stderr)
        return False


def main() -> int:
    parser = argparse.ArgumentParser(description="Post watchlist notice blocks to Telegram channel")
    parser.add_argument("--file", type=str, default="docs/channel_watchlist_notice.md")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    blocks = extract_notice_blocks(Path(args.file))
    if not blocks:
        print("No ```text blocks found in notice file.", file=sys.stderr)
        return 1

    if args.dry_run:
        for i, blk in enumerate(blocks, 1):
            print(f"=== Block {i}/{len(blocks)} ({len(blk)} chars) ===")
            print(blk[:120].replace("\n", " "))
        return 0

    token = (os.getenv("SCANNER_TELEGRAM_BOT_TOKEN") or os.getenv("TELEGRAM_BOT_TOKEN") or "").strip()
    chat_id = (os.getenv("SCANNER_TELEGRAM_CHAT_ID") or os.getenv("TELEGRAM_CHAT_ID") or "").strip()
    if not token or not chat_id:
        print("Missing SCANNER_TELEGRAM_BOT_TOKEN or SCANNER_TELEGRAM_CHAT_ID", file=sys.stderr)
        return 1

    for i, blk in enumerate(blocks, 1):
        ok = send_telegram_message(token, chat_id, blk)
        if not ok:
            return 1
        print(f"Sent block {i}/{len(blocks)} ({len(blk)} chars)")
        if i < len(blocks):
            time.sleep(1.2)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
