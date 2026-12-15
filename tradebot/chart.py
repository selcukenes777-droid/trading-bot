"""Chart reading: RSI on hourly prices, to buy dips and avoid buying spikes."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


def rsi_series(closes: np.ndarray, period: int = 14) -> np.ndarray:
    """Wilder's RSI for every hour (NaN until there is enough data)."""
    closes = np.asarray(closes, dtype=float)
    out = np.full(len(closes), np.nan)
    if len(closes) <= period:
        return out
    diff = np.diff(closes)
    gain, loss = np.clip(diff, 0, None), np.clip(-diff, 0, None)
    avg_g, avg_l = gain[:period].mean(), loss[:period].mean()
    for i in range(period, len(closes)):
        if i > period:
            avg_g = (avg_g * (period - 1) + gain[i - 1]) / period
            avg_l = (avg_l * (period - 1) + loss[i - 1]) / period
        out[i] = 100.0 if avg_l == 0 else 100 - 100 / (1 + avg_g / avg_l)
    return out


@dataclass
class ChartView:
    rsi: float
    setup: str  # "dip" (oversold, possible bounce), "spike" (overbought), or "normal"
    change_24h_pct: float


def read_chart(closes: np.ndarray, period: int, dip_rsi: float, spike_rsi: float) -> ChartView:
    r = rsi_series(closes, period)[-1]
    change = (closes[-1] / closes[-25] - 1) * 100 if len(closes) > 25 else 0.0
    setup = "dip" if r <= dip_rsi else "spike" if r >= spike_rsi else "normal"
    return ChartView(float(r), setup, float(change))


def similar_moments(closes: np.ndarray, period: int, dip_rsi: float, horizon: int,
                    spike_rsi: float | None = None) -> np.ndarray:
    """Past hours when the chart was also a dip (or, with spike_rsi, also a spike),
    as start indices into the hourly returns."""
    r = rsi_series(closes, period)
    idx = np.where(r >= spike_rsi)[0] if spike_rsi is not None else np.where(r <= dip_rsi)[0]
    return idx[idx + horizon < len(closes)]
