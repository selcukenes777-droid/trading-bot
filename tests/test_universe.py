from tradebot.config import Config
from tradebot.sentiment import mentions
from tradebot.universe import coin_universe


class Market:
    def products(self):
        def p(sym, name, vol, quote="GBP", **kw):
            return {"base_currency_id": sym, "base_name": name, "quote_currency_id": quote, "status": "online",
                    "approximate_quote_24h_volume": str(vol), **kw}
        return [
            p("BTC", "Bitcoin", 9e7), p("PEPE", "Pepe", 3e6), p("ONE", "Harmony", 1e6),
            p("USDT", "Tether", 5e7), p("TINY", "Tiny Coin", 10), p("SOL", "Solana", 2e7, quote="USD"),
            p("ADA", "Cardano", 5e6, trading_disabled=True),
        ]


def test_auto_universe_filters_and_aliases():
    coins = coin_universe(Config(), Market())
    assert list(coins) == ["BTC", "PEPE", "ONE"]
    assert coins["PEPE"] == ["PEPE", "pepe"]
    assert coins["ONE"] == ["harmony"]  # ambiguous ticker: name only


def test_fixed_list_and_fallback():
    cfg = Config(coins={"BTC": ["bitcoin"]})
    assert coin_universe(cfg, Market()) == {"BTC": ["bitcoin"]}

    class Broken:
        def products(self):
            raise OSError("down")
    assert "ETH" in coin_universe(Config(), Broken())


def test_ticker_aliases_are_case_sensitive():
    assert mentions("PEPE jumps 20%", ["PEPE"])
    assert not mentions("pepe the frog meme", ["PEPE"])
    assert mentions("Harmony upgrade launches", ["harmony"])
