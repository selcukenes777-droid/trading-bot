"""Web Push notifications to your phone or computer (no app store, no third-party service).

The bot makes its own VAPID key pair on first use (state/vapid_private.pem).
Each browser that taps "Turn on notifications" in the app is stored in
state/push_subscriptions.json.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import threading
from pathlib import Path

log = logging.getLogger(__name__)

# Push services (Apple especially) need a contact in the VAPID claims: a mailto: address or
# an https://host URL (no path). Set TRADEBOT_PUSH_CONTACT to change it.
def default_contact() -> str:
    domain = os.getenv("DOMAIN", "").strip()
    return f"https://{domain}" if domain else "https://github.com"


class PushNotifier:
    def __init__(self, state_dir: str | Path):
        self.dir = Path(state_dir)
        self.key_path = self.dir / "vapid_private.pem"
        self.subs_path = self.dir / "push_subscriptions.json"
        self.lock = threading.Lock()
        self.contact = os.getenv("TRADEBOT_PUSH_CONTACT") or default_contact()
        self._vapid = None

    # ------------------------------------------------------------ keys
    def _load_vapid(self):
        if self._vapid is None:
            from py_vapid import Vapid02

            self.dir.mkdir(parents=True, exist_ok=True)
            if self.key_path.exists():
                self._vapid = Vapid02.from_file(str(self.key_path))
            else:
                v = Vapid02()
                v.generate_keys()
                v.save_key(str(self.key_path))
                os.chmod(self.key_path, 0o600)
                self._vapid = v
        return self._vapid

    def public_key(self) -> str:
        """Application server key for the browser (base64url, uncompressed EC point)."""
        from cryptography.hazmat.primitives import serialization

        raw = self._load_vapid().public_key.public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
        )
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

    # ------------------------------------------------------------ subscriptions
    def _subs(self) -> list[dict]:
        if not self.subs_path.exists():
            return []
        try:
            return json.loads(self.subs_path.read_text())
        except ValueError:
            return []

    def _save(self, subs: list[dict]) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self.subs_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(subs, indent=2))
        tmp.replace(self.subs_path)

    @staticmethod
    def _valid(sub: dict) -> bool:
        keys = sub.get("keys") or {}
        return (
            isinstance(sub.get("endpoint"), str)
            and sub["endpoint"].startswith("https://")
            and isinstance(keys.get("p256dh"), str)
            and isinstance(keys.get("auth"), str)
            and len(sub["endpoint"]) < 2000
        )

    def subscribe(self, sub: dict) -> None:
        if not self._valid(sub):
            raise ValueError("invalid push subscription")
        clean = {"endpoint": sub["endpoint"], "keys": {"p256dh": sub["keys"]["p256dh"], "auth": sub["keys"]["auth"]}}
        with self.lock:
            subs = [s for s in self._subs() if s["endpoint"] != clean["endpoint"]]
            subs.append(clean)
            self._save(subs[-20:])  # a handful of devices is plenty

    def unsubscribe(self, endpoint: str) -> None:
        with self.lock:
            self._save([s for s in self._subs() if s["endpoint"] != endpoint])

    def count(self) -> int:
        return len(self._subs())

    # ------------------------------------------------------------ sending
    def send(self, title: str, body: str, url: str = "/", tag: str | None = None, urgent: bool = False) -> int:
        """Send to every subscribed device. Returns how many got it. Never raises."""
        subs = self._subs()
        if not subs:
            return 0
        try:
            from pywebpush import WebPushException, webpush

            vapid = self._load_vapid()
        except Exception as exc:
            log.warning("Push unavailable: %s", exc)
            return 0
        payload = json.dumps({"title": title, "body": body[:400], "url": url, "tag": tag, "urgent": urgent})
        sent, dead = 0, []
        for sub in subs:
            try:
                webpush(
                    sub, payload, vapid_private_key=vapid, vapid_claims={"sub": self.contact},
                    ttl=600 if urgent else 3600, timeout=10, headers={"Urgency": "high" if urgent else "normal"},
                )
                sent += 1
            except WebPushException as exc:
                status = getattr(exc.response, "status_code", None)
                if status in (404, 410):  # browser unsubscribed or expired
                    dead.append(sub["endpoint"])
                else:
                    log.warning("Push failed (%s): %s", status, exc)
            except Exception as exc:
                log.warning("Push failed: %s", exc)
        for ep in dead:
            self.unsubscribe(ep)
        return sent

    def send_async(self, *args, **kwargs) -> None:
        threading.Thread(target=self.send, args=args, kwargs=kwargs, daemon=True).start()
