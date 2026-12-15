"""Phone-friendly web app: run the bot and control it from your browser.

    TRADEBOT_APP_TOKEN=<long password> python -m tradebot app

Runs the trading loop in the background and serves the app on
http://127.0.0.1:8080. Open it on your phone and "Add to Home Screen" to
install it like an app. Every API call needs the password (TRADEBOT_APP_TOKEN).
"""

from __future__ import annotations

import hmac
import json
import logging
import os
import re
import threading
import time
from collections import deque
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from zoneinfo import ZoneInfo

from .agent import Agent
from .approval import AppApprover, is_daytime, needs_permission
from .config import Config, apply_overrides, editable_values, save_overrides
from .push import PushNotifier
from .risk import utcnow

log = logging.getLogger(__name__)

WEB_DIR = Path(__file__).parent / "web"
STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/manifest.webmanifest": ("manifest.webmanifest", "application/manifest+json"),
    "/sw.js": ("sw.js", "text/javascript"),
    "/icon.svg": ("icon.svg", "image/svg+xml"),
}
TOKEN_ENV = "TRADEBOT_APP_TOKEN"
MIN_TOKEN_LEN = 12
TRUST_PROXY_ENV = "TRADEBOT_TRUST_PROXY"  # set to 1 when behind Caddy/another reverse proxy
MAX_FAILURES = 10  # wrong passwords per IP ...
LOCKOUT_S = 15 * 60  # ... before that IP is locked out for 15 minutes


class LoginGuard:
    """Locks out an IP after too many wrong passwords."""

    def __init__(self, max_failures: int = MAX_FAILURES, lockout_s: float = LOCKOUT_S):
        self.max_failures, self.lockout_s = max_failures, lockout_s
        self.lock = threading.Lock()
        self.failures: dict[str, list[float]] = {}

    def locked(self, ip: str) -> bool:
        with self.lock:
            recent = [t for t in self.failures.get(ip, []) if time.time() - t < self.lockout_s]
            self.failures[ip] = recent
            return len(recent) >= self.max_failures

    def fail(self, ip: str) -> None:
        with self.lock:
            self.failures.setdefault(ip, []).append(time.time())


class AppController:
    """Everything the app can see and do, independent of HTTP (easy to test)."""

    def __init__(self, cfg: Config, agent: Agent, app_approver: AppApprover, push: PushNotifier | None = None):
        self.cfg = cfg
        self.agent = agent
        self.approvals = app_approver
        self.push = push or PushNotifier(cfg.state_dir)
        self._price_cache: dict[str, tuple[float, float]] = {}
        self._balance_cache: tuple[float, dict | None] = (0.0, None)

    def _price(self, product_id: str) -> float | None:
        cached = self._price_cache.get(product_id)
        if cached and time.time() - cached[0] < 30:
            return cached[1]
        try:
            price = self.agent.broker.price(product_id)
        except Exception:
            return cached[1] if cached else None
        self._price_cache[product_id] = (time.time(), price)
        return price

    def _balances(self) -> dict | None:
        fn = getattr(self.agent.broker, "balances", None)
        if fn is None:
            return None
        ts, cached = self._balance_cache
        if time.time() - ts < 60:
            return cached
        try:
            cached = fn()
        except Exception as exc:
            log.warning("Balance check failed: %s", exc)
        self._balance_cache = (time.time(), cached)
        return cached

    def status(self) -> dict:
        now = utcnow()
        state, risk = self.agent.state, self.agent.risk
        positions, prices = [], {}
        for coin, p in list(state.positions.items()):
            price = self._price(p.product_id)
            if price is not None:
                prices[coin] = price
            value = p.value(price, 0.0) if price is not None else None
            positions.append({
                **asdict(p),
                "price": price,
                "value": value,
                "pnl": value - p.cost if value is not None else None,
                "pnl_pct": (value / p.cost - 1) * 100 if value is not None and p.cost else None,
            })
        closed = list(state.closed)
        local = now.astimezone(ZoneInfo(self.cfg.approval.timezone))
        return {
            "mode": self.cfg.mode,
            "quote": self.cfg.quote_currency,
            "halted": state.halted,
            "now_local": local.strftime("%a %d %b %H:%M %Z"),
            "daytime": is_daytime(self.cfg.approval, now),
            "asks_now": needs_permission(self.cfg.approval, now) is True,
            "approval_method": self.cfg.approval.method,
            "last_cycle_at": self.agent.last_cycle_at,
            "budget": self.cfg.risk.budget,
            "invested": risk.invested(),
            "realized_today": risk.realized_today(now),
            "realized_total": sum(c.pnl for c in closed),
            "todays_loss": risk.todays_loss(now, prices),
            "max_daily_loss": self.cfg.risk.max_daily_loss,
            "trades_total": len(closed),
            "wins": sum(1 for c in closed if c.pnl > 0),
            "positions": positions,
            "balances": self._balances(),
            "pending_approvals": self.approvals.list_pending(),
        }

    def trades(self, limit: int = 100) -> list[dict]:
        return [asdict(c) for c in reversed(self.agent.state.closed[-limit:])]

    def journal(self, event: str, limit: int = 40) -> list[dict]:
        path = self.agent.journal_path
        if not path.exists():
            return []
        out: deque = deque(maxlen=limit)
        with path.open() as f:
            for line in f:
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if rec.get("event") == event:
                    out.append(rec)
        return list(reversed(out))

    def settings(self) -> dict:
        return editable_values(self.cfg)

    def update_settings(self, changes: dict) -> dict:
        apply_overrides(self.cfg, changes)
        save_overrides(self.cfg, changes)
        self.agent._journal("settings", changes=changes)
        return self.settings()

    def set_halted(self, halted: bool) -> None:
        with self.agent.lock:
            self.agent.state.halted = halted
            self.agent._save()
        self.agent._journal("halt" if halted else "resume", source="app")

    def decide(self, request_id: str, approve: bool) -> bool:
        return self.approvals.decide(request_id, approve)

    def sell_now(self, coin: str) -> dict:
        return asdict(self.agent.close_now(coin))

    def push_info(self) -> dict:
        return {"key": self.push.public_key(), "devices": self.push.count()}

    def push_test(self) -> dict:
        sent = self.push.send("Trading bot", "Notifications are working ✅", url="/", tag="test")
        return {"sent": sent}


def approval_notification(message: str) -> str:
    """Short notification text from the full approval message."""
    lines = [l.strip() for l in message.splitlines() if l.strip()]
    first = lines[0].replace("Proposed ", "") if lines else "A trade"
    odds = next((l for l in lines if l.startswith("expected")), "")
    return f"{first}\n{odds}\nTap to approve or reject.".strip()


def wire_notifications(app_approver: AppApprover, push: PushNotifier) -> None:
    app_approver.on_request = lambda rid, msg: push.send_async(
        "Approve this trade?", approval_notification(msg), url="/#approvals", tag=f"approve-{rid}", urgent=True
    )
    app_approver.on_notify = lambda msg: push.send_async("Trading bot", msg, url="/#trades")


def make_handler(ctrl: AppController, token: str, guard: LoginGuard | None = None,
                 trust_proxy: bool | None = None):
    guard = guard or LoginGuard()
    if trust_proxy is None:
        trust_proxy = os.getenv(TRUST_PROXY_ENV, "") == "1"

    class Handler(BaseHTTPRequestHandler):
        server_version = "tradebot"

        def log_message(self, fmt, *args):  # quieter logs
            log.debug("app %s", fmt % args)

        def _send(self, code: int, body: bytes, ctype: str, extra: dict | None = None):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Frame-Options", "DENY")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code: int, data) -> None:
            self._send(code, json.dumps(data).encode(), "application/json")

        def _client_ip(self) -> str:
            if trust_proxy:
                fwd = self.headers.get("X-Forwarded-For", "")
                if fwd:
                    return fwd.split(",")[-1].strip()
            return self.client_address[0]

        def _authed(self) -> bool:
            ip = self._client_ip()
            if guard.locked(ip):
                self._json(429, {"error": "too many wrong passwords, try again in 15 minutes"})
                return False
            header = self.headers.get("Authorization", "")
            given = header[7:] if header.startswith("Bearer ") else ""
            if given and hmac.compare_digest(given.encode(), token.encode()):
                return True
            guard.fail(ip)
            log.warning("Wrong app password from %s", ip)
            time.sleep(1)  # slow down password guessing
            self._json(401, {"error": "wrong password"})
            return False

        def _body(self) -> dict:
            length = int(self.headers.get("Content-Length") or 0)
            if length > 10_000:
                raise ValueError("request too large")
            raw = self.rfile.read(length) if length else b"{}"
            data = json.loads(raw or b"{}")
            if not isinstance(data, dict):
                raise ValueError("expected a JSON object")
            return data

        def do_GET(self):
            path = self.path.split("?")[0]
            if path == "/healthz":
                self._json(200, {"ok": True})
                return
            if path in STATIC:
                name, ctype = STATIC[path]
                self._send(200, (WEB_DIR / name).read_bytes(), ctype)
                return
            if not path.startswith("/api/"):
                self._json(404, {"error": "not found"})
                return
            if not self._authed():
                return
            routes = {
                "/api/push/key": ctrl.push_info,
                "/api/status": ctrl.status,
                "/api/trades": ctrl.trades,
                "/api/simulations": lambda: ctrl.journal("simulated"),
                "/api/settings": ctrl.settings,
            }
            fn = routes.get(path)
            if fn is None:
                self._json(404, {"error": "not found"})
                return
            self._json(200, fn())

        def do_POST(self):
            path = self.path.split("?")[0]
            if not path.startswith("/api/") or not self._authed():
                if not path.startswith("/api/"):
                    self._json(404, {"error": "not found"})
                return
            # Only accept JSON posts: blocks cross-site form submissions.
            if not self.headers.get("Content-Type", "").startswith("application/json"):
                self._json(415, {"error": "send application/json"})
                return
            try:
                body = self._body()
                if path == "/api/halt":
                    ctrl.set_halted(True)
                    self._json(200, {"ok": True})
                elif path == "/api/resume":
                    ctrl.set_halted(False)
                    self._json(200, {"ok": True})
                elif path == "/api/settings":
                    self._json(200, ctrl.update_settings(body))
                elif path == "/api/push/subscribe":
                    ctrl.push.subscribe(body)
                    self._json(200, {"ok": True, "devices": ctrl.push.count()})
                elif path == "/api/push/unsubscribe":
                    ctrl.push.unsubscribe(str(body.get("endpoint", "")))
                    self._json(200, {"ok": True})
                elif path == "/api/push/test":
                    self._json(200, ctrl.push_test())
                elif m := re.fullmatch(r"/api/approvals/([0-9a-f]{6,32})", path):
                    approve = body.get("approve")
                    if not isinstance(approve, bool):
                        raise ValueError("approve must be true or false")
                    ok = ctrl.decide(m.group(1), approve)
                    self._json(200 if ok else 404, {"ok": ok})
                elif m := re.fullmatch(r"/api/positions/([A-Z0-9]{1,12})/sell", path):
                    self._json(200, ctrl.sell_now(m.group(1)))
                else:
                    self._json(404, {"error": "not found"})
            except KeyError:
                self._json(404, {"error": "no such position"})
            except ValueError as exc:
                self._json(400, {"error": str(exc)})
            except Exception as exc:
                log.exception("App request failed")
                self._json(500, {"error": str(exc)})

    return Handler


def serve(cfg: Config, host: str, port: int, run_bot: bool = True) -> None:
    token = os.getenv(TOKEN_ENV, "")
    if len(token) < MIN_TOKEN_LEN:
        raise SystemExit(f"Set {TOKEN_ENV} to a password of at least {MIN_TOKEN_LEN} characters (in .env).")
    push = PushNotifier(cfg.state_dir)
    app_approver = AppApprover()
    wire_notifications(app_approver, push)
    agent = Agent(cfg, app_approver=app_approver)
    ctrl = AppController(cfg, agent, app_approver, push)
    if run_bot:
        threading.Thread(target=agent.run_forever, name="bot", daemon=True).start()
    server = ThreadingHTTPServer((host, port), make_handler(ctrl, token))
    log.info("App running on http://%s:%d (mode=%s)", host, port, cfg.mode)
    if host not in ("127.0.0.1", "localhost") and os.getenv(TRUST_PROXY_ENV) != "1":
        log.warning("App is reachable from other devices. Put it behind HTTPS (e.g. Tailscale or a reverse proxy).")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
