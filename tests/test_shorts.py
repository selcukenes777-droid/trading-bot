from datetime import timedelta

import numpy as np
import pytest

from tests.conftest import NOW, FakeMarket
from tests.test_agent import make_agent
from tradebot.config import Config
from tradebot.montecarlo import simulate
from tradebot.risk import Position


def test_short_sim_profits_from_falling_prices():
    rng = np.random.default_rng(4)
    closes = 100 * np.exp(np.cumsum(rng.normal(0, 0.01, 1500)))
    falling = dict(take_profit_pct=50, stop_loss_pct=10, fee_pct_per_side=0, drift_per_hour=-0.003, seed=1)
    short = simulate(closes, side="short", **falling)
    long = simulate(closes, side="long", **falling)
    assert short.expected_return_pct > 0 > long.expected_return_pct
    assert short.prob_profit > 0.5 > long.prob_profit


def test_short_position_value():
    p = Position("BTC", "BTC-GBP", 1.0, 100.0, 100.0, 50.0, 110.0, "", "", "x", side="short")
    assert p.value(90.0, 0) == pytest.approx(110.0)  # price fell 10%: short made 10
    assert p.value(110.0, 0) == pytest.approx(90.0)


def test_shorts_refused_in_live_mode():
    cfg = Config(mode="live")
    cfg.shorts.enabled = True
    with pytest.raises(ValueError):
        cfg.validate()


def test_agent_shorts_bad_news_coin_and_closes_at_profit(tmp_path):
    market = FakeMarket()
    agent = make_agent(tmp_path, market=market)
    agent.cfg.shorts.enabled = True
    agent.cfg.coins = {"ETH": ["Ethereum", "ETH"]}  # only the coin with bad news
    agent.run_cycle(NOW)
    pos = agent.state.positions["ETH"]
    assert pos.side == "short" and pos.stop_loss_price > pos.entry_price > pos.take_profit_price
    market.prices["ETH-GBP"] = pos.entry_price * 0.94  # falls 6%: trailing armed
    agent.manage_exits(NOW + timedelta(hours=1))
    market.prices["ETH-GBP"] = pos.entry_price * 0.94 * 1.035  # bounces 3.5% off the low
    agent.manage_exits(NOW + timedelta(hours=2))
    t = agent.state.closed[-1]
    assert t.side == "short" and t.reason.startswith("trailing stop") and t.pnl > 0


def test_no_shorts_when_disabled(tmp_path):
    agent = make_agent(tmp_path)
    agent.cfg.coins = {"ETH": ["Ethereum", "ETH"]}
    agent.run_cycle(NOW)
    assert "ETH" not in agent.state.positions
