from datetime import timedelta

import numpy as np

from tests.conftest import NOW, FakeApprover, FakeMarket
from tests.test_agent import make_agent
from tradebot.chart import read_chart, rsi_series, similar_moments
from tradebot.montecarlo import simulate


def test_rsi_extremes():
    up = np.linspace(100, 200, 60)
    down = np.linspace(200, 100, 60)
    assert rsi_series(up)[-1] > 95
    assert rsi_series(down)[-1] < 5
    assert read_chart(down, 14, 35, 70).setup == "dip"
    assert read_chart(up, 14, 35, 70).setup == "spike"


def test_similar_moments_and_setup_sim():
    rng = np.random.default_rng(3)
    closes = 100 * np.exp(np.cumsum(rng.normal(0, 0.01, 2000)))
    starts = similar_moments(closes, 14, 35, 24)
    assert len(starts) > 20 and starts.max() + 24 < len(closes)
    r = simulate(closes, setup_starts=starts, seed=1)
    assert r.scenarios == 5000


def test_trailing_stop_in_simulation_limits_givebacks():
    rng = np.random.default_rng(5)
    closes = 100 * np.exp(np.cumsum(rng.normal(0, 0.012, 1500)))
    plain = simulate(closes, take_profit_pct=50, stop_loss_pct=50, fee_pct_per_side=0, seed=2)
    trail = simulate(closes, take_profit_pct=50, stop_loss_pct=50, fee_pct_per_side=0,
                     trail_start_pct=2, trail_pct=1, seed=2)
    assert trail.prob_profit >= plain.prob_profit - 0.05
    assert trail.best_pct < plain.best_pct


def test_trailing_stop_exit(tmp_path):
    market = FakeMarket()
    agent = make_agent(tmp_path, market=market)
    agent.run_cycle(NOW)
    pos = agent.state.positions["BTC"]
    market.prices["BTC-GBP"] = pos.entry_price * 1.035  # up 3.5%: trailing armed
    agent.manage_exits(NOW + timedelta(hours=1))
    market.prices["BTC-GBP"] = pos.entry_price * 1.035 * 0.98  # falls 2% from the high
    agent.manage_exits(NOW + timedelta(hours=2))
    assert agent.state.closed[-1].reason.startswith("trailing stop")
    assert agent.state.closed[-1].pnl > 0


def test_dip_bought_without_news_and_spike_skipped(tmp_path):
    class DipMarket(FakeMarket):
        def hourly_closes(self, product_id, hours):
            c = super().hourly_closes(product_id, hours)
            if product_id.startswith("SOL"):  # sharp recent drop -> dip
                c = c.copy(); c[-10:] = c[-11] * np.linspace(0.99, 0.9, 10)
            if product_id.startswith("BTC"):  # sharp recent rise -> spike
                c = c.copy(); c[-10:] = c[-11] * np.linspace(1.01, 1.1, 10)
            return c

    agent = make_agent(tmp_path, FakeApprover(), market=DipMarket())
    cands = agent.evaluate(NOW)
    coins = {c.coin: c for c in cands}
    assert "BTC" not in coins  # good news, but price spiked: not buying high
    assert "SOL" in coins and coins["SOL"].chart.setup == "dip"
