"""Monte Carlo check run before every trade.

Simulates N (default 5,000) possible price paths for the next `horizon_hours`
by resampling blocks of real recent hourly returns (a block bootstrap, which
keeps the coin's actual volatility and fat tails). Each path is traded exactly
like the bot would: exit at take-profit, stop-loss (at the hourly price where it
was crossed, so gaps/slippage count), or when time runs out.
Fees are taken on both sides.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np


@dataclass
class SimResult:
    scenarios: int
    expected_return_pct: float  # mean net return per trade, after fees
    median_return_pct: float
    prob_profit: float  # share of scenarios with net return > 0
    prob_take_profit: float
    prob_stop_loss: float
    var95_pct: float  # 5th percentile return (a bad-but-plausible outcome)
    cvar95_pct: float  # average return of the worst 5% of scenarios
    best_pct: float
    worst_pct: float

    def to_dict(self) -> dict:
        return asdict(self)


def log_returns(closes: np.ndarray) -> np.ndarray:
    closes = np.asarray(closes, dtype=float)
    if len(closes) < 50:
        raise ValueError("Need at least 50 hourly prices to simulate")
    return np.diff(np.log(closes))


def simulate(
    closes: np.ndarray,
    *,
    scenarios: int = 5000,
    horizon_hours: int = 24,
    block_size: int = 6,
    take_profit_pct: float = 4.0,
    stop_loss_pct: float = 2.5,
    fee_pct_per_side: float = 0.6,
    drift_per_hour: float = 0.0,
    trail_start_pct: float = 0.0,
    trail_pct: float = 0.0,
    setup_starts: np.ndarray | None = None,
    seed: int | None = None,
    side: str = "long",
) -> SimResult:
    """side="short" bets on a fall: profit when the price goes down (paper trading only)."""
    rng = np.random.default_rng(seed)
    rets = log_returns(closes)
    # Remove the historical trend so the sim does not just extrapolate the last
    # month; the only directional view is the explicit news drift.
    rets = rets - rets.mean() + drift_per_hour

    n = len(rets)
    setup = None
    if setup_starts is not None:
        setup = np.asarray(setup_starts, dtype=int)
        setup = setup[(setup >= 0) & (setup + horizon_hours <= n)]
    if setup is not None and len(setup) >= 20:
        # Chart setup mode: replay the real 24h that followed past moments when the
        # chart looked like it does now (e.g. the same kind of dip).
        picks = rng.choice(setup, size=scenarios)
        idx = picks[:, None] + np.arange(horizon_hours)[None, :]
    else:
        block_size = max(1, min(block_size, n))
        n_blocks = -(-horizon_hours // block_size)
        starts = rng.integers(0, n - block_size + 1, size=(scenarios, n_blocks))
        idx = (starts[:, :, None] + np.arange(block_size)[None, None, :]).reshape(scenarios, -1)[:, :horizon_hours]
    paths = np.cumsum(rets[idx], axis=1)  # log price relative to entry

    short = side == "short"
    if short:  # take profit when the price falls, stop loss when it rises
        hit_tp = paths <= np.log(max(1e-9, 1 - take_profit_pct / 100))
        hit_sl = paths >= np.log1p(stop_loss_pct / 100)
    else:
        hit_tp = paths >= np.log1p(take_profit_pct / 100)
        hit_sl = paths <= np.log1p(-stop_loss_pct / 100)
    big = horizon_hours + 1
    first_tp = np.where(hit_tp.any(axis=1), hit_tp.argmax(axis=1), big)
    first_sl = np.where(hit_sl.any(axis=1), hit_sl.argmax(axis=1), big)

    if trail_pct > 0:
        # Trailing stop: once up trail_start_pct, sell if it falls trail_pct from its peak.
        if short:  # once down trail_start_pct, cover if it bounces trail_pct from its low
            low = np.minimum.accumulate(paths, axis=1)
            armed = low <= np.log1p(-trail_start_pct / 100)
            hit_tr = armed & (paths >= low + np.log1p(trail_pct / 100))
        else:
            peak = np.maximum.accumulate(paths, axis=1)
            armed = peak >= np.log1p(trail_start_pct / 100)
            hit_tr = armed & (paths <= peak + np.log1p(-trail_pct / 100))
        first_tr = np.where(hit_tr.any(axis=1), hit_tr.argmax(axis=1), big)
        tr_first = (first_tr < first_tp) & (first_tr < first_sl)
        first_tp = np.where(tr_first, big, first_tp)
        first_sl = np.where(tr_first, big, first_sl)
    else:
        first_tr = np.full(scenarios, big)
        tr_first = np.zeros(scenarios, dtype=bool)

    exit_log = paths[:, -1].copy()
    rows_all = np.arange(scenarios)
    exit_log[tr_first] = paths[rows_all[tr_first], first_tr[tr_first]]
    tp_first = first_tp < first_sl
    sl_first = first_sl < first_tp  # ties (same hour) count as stop-loss: be pessimistic
    sl_first |= (first_sl == first_tp) & (first_sl < big)
    tp_first &= ~sl_first
    # Exit at the hourly price where the level was crossed, not exactly at the
    # level: real stops slip when the price gaps through them.
    rows = np.arange(scenarios)
    exit_log[tp_first] = paths[rows[tp_first], first_tp[tp_first]]
    exit_log[sl_first] = paths[rows[sl_first], first_sl[sl_first]]

    fee = fee_pct_per_side / 100
    gross = np.exp(exit_log)
    if short:  # value of a short = stake + (entry - exit) * size, minus fees both sides
        net = ((2 - gross) - gross * fee) / (1 + fee) - 1
    else:
        net = gross * (1 - fee) / (1 + fee) - 1  # buy with fee, sell with fee
    net_pct = net * 100

    worst = np.sort(net_pct)[: max(1, scenarios // 20)]
    return SimResult(
        scenarios=scenarios,
        expected_return_pct=float(net_pct.mean()),
        median_return_pct=float(np.median(net_pct)),
        prob_profit=float((net > 0).mean()),
        prob_take_profit=float(tp_first.mean()),
        prob_stop_loss=float(sl_first.mean()),
        var95_pct=float(np.percentile(net_pct, 5)),
        cvar95_pct=float(worst.mean()),
        best_pct=float(net_pct.max()),
        worst_pct=float(net_pct.min()),
    )
