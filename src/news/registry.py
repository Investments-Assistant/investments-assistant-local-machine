"""Shared RSS candidates and parsing. Neither source availability nor rights follow from inclusion."""

from io import BytesIO
import re

import feedparser

RSS_FEEDS: dict[str, str] = {
    # ── Global financial & economic ──────────────────────────────────────────
    "Reuters Business": "https://feeds.reuters.com/reuters/businessNews",
    "Reuters Markets": "https://feeds.reuters.com/reuters/financialsNews",
    "CNBC": "https://www.cnbc.com/id/100003114/device/rss/rss.html",
    "MarketWatch": "https://feeds.marketwatch.com/marketwatch/topstories/",
    "Seeking Alpha": "https://seekingalpha.com/market_currents.xml",
    "Yahoo Finance": "https://finance.yahoo.com/rss/topstories",
    "Bloomberg Markets": "https://feeds.bloomberg.com/markets/news.rss",
    "Financial Times": "https://www.ft.com/world?format=rss",
    "The Economist – Finance": "https://www.economist.com/finance-and-economics/rss.xml",
    "WSJ Markets": "https://feeds.a.dj.com/rss/RSSMarketsMain.xml",
    "AP Business": "https://feeds.apnews.com/apf-business",
    "Investopedia": "https://www.investopedia.com/feedbuilder/feed/getfeed/?feedType=rss",
    # ── Crypto ───────────────────────────────────────────────────────────────
    "Coindesk": "https://www.coindesk.com/arc/outboundfeeds/rss/",
    "CryptoNews": "https://cryptonews.com/news/feed/",
    "The Block": "https://www.theblock.co/rss.xml",
    "Decrypt": "https://decrypt.co/feed",
    # ── European & Portuguese ────────────────────────────────────────────────
    "ECB Press": "https://www.ecb.europa.eu/rss/press.html",
    "Jornal de Negócios": "https://www.jornaldenegocios.pt/rss/",
    "Dinheiro Vivo": "https://www.dinheirovivo.pt/feed/",
    "ECO Portugal": "https://eco.pt/feed/",
    "Público Economia": "https://www.publico.pt/economia/rss",
}

# ---------------------------------------------------------------------------
# Sentiment lexicon (shared with live news tool)
# ---------------------------------------------------------------------------

_POSITIVE = {
    "surge",
    "rally",
    "gain",
    "rise",
    "soar",
    "boom",
    "bull",
    "strong",
    "beat",
    "record",
    "high",
    "growth",
    "profit",
    "upbeat",
    "upgrade",
    "buy",
    "outperform",
    "positive",
    "optimism",
    "recovery",
    "expansion",
}
_NEGATIVE = {
    "fall",
    "drop",
    "crash",
    "plunge",
    "decline",
    "loss",
    "bear",
    "weak",
    "miss",
    "low",
    "recession",
    "downgrade",
    "sell",
    "underperform",
    "negative",
    "concern",
    "risk",
    "fear",
    "inflation",
    "default",
    "bankruptcy",
    "layoff",
    "cut",
    "shrink",
}

QUERY_FEEDS = {
    key: RSS_FEEDS[key]
    for key in ("Reuters Business", "CNBC", "MarketWatch", "Seeking Alpha", "Yahoo Finance", "Coindesk", "CryptoNews")
}


def parse_feed(body: bytes):
    # A string can cause feedparser to open an unreviewed URL or local file.
    if not isinstance(body, bytes):
        raise ValueError("RSS_BYTES_REQUIRED")
    # Raw bytes can still be interpreted as a filesystem path by feedparser.
    feed = feedparser.parse(BytesIO(body))
    if getattr(feed, "bozo", False) and not feed.entries:
        raise ValueError("INVALID_RSS_DOCUMENT")
    return feed


def sentiment(text: str) -> dict:
    """Score sentiment based on keyword presence. Returns score -1..+1."""
    words = set(re.findall(r"\b\w+\b", text.lower()))
    pos = len(words & _POSITIVE)
    neg = len(words & _NEGATIVE)
    total = pos + neg
    if total == 0:
        return {"label": "neutral", "score": 0.0, "positive": 0, "negative": 0}
    score = (pos - neg) / total
    if score > 0.15:
        label = "bullish"
    elif score < -0.15:
        label = "bearish"
    else:
        label = "neutral"
    return {"label": label, "score": round(score, 3), "positive": pos, "negative": neg}
