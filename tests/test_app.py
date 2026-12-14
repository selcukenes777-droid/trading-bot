import json
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from tests.conftest import DAY, NOW, FakeMarket, make_articles
from tradebot.agent import Agent
from tradebot.app import AppController, make_handler
from tradebot.approval import AppApprover, EitherApprover
from tradebot.broker import PaperBroker
from tradebot.config import Config, load_overrides

TOKEN = "correct-horse-battery"


@pytest.fixture
def app(tmp_path):
    cfg = Config(state_dir=str(tmp_path))
    cfg.simulation.seed = 1
    cfg.simulation.news_drift_bps_per_hour = 40
    approvals = AppApprover()
    market = FakeMarket()
    agent = Agent(cfg, market=market, broker=PaperBroker(market, 0.6), approver=approvals,
                  news_fetcher=lambda feeds, hours: make_articles(NOW))
    ctrl = AppController(cfg, agent, approvals)
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(ctrl, TOKEN))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"

    def call(path, body=None, token=TOKEN):
        req = urllib.request.Request(base + path, method="POST" if body is not None else "GET")
        if token:
            req.add_header("Authorization", "Bearer " + token)
        data = None
        if body is not None:
            req.add_header("Content-Type", "application/json")
            data = json.dumps(body).encode()
        try:
            with urllib.request.urlopen(req, data, timeout=10) as r:
                raw = r.read()
                return r.status, (json.loads(raw) if path.startswith("/api/") else raw)
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    call.base = base
    yield call, agent, cfg
    server.shutdown()


def test_serves_app_page_without_login(app):
    call, *_ = app
    code, body = call("/", token=None)
    assert code == 200 and b"Trading Bot" in body


def test_api_needs_password(app):
    call, *_ = app
    assert call("/api/status", token=None)[0] == 401
    assert call("/api/status", token="wrong-password-123")[0] == 401


def test_status_shows_positions(app):
    call, agent, _ = app
    agent.run_cycle(NOW)
    code, s = call("/api/status")
    assert code == 200 and s["mode"] == "paper"
    assert [p["coin"] for p in s["positions"]] == ["BTC"]
    assert s["positions"][0]["pnl"] is not None


def test_approve_from_app(app):
    call, agent, cfg = app
    cfg.approval.ask_during_day = True
    t = threading.Thread(target=agent.run_cycle, args=(DAY,))
    t.start()
    for _ in range(50):
        pending = call("/api/status")[1]["pending_approvals"]
        if pending:
            break
        time.sleep(0.1)
    assert pending and "BTC" in pending[0]["message"]
    assert call(f"/api/approvals/{pending[0]['id']}", {"approve": True}) == (200, {"ok": True})
    t.join(5)
    assert "BTC" in agent.state.positions


def test_sell_now_and_trades(app):
    call, agent, _ = app
    agent.run_cycle(NOW)
    code, trade = call("/api/positions/BTC/sell", {})
    assert code == 200 and trade["reason"] == "manual"
    assert agent.state.positions == {}
    assert call("/api/trades")[1][0]["coin"] == "BTC"
    assert call("/api/positions/BTC/sell", {})[0] == 404


def test_halt_and_resume(app):
    call, agent, _ = app
    call("/api/halt", {})
    assert agent.state.halted
    agent.run_cycle(NOW)
    assert agent.state.positions == {}
    call("/api/resume", {})
    assert not agent.state.halted


def test_settings_update_validates_and_persists(app):
    call, agent, cfg = app
    code, s = call("/api/settings", {"risk.max_daily_loss": 5, "approval.day_start": "09:30"})
    assert code == 200 and s["risk.max_daily_loss"] == 5 and cfg.approval.day_start == "09:30"
    # cannot switch to real money from the app
    assert call("/api/settings", {"mode": "live"})[0] == 400
    # invalid values change nothing
    assert call("/api/settings", {"risk.max_position": 10_000, "risk.budget": 1})[0] == 400
    assert cfg.risk.budget == 100
    reloaded = load_overrides(Config(state_dir=cfg.state_dir))
    assert reloaded.risk.max_daily_loss == 5


def test_post_requires_json(app):
    call, agent, _ = app
    req = urllib.request.Request(call.base + "/api/halt", data=b"x=1", method="POST")
    req.add_header("Authorization", "Bearer " + TOKEN)
    req.add_header("Content-Type", "application/x-www-form-urlencoded")
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(req, timeout=5)
    assert e.value.code == 415 and not agent.state.halted


def test_either_approver_first_answer_wins():
    app_appr = AppApprover()

    class Slow:
        def ask(self, message, timeout_s, cancel=None):
            cancel.wait(timeout_s)
            return None

    either = EitherApprover([Slow(), app_appr])
    result = {}
    t = threading.Thread(target=lambda: result.setdefault("v", either.ask("hi", 5)))
    t.start()
    for _ in range(50):
        if app_appr.list_pending():
            break
        time.sleep(0.05)
    app_appr.decide(app_appr.list_pending()[0]["id"], False)
    t.join(5)
    assert result["v"] is False


def test_login_guard_locks_out_after_failures():
    from tradebot.app import LoginGuard

    g = LoginGuard(max_failures=3, lockout_s=60)
    for _ in range(3):
        assert not g.locked("1.2.3.4")
        g.fail("1.2.3.4")
    assert g.locked("1.2.3.4")
    assert not g.locked("5.6.7.8")


def test_push_subscribe_and_notify_on_approval(app, monkeypatch):
    call, agent, cfg = app
    from tradebot.app import approval_notification

    code, info = call("/api/push/key")
    assert code == 200 and len(info["key"]) > 80 and info["devices"] == 0
    sub = {"endpoint": "https://push.example.com/abc", "keys": {"p256dh": "x" * 20, "auth": "y" * 10}}
    assert call("/api/push/subscribe", sub)[1]["devices"] == 1
    assert call("/api/push/subscribe", {"endpoint": "http://bad"})[0] == 400

    sent = []
    import pywebpush
    monkeypatch.setattr(pywebpush, "webpush", lambda s, data, **kw: sent.append(json.loads(data)))
    assert call("/api/push/test", {})[1] == {"sent": 1}
    assert sent[-1]["title"] == "Trading bot"

    text = approval_notification("[PAPER] Proposed BUY BTC-GBP: 25.00 GBP at ~1\nNews...\n  expected +1.00%, P(profit) 60%")
    assert text.startswith("[PAPER] BUY BTC-GBP") and "expected +1.00%" in text

    call("/api/push/unsubscribe", {"endpoint": sub["endpoint"]})
    assert call("/api/push/key")[1]["devices"] == 0


def test_approval_request_triggers_push(tmp_path):
    from tradebot.app import wire_notifications

    calls = []

    class FakePush:
        def send_async(self, title, body, **kw):
            calls.append((title, body, kw))

    appr = AppApprover()
    wire_notifications(appr, FakePush())
    assert appr.ask("[PAPER] Proposed BUY BTC-GBP: 1\n expected +1%", 0.05) is None
    assert calls[0][0] == "Approve this trade?" and calls[0][2]["urgent"] is True
    appr.notify("SOLD BTC")
    assert calls[1] == ("Trading bot", "SOLD BTC", {"url": "/#trades"})
