"""Fetch crypto news headlines from public RSS/Atom feeds."""

from __future__ import annotations

import html
import logging
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

import requests

log = logging.getLogger(__name__)

_TAG_RE = re.compile(r"<[^>]+>")
_ATOM = "{http://www.w3.org/2005/Atom}"


@dataclass(frozen=True)
class Article:
    title: str
    summary: str
    link: str
    published: datetime
    source: str

    @property
    def text(self) -> str:
        return f"{self.title}. {self.summary}"


def _clean(text: str | None) -> str:
    if not text:
        return ""
    return " ".join(html.unescape(_TAG_RE.sub(" ", text)).split())


def _parse_date(value: str | None) -> datetime | None:
    if not value:
        return None
    value = value.strip()
    try:
        dt = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def parse_feed(xml_text: str, source: str) -> list[Article]:
    root = ET.fromstring(xml_text)
    articles: list[Article] = []
    # RSS 2.0
    for item in root.iter("item"):
        published = _parse_date(item.findtext("pubDate")) or _parse_date(
            item.findtext("{http://purl.org/dc/elements/1.1/}date")
        )
        if published is None:
            continue
        articles.append(
            Article(
                title=_clean(item.findtext("title")),
                summary=_clean(item.findtext("description"))[:600],
                link=(item.findtext("link") or "").strip(),
                published=published,
                source=source,
            )
        )
    # Atom
    for entry in root.iter(f"{_ATOM}entry"):
        published = _parse_date(entry.findtext(f"{_ATOM}published")) or _parse_date(
            entry.findtext(f"{_ATOM}updated")
        )
        if published is None:
            continue
        link_el = entry.find(f"{_ATOM}link")
        articles.append(
            Article(
                title=_clean(entry.findtext(f"{_ATOM}title")),
                summary=_clean(entry.findtext(f"{_ATOM}summary"))[:600],
                link=link_el.get("href", "") if link_el is not None else "",
                published=published,
                source=source,
            )
        )
    return articles


def fetch_news(feeds: list[str], lookback_hours: float, now: datetime | None = None) -> list[Article]:
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=lookback_hours)
    seen: set[str] = set()
    out: list[Article] = []
    for url in feeds:
        try:
            resp = requests.get(url, timeout=15, headers={"User-Agent": "Mozilla/5.0 (compatible; tradebot/0.1; RSS reader)"})
            resp.raise_for_status()
            articles = parse_feed(resp.text, source=url)
        except Exception as exc:  # one bad feed should not stop the bot
            log.warning("News feed failed %s: %s", url, exc)
            continue
        for a in articles:
            key = a.title.lower()
            if a.published >= cutoff and key not in seen:
                seen.add(key)
                out.append(a)
    log.info("Fetched %d recent articles from %d feeds", len(out), len(feeds))
    return out
