import numpy as np
import pytest
from datetime import datetime, timedelta, timezone

from tradebot.news import Article


class FakeMarket:
    def __init__(self, prices=None, seed=0):
        self.prices = prices or {}
        rng = np.random.default_rng(seed)
        self.closes = 100 * np.exp(np.cumsum(rng.normal(0, 0.008, 720)))

    def hourly_closes(self, product_id, hours):
        return self.closes

    def price(self, product_id):
        return self.prices.get(product_id, float(self.closes[-1]))


class FakeApprover:
    def __init__(self, answer=True):
        self.answer = answer
        self.asked = []

    def ask(self, message, timeout_s):
        self.asked.append(message)
        return self.answer


NOW = datetime(2026, 12, 14, 3, 0, tzinfo=timezone.utc)  # 03:00 London (night)
DAY = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)  # 12:00 London (day)


def make_articles(now):
    t = now - timedelta(hours=1)
    return [
        Article("Bitcoin surges to record high as ETF inflows soar", "", "", t, "x"),
        Article("Bitcoin rally continues, analysts bullish", "", "", t, "x"),
        Article("Ethereum hit by exploit, funds stolen", "", "", t, "x"),
        Article("Ethereum price drops after hack", "", "", t, "x"),
    ]


@pytest.fixture
def articles():
    return make_articles
