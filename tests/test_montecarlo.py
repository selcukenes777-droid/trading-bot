import numpy as np
import pytest

from tradebot.montecarlo import simulate


@pytest.fixture
def closes():
    rng = np.random.default_rng(1)
    return 100 * np.exp(np.cumsum(rng.normal(0, 0.01, 720)))


def test_runs_5000_scenarios(closes):
    r = simulate(closes, scenarios=5000, seed=1)
    assert r.scenarios == 5000
    assert 0 <= r.prob_profit <= 1
    eps = 1e-9
    assert r.worst_pct - eps <= r.cvar95_pct <= r.var95_pct + eps <= r.median_return_pct + 2 * eps <= r.best_pct + 3 * eps


def test_exits_near_tp_and_sl(closes):
    r = simulate(closes, take_profit_pct=3, stop_loss_pct=2, fee_pct_per_side=0, seed=2)
    # exits happen at the first hourly close past the level, so a bit of overshoot is allowed
    assert 3.0 <= r.best_pct < 8.0
    assert -8.0 < r.worst_pct <= -2.0
    assert r.prob_take_profit + r.prob_stop_loss <= 1


def test_no_drift_means_fees_lose_on_average(closes):
    r = simulate(closes, fee_pct_per_side=0.6, drift_per_hour=0, seed=3)
    assert r.expected_return_pct < 0


def test_positive_drift_helps(closes):
    base = simulate(closes, drift_per_hour=0, seed=4)
    up = simulate(closes, drift_per_hour=0.001, seed=4)
    assert up.expected_return_pct > base.expected_return_pct
    assert up.prob_profit > base.prob_profit


def test_reproducible_with_seed(closes):
    assert simulate(closes, seed=7) == simulate(closes, seed=7)
