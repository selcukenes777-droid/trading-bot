"""Which coins the bot watches: every liquid coin on Coinbase, or a fixed list."""

from __future__ import annotations

import logging
import re

from .config import DEFAULT_COINS, Config

log = logging.getLogger(__name__)

# Stablecoins and wrapped tokens: news can't make these go up in a useful way.
SKIP = {"USDT", "USDC", "DAI", "PYUSD", "EURC", "GUSD", "PAX", "USDS", "TUSD", "FDUSD", "USD1", "RLUSD",
        "GBP", "EUR", "USD", "WBTC", "CBBTC", "CBETH", "WETH", "STETH", "WSTETH", "PAXG", "XAUT", "LSETH"}
# Tickers that are also everyday words: only match these by the coin's full name.
AMBIGUOUS = {"ONE", "GAS", "SAND", "AMP", "T", "OP", "MASK", "BOND", "GAL", "FORT", "SUPER", "NEAR", "ACH",
             "POND", "RARE", "SHIB", "ZEN", "RAY", "IO", "HIGH", "TIME", "MORE", "ALL", "ANY", "FUN", "GOOD",
             "RED", "SUN", "MOVE", "BLUR", "TRUMP", "AI", "PRIME", "BEAM", "MEW", "CAT", "DOG", "LOOM"}


def _aliases(symbol: str, name: str) -> list[str]:
    out = [] if symbol in AMBIGUOUS or len(symbol) < 3 else [symbol.upper()]  # UPPERCASE = exact ticker match
    clean = re.sub(r"\s*\(.*?\)", "", name or "").strip()
    if clean and len(clean) >= 3:
        out.append(clean.lower())
    return out


def coin_universe(cfg: Config, market) -> dict[str, list[str]]:
    if isinstance(cfg.coins, dict):
        return cfg.coins
    try:
        products = market.products()
    except Exception as exc:
        log.warning("Couldn't list Coinbase coins (%s); using the default list", exc)
        return dict(DEFAULT_COINS)
    rows, below = [], []
    for p in products:
        if (p.get("quote_currency_id") != cfg.quote_currency or p.get("status") != "online"
                or p.get("trading_disabled") or p.get("is_disabled") or p.get("cancel_only")
                or p.get("limit_only") or p.get("view_only")):
            continue
        sym = p.get("base_currency_id", "")
        if not sym or sym in SKIP:
            continue
        try:
            vol = float(p.get("approximate_quote_24h_volume") or 0)
        except ValueError:
            vol = 0
        if vol < cfg.min_volume_24h:
            below.append((vol, sym))
            continue
        rows.append((vol, sym, p.get("base_name", "")))
    rows.sort(reverse=True)
    below.sort(reverse=True)
    if below:
        log.info("Too little trading to watch: %s", ", ".join(f"{s} ({v:,.0f})" for v, s in below[:15]))
    coins: dict[str, list[str]] = {}
    for _, sym, name in rows[: cfg.max_coins]:
        aliases = DEFAULT_COINS.get(sym) or _aliases(sym, name)
        if aliases:
            coins[sym] = aliases
    if not coins:
        log.warning("No liquid %s coins found; using the default list", cfg.quote_currency)
        return dict(DEFAULT_COINS)
    log.info("Watching %d coins with >= %s %s daily volume", len(coins), f"{cfg.min_volume_24h:,.0f}", cfg.quote_currency)
    return coins
