"""Score news for each coin: which coins have clearly positive news right now?

This is a transparent keyword scorer (no external service), so you can read
exactly why a coin scored well. Each article gets a score from -1 (very
negative) to +1 (very positive); each coin gets a recency-weighted average.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone

from .news import Article

POSITIVE = {
    "surge": 2, "surges": 2, "surged": 2, "soar": 2, "soars": 2, "soared": 2,
    "rally": 2, "rallies": 2, "rallied": 2, "jump": 1, "jumps": 1, "jumped": 1,
    "gain": 1, "gains": 1, "climb": 1, "climbs": 1, "rise": 1, "rises": 1,
    "bullish": 2, "breakout": 2, "record": 1, "all-time high": 3, "ath": 2,
    "approve": 2, "approves": 2, "approved": 2, "approval": 2, "etf": 1,
    "inflow": 2, "inflows": 2, "adoption": 2, "adopts": 2, "partnership": 2,
    "partners": 1, "integrates": 1, "integration": 1, "launch": 1, "launches": 1,
    "upgrade": 1, "upgrades": 1, "accumulate": 1, "accumulating": 1,
    "institutional": 1, "outperform": 2, "outperforms": 2, "recovery": 1,
    "rebound": 1, "rebounds": 1, "milestone": 1, "buy": 1, "buying": 1,
    "legal clarity": 2, "wins": 1, "win": 1, "upbeat": 1, "optimism": 1,
}

NEGATIVE = {
    "crash": 3, "crashes": 3, "plunge": 3, "plunges": 3, "plunged": 3,
    "dump": 2, "dumps": 2, "slump": 2, "slumps": 2, "tumble": 2, "tumbles": 2,
    "fall": 1, "falls": 1, "fell": 1, "drop": 1, "drops": 1, "dropped": 1,
    "decline": 1, "declines": 1, "bearish": 2, "sell-off": 2, "selloff": 2,
    "hack": 3, "hacked": 3, "exploit": 3, "exploited": 3, "breach": 2,
    "stolen": 3, "scam": 3, "fraud": 3, "lawsuit": 2, "sues": 2, "sued": 2,
    "charges": 2, "charged": 2, "investigation": 2, "probe": 2, "ban": 2,
    "bans": 2, "banned": 2, "delist": 3, "delists": 3, "delisting": 3,
    "outflow": 2, "outflows": 2, "liquidation": 2, "liquidations": 2,
    "warning": 1, "warns": 1, "risk": 1, "fear": 1, "fears": 1, "concern": 1,
    "concerns": 1, "reject": 2, "rejects": 2, "rejected": 2, "denied": 2,
    "halt": 2, "halts": 2, "outage": 2, "bankruptcy": 3, "insolvent": 3,
}

NEGATORS = {"not", "no", "never", "without", "fails", "fail", "failed", "denies"}

_WORD_RE = re.compile(r"[a-z0-9][a-z0-9\-']*")


def _tokens(text: str) -> list[str]:
    return _WORD_RE.findall(text.lower())


def score_text(text: str) -> float:
    """Return a sentiment score in [-1, 1]."""
    lowered = text.lower()
    toks = _tokens(lowered)
    pos = neg = 0.0
    # multi-word phrases first
    for phrase, w in list(POSITIVE.items()) + list(NEGATIVE.items()):
        if " " in phrase and phrase in lowered:
            if phrase in POSITIVE:
                pos += w
            else:
                neg += w
    for i, tok in enumerate(toks):
        weight_pos = POSITIVE.get(tok, 0)
        weight_neg = NEGATIVE.get(tok, 0)
        if not (weight_pos or weight_neg):
            continue
        negated = any(t in NEGATORS for t in toks[max(0, i - 3) : i])
        if negated:
            weight_pos, weight_neg = weight_neg, weight_pos
        pos += weight_pos
        neg += weight_neg
    if pos == neg == 0:
        return 0.0
    return (pos - neg) / (pos + neg + 1.0)


_RAW_TOKEN_RE = re.compile(r"[A-Za-z0-9]+")


def mentions(text: str, aliases: list[str]) -> bool:
    """Lowercase aliases match any case; ALL-CAPS aliases are tickers and must appear in capitals."""
    toks = set(_tokens(text))
    raw = None
    lowered = text.lower()
    for alias in aliases:
        if alias.isupper():
            raw = raw if raw is not None else set(_RAW_TOKEN_RE.findall(text))
            if alias in raw:
                return True
            continue
        alias = alias.lower()
        if (" " in alias and alias in lowered) or alias in toks:
            return True
    return False


@dataclass
class CoinSentiment:
    coin: str
    score: float  # recency-weighted mean, -1..1
    articles: int
    headlines: list[str] = field(default_factory=list)


def score_coins(
    articles: list[Article],
    coins: dict[str, list[str]],
    half_life_hours: float,
    now: datetime | None = None,
) -> dict[str, CoinSentiment]:
    now = now or datetime.now(timezone.utc)
    result: dict[str, CoinSentiment] = {}
    for coin, aliases in coins.items():
        total_w = total = 0.0
        matched: list[tuple[float, str]] = []
        for a in articles:
            # Title mentions count fully; body-only mentions count half.
            in_title = mentions(a.title, aliases)
            if not in_title and not mentions(a.summary, aliases):
                continue
            age_h = max(0.0, (now - a.published).total_seconds() / 3600)
            w = math.pow(0.5, age_h / half_life_hours) * (1.0 if in_title else 0.5)
            s = score_text(a.text)
            total += w * s
            total_w += w
            matched.append((s, a.title))
        score = total / total_w if total_w else 0.0
        matched.sort(key=lambda x: -x[0])
        result[coin] = CoinSentiment(
            coin=coin,
            score=score,
            articles=len(matched),
            headlines=[t for _, t in matched[:3]],
        )
    return result
