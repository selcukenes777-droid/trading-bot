import json
from datetime import timedelta

from tests.conftest import NOW, FakeMarket, make_articles
from tradebot import papertest
from tradebot.agent import Agent


def test_week_runs_then_finishes(tmp_path, monkeypatch):
    cfg_path = tmp_path / "pt.yaml"
    cfg_path.write_text(
        f"mode: paper\nstate_dir: {tmp_path / 'st'}\nrisk: {{budget: 200, max_position: 50, max_daily_loss: 20}}\n"
        "approval: {method: none}\nsimulation: {seed: 1, news_drift_bps_per_hour: 40}\n"
    )
    market = FakeMarket()
    real_init = Agent.__init__

    def fake_init(self, cfg, **kw):
        from tradebot.broker import PaperBroker
        real_init(self, cfg, market=market, broker=PaperBroker(market, 0.6), approver=kw.get("approver"),
                  news_fetcher=lambda f, h: make_articles(NOW))

    monkeypatch.setattr(Agent, "__init__", fake_init)
    clock = [NOW]
    monkeypatch.setattr(papertest, "utcnow", lambda: clock[0])
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))

    papertest.main(["--config", str(cfg_path)])
    text = summary.read_text()
    assert "Running: day 1 of 7" in text and "| BTC |" in text

    clock[0] = NOW + timedelta(days=7, minutes=1)
    papertest.main(["--config", str(cfg_path)])
    meta = json.loads((tmp_path / "st" / "test.json").read_text())
    assert meta["finished"] and meta["runs"] == 2
    final = (tmp_path / "st" / "results.md").read_text()
    assert "**Finished**" in final and "test ended" in final
