from tradebot.news import parse_feed

RSS = """<?xml version="1.0"?><rss><channel>
<item><title>Bitcoin &amp; ETH rally</title><description>&lt;p&gt;Big &lt;b&gt;gains&lt;/b&gt;&lt;/p&gt;</description>
<link>https://e.com/1</link><pubDate>Sun, 13 Dec 2026 18:00:00 +0000</pubDate></item>
<item><title>No date</title></item>
</channel></rss>"""

ATOM = """<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Solana upgrade</title>
<link href="https://e.com/2"/><updated>2026-12-13T10:00:00Z</updated><summary>ok</summary></entry></feed>"""


def test_parse_rss():
    arts = parse_feed(RSS, "s")
    assert len(arts) == 1
    assert arts[0].title == "Bitcoin & ETH rally" and arts[0].summary == "Big gains"


def test_parse_atom():
    arts = parse_feed(ATOM, "s")
    assert arts[0].title == "Solana upgrade" and arts[0].link == "https://e.com/2"
