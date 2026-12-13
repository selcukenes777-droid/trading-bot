"""Daytime permission: during UK daytime the bot asks before every new trade."""

from __future__ import annotations

import logging
import os
import select
import sys
import time
import uuid
from datetime import datetime, time as dtime
from zoneinfo import ZoneInfo

import requests

from .config import ApprovalConfig

log = logging.getLogger(__name__)


def _parse_hhmm(value: str) -> dtime:
    h, m = value.split(":")
    return dtime(int(h), int(m))


def is_daytime(cfg: ApprovalConfig, now: datetime) -> bool:
    local = now.astimezone(ZoneInfo(cfg.timezone)).time()
    start, end = _parse_hhmm(cfg.day_start), _parse_hhmm(cfg.day_end)
    if start <= end:
        return start <= local < end
    return local >= start or local < end  # window that crosses midnight


class ConsoleApprover:
    """Ask in the terminal. Only works when you are watching the terminal."""

    def ask(self, message: str, timeout_s: float) -> bool:
        print("\n" + "=" * 60 + f"\n{message}\nApprove this trade? [y/N] ", end="", flush=True)
        ready, _, _ = select.select([sys.stdin], [], [], timeout_s)
        if not ready:
            print("\n(no answer, skipping)")
            return False
        return sys.stdin.readline().strip().lower() in ("y", "yes")


class TelegramApprover:
    """Ask on your phone via a Telegram bot with Approve / Reject buttons.

    Needs TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in the environment.
    """

    def __init__(self):
        self.token = os.getenv("TELEGRAM_BOT_TOKEN")
        self.chat_id = os.getenv("TELEGRAM_CHAT_ID")
        if not self.token or not self.chat_id:
            raise RuntimeError("TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID must be set for Telegram approval.")
        self.base = f"https://api.telegram.org/bot{self.token}"
        self.offset: int | None = None

    def _call(self, method: str, **params):
        resp = requests.post(f"{self.base}/{method}", json=params, timeout=40)
        resp.raise_for_status()
        return resp.json()["result"]

    def notify(self, message: str) -> None:
        try:
            self._call("sendMessage", chat_id=self.chat_id, text=message)
        except Exception as exc:
            log.warning("Telegram notify failed: %s", exc)

    def ask(self, message: str, timeout_s: float) -> bool:
        req = uuid.uuid4().hex[:10]
        sent = self._call(
            "sendMessage",
            chat_id=self.chat_id,
            text=message,
            reply_markup={
                "inline_keyboard": [
                    [
                        {"text": "✅ Approve", "callback_data": f"yes:{req}"},
                        {"text": "❌ Reject", "callback_data": f"no:{req}"},
                    ]
                ]
            },
        )
        deadline = time.time() + timeout_s
        answer: bool | None = None
        while answer is None and time.time() < deadline:
            wait = int(min(30, max(1, deadline - time.time())))
            params = {"timeout": wait, "allowed_updates": ["callback_query"]}
            if self.offset is not None:
                params["offset"] = self.offset
            for upd in self._call("getUpdates", **params):
                self.offset = upd["update_id"] + 1
                cq = upd.get("callback_query")
                if not cq or str(cq.get("message", {}).get("chat", {}).get("id")) != str(self.chat_id):
                    continue
                choice, _, rid = (cq.get("data") or "").partition(":")
                if rid != req:
                    continue
                self._call("answerCallbackQuery", callback_query_id=cq["id"])
                answer = choice == "yes"
        result = bool(answer)
        status = "approved ✅" if result else ("rejected ❌" if answer is False else "timed out, skipped ⏱")
        try:
            self._call(
                "editMessageText",
                chat_id=self.chat_id,
                message_id=sent["message_id"],
                text=f"{message}\n\n→ {status}",
            )
        except Exception:
            pass
        return result


class AutoApprover:
    def ask(self, message: str, timeout_s: float) -> bool:
        return True


def make_approver(cfg: ApprovalConfig):
    if cfg.method == "telegram":
        return TelegramApprover()
    if cfg.method == "console":
        return ConsoleApprover()
    return AutoApprover()


def needs_permission(cfg: ApprovalConfig, now: datetime) -> bool | None:
    """True = ask first, False = trade automatically, None = don't trade now."""
    if cfg.method == "none":
        return False
    if is_daytime(cfg, now):
        return True
    return False if cfg.trade_at_night else None
