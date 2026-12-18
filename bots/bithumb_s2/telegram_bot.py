"""Zero-dependency Telegram Bot client (sendMessage + getUpdates command polling)."""

from __future__ import annotations

import json
import logging
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable

logger = logging.getLogger(__name__)


class TelegramNotifier:
    """Sends alerts and polls remote commands locked strictly to a single chat_id."""

    def __init__(self, bot_token: str, chat_id: str, timeout: float = 12.0) -> None:
        self.bot_token = bot_token.strip()
        self.chat_id = str(chat_id).strip()
        self.timeout = timeout
        self._last_update_id: int = 0

    @property
    def enabled(self) -> bool:
        return bool(self.bot_token and self.chat_id)

    def _api_call(self, method: str, payload: dict[str, Any]) -> dict[str, Any]:
        if not self.enabled:
            return {"ok": False, "description": "Telegram not configured"}
        url = f"https://api.telegram.org/bot{self.bot_token}/{method}"
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=data,
            headers={"Content-Type": "application/json; charset=utf-8"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            logger.warning("Telegram API %s failed: %s", method, exc)
            return {"ok": False, "description": str(exc)}

    def send(self, text: str, *, parse_mode: str | None = None) -> bool:
        if not self.enabled:
            logger.info("[Telegram disabled] %s", text)
            return False
        payload: dict[str, Any] = {
            "chat_id": self.chat_id,
            "text": text,
            "disable_web_page_preview": True,
        }
        if parse_mode:
            payload["parse_mode"] = parse_mode
        res = self._api_call("sendMessage", payload)
        return bool(res.get("ok"))

    def poll_commands(self, handler: Callable[[str], str | None]) -> None:
        """Fetch pending updates and invoke `handler(command_text)` for authorized messages only."""
        if not self.enabled:
            return
        payload: dict[str, Any] = {"timeout": 0, "allowed_updates": ["message"]}
        if self._last_update_id > 0:
            payload["offset"] = self._last_update_id + 1
        res = self._api_call("getUpdates", payload)
        if not res.get("ok"):
            return
        for update in res.get("result", []):
            uid = int(update.get("update_id", 0))
            if uid > self._last_update_id:
                self._last_update_id = uid
            msg = update.get("message") or {}
            chat = msg.get("chat") or {}
            sender_chat_id = str(chat.get("id", ""))
            if sender_chat_id != self.chat_id:
                logger.warning("Ignored unauthorized Telegram message from chat_id=%s", sender_chat_id)
                continue
            text = str(msg.get("text") or "").strip()
            if not text.startswith("/"):
                continue
            try:
                reply = handler(text)
                if reply:
                    self.send(reply)
            except Exception as exc:
                logger.exception("Error handling Telegram command %r", text)
                self.send(f"명령 처리 중 오류 발생: {exc}")
