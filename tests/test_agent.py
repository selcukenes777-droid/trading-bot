from datetime import timedelta

import pytest

from tests.conftest import DAY, NOW, FakeApprover, FakeMarket, make_articles
from tradebot.agent import Agent
from tradebot.broker import CoinbaseBroker, PaperBroker
from tradebot.config import Config, load_config


def make_agent(tmp_path, approver=None, market=None, ask=False, **overrides):
    cfg = Config(state_dir=str(tmp_path))
    cfg.approval.ask_during_day = ask
    cfg.simulation.seed = 1
    # Generous drift so the synthetic BTC trade passes the checks in tests.
    cfg.simulation.news_drift_bps_per_hour = 40
    for k, v in overrides.items():
        setattr(cfg.risk, k, v)
    market = market or FakeMarket()
    return Agent(cfg, market=market, broker=PaperBroker(market, 0.6), approver=approver or FakeApprover(),
                 news_fetcher=lambda feeds, hours: make_articles(NOW))


def test_night_trade_buys_best_positive_coin_without_asking(tmp_path):
    approver = FakeApprover()
    agent = make_agent(tmp_path, approver)
    agent.run_cycle(NOW)
    assert list(agent.state.positions) == ["BTC"]  # ETH had bad news
    assert approver.asked == []
    pos = agent.state.positions["BTC"]
    assert pos.cost == pytest.approx(100.0)


def test_daytime_asks_and_respects_no(tmp_path):
    approver = FakeApprover(answer=False)
    agent = make_agent(tmp_path, approver, ask=True)
    agent.run_cycle(DAY)
    assert len(approver.asked) == 1 and "5,000 simulated scenarios" in approver.asked[0]
    assert agent.state.positions == {}


def test_daytime_approved_trades(tmp_path):
    agent = make_agent(tmp_path, FakeApprover(answer=True), ask=True)
    agent.run_cycle(DAY)
    assert "BTC" in agent.state.positions


def test_fully_automatic_by_default_during_day(tmp_path):
    approver = FakeApprover(answer=False)
    agent = make_agent(tmp_path, approver)
    agent.run_cycle(DAY)
    assert approver.asked == [] and "BTC" in agent.state.positions


def test_stop_loss_exit_and_daily_limit(tmp_path):
    market = FakeMarket()
    agent = make_agent(tmp_path, market=market, max_daily_loss=1.0, max_position=25)
    # Position size is capped so a stop-loss stays inside the daily loss limit.
    agent.run_cycle(NOW)
    pos = agent.state.positions["BTC"]
    assert pos.cost < 25
    market.prices["BTC-GBP"] = pos.stop_loss_price * 0.98
    agent.run_cycle(NOW + timedelta(hours=1))
    assert agent.state.positions == {}
    assert agent.state.closed[-1].reason == "stop-loss"
    assert agent.state.closed[-1].pnl < 0


def test_time_exit_and_state_persists(tmp_path):
    agent = make_agent(tmp_path)
    agent.run_cycle(NOW)
    again = make_agent(tmp_path)
    assert "BTC" in again.state.positions
    again.run_cycle(NOW + timedelta(hours=25))
    assert again.state.closed[-1].reason == "time limit"
    # cooldown stops an immediate re-buy
    assert "BTC" not in again.state.positions


def test_halt_blocks_new_trades(tmp_path):
    agent = make_agent(tmp_path)
    agent.state.halted = True
    agent.run_cycle(NOW)
    assert agent.state.positions == {}


def test_paper_is_default_and_live_needs_switch(tmp_path, monkeypatch):
    assert Config().mode == "paper"
    monkeypatch.delenv("TRADEBOT_LIVE_CONFIRMED", raising=False)
    with pytest.raises(RuntimeError, match="TRADEBOT_LIVE_CONFIRMED"):
        CoinbaseBroker(FakeMarket())


def test_example_config_is_valid():
    cfg = load_config("config.example.yaml")
    assert cfg.mode == "paper" and cfg.simulation.scenarios == 5000
