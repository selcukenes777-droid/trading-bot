"""Daytime permission: during UK daytime the bot asks before every new trade."""

from __future__ import annotations

import logging
import os
import select
import sys
import threading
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

    def ask(self, message: str, timeout_s: float, cancel: threading.Event | None = None) -> bool | None:
        print("\n" + "=" * 60 + f"\n{message}\nApprove this trade? [y/N] ", end="", flush=True)
        ready, _, _ = select.select([sys.stdin], [], [], timeout_s)
        if not ready:
            print("\n(no answer, skipping)")
            return None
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

    def ask(self, message: str, timeout_s: float, cancel: threading.Event | None = None) -> bool | None:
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
        while answer is None and time.time() < deadline and not (cancel and cancel.is_set()):
            wait = int(min(5, max(1, deadline - time.time())))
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
        if answer is None and cancel and cancel.is_set():
            status = "answered in the app"
        else:
            status = {True: "approved ✅", False: "rejected ❌", None: "timed out, skipped ⏱"}[answer]
        try:
            self._call(
                "editMessageText",
                chat_id=self.chat_id,
                message_id=sent["message_id"],
                text=f"{message}\n\n→ {status}",
            )
        except Exception:
            pass
        return answer


class AutoApprover:
    def ask(self, message: str, timeout_s: float, cancel: threading.Event | None = None) -> bool | None:
        return True


class AppApprover:
    """Approvals shown in the web app. The app calls decide()."""

    def __init__(self, on_request=None, on_notify=None):
        self.lock = threading.Lock()
        self.pending: dict[str, dict] = {}
        self.on_request = on_request  # called (request_id, message) when a trade needs an answer
        self.on_notify = on_notify  # called (message) for buys/sells

    def notify(self, message: str) -> None:
        if self.on_notify:
            self.on_notify(message)

    def list_pending(self) -> list[dict]:
        with self.lock:
            return [
                {"id": rid, "message": p["message"], "expires_at": p["expires_at"]}
                for rid, p in self.pending.items()
            ]

    def decide(self, request_id: str, approve: bool) -> bool:
        with self.lock:
            p = self.pending.get(request_id)
            if not p:
                return False
            p["answer"] = approve
            p["event"].set()
            return True

    def ask(self, message: str, timeout_s: float, cancel: threading.Event | None = None) -> bool | None:
        rid = uuid.uuid4().hex[:12]
        event = threading.Event()
        with self.lock:
            self.pending[rid] = {"message": message, "expires_at": time.time() + timeout_s,
                                 "event": event, "answer": None}
        if self.on_request:
            try:
                self.on_request(rid, message)
            except Exception as exc:
                log.warning("Approval notification failed: %s", exc)
        deadline = time.time() + timeout_s
        try:
            while time.time() < deadline and not event.is_set():
                if cancel and cancel.is_set():
                    return None
                event.wait(min(1.0, max(0.0, deadline - time.time())))
            return self.pending[rid]["answer"]
        finally:
            with self.lock:
                self.pending.pop(rid, None)


class EitherApprover:
    """Ask several places at once (e.g. Telegram and the app); the first answer wins."""

    def __init__(self, approvers: list):
        self.approvers = approvers

    def notify(self, message: str) -> None:
        for a in self.approvers:
            if hasattr(a, "notify"):
                a.notify(message)

    def ask(self, message: str, timeout_s: float, cancel: threading.Event | None = None) -> bool | None:
        done = cancel or threading.Event()
        answers: list[bool] = []

        def run(approver):
            try:
                ans = approver.ask(message, timeout_s, done)
            except Exception as exc:
                log.warning("Approver %s failed: %s", type(approver).__name__, exc)
                return
            if ans is not None and not done.is_set():
                answers.append(ans)
                done.set()

        threads = [threading.Thread(target=run, args=(a,), daemon=True) for a in self.approvers]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout_s + 45)
        done.set()
        return answers[0] if answers else None


def make_approver(cfg: ApprovalConfig, app: AppApprover | None = None):
    """Build the approver. If the app is running, its approvals are always offered too."""
    if cfg.method == "none":
        return AutoApprover()
    base = None
    if cfg.method == "telegram":
        base = TelegramApprover()
    elif cfg.method == "console" and app is None:
        base = ConsoleApprover()
    if app is None:
        return base
    return EitherApprover([a for a in (base, app) if a is not None])


def needs_permission(cfg: ApprovalConfig, now: datetime) -> bool | None:
    """True = ask first, False = trade automatically, None = don't trade now."""
    if cfg.method == "none":
        return False
    if is_daytime(cfg, now):
        if not cfg.ask_during_day:
            return False  # fully automatic
        return True
    return False if cfg.trade_at_night else None
