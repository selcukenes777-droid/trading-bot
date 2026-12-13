from tests.conftest import NOW, make_articles
from tradebot.config import DEFAULT_COINS
from tradebot.sentiment import mentions, score_coins, score_text


def test_positive_and_negative_text():
    assert score_text("Bitcoin surges to record high") > 0.5
    assert score_text("Exchange hacked, funds stolen") < -0.5
    assert score_text("The weather is nice") == 0


def test_negation_flips():
    assert score_text("SEC does not approve the ETF") < 0


def test_mentions_whole_words():
    assert mentions("ETH is up", ["eth"])
    assert not mentions("Something else entirely", ["eth"])
    assert not mentions("method", ["eth"])


def test_score_coins_picks_good_news():
    res = score_coins(make_articles(NOW), DEFAULT_COINS, 8, NOW)
    assert res["BTC"].score > 0.3 and res["BTC"].articles == 2
    assert res["ETH"].score < -0.3
    assert res["SOL"].articles == 0
