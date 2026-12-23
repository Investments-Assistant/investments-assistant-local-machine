"""Contracts common to both readers and deliberate differences in presentation."""

from types import SimpleNamespace
from datetime import UTC, datetime

import pytest

from src.news import sources
from src.tools import news

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "text,expected",
    [
        ("upbeat UPBEAT cut sell", ("bearish", -0.333, 1, 2)),
        ("Profit; expansion. Low", ("bullish", 0.333, 2, 1)),
        ("positive negative", ("neutral", 0.0, 1, 1)),
        ("", ("neutral", 0.0, 0, 0)),
    ],
)
def test_both_sentiments_count_distinct_words(text, expected):
    assert sources._sentiment(text) == expected[:2]
    assert news._simple_sentiment(text) == dict(zip(("label", "score", "positive", "negative"), expected, strict=True))


def test_ephemeral_subset_and_distinct_read_limits(monkeypatch):
    assert set(news.RSS_FEEDS.items()) < set(sources.RSS_FEEDS.items())
    assert len(news.RSS_FEEDS) == 7
    entry = {
        "title": "NVDA gains",
        "summary": "x" * 2500,
        "link": "https://fixture.invalid/release",
        "published": "2026-03-04T10:00:00Z",
    }
    feed = SimpleNamespace(entries=[SimpleNamespace(**entry)] * 30)
    monkeypatch.setattr(sources, "fetch_public", lambda url: SimpleNamespace(body=b"fixture", status=200))
    monkeypatch.setattr(sources.feedparser, "parse", lambda payload: feed)
    stored, _ = sources.fetch_rss_source("Fixture", "https://fixture.invalid/feed")
    assert len(stored) == 20
    assert len(stored[0]["summary"]) == 2000 and stored[0]["tags"] == ["NVDA"]
    assert stored[0]["published_at"] == datetime(2026, 3, 4, 10, tzinfo=UTC)
    read = news._entry_to_article(entry, "Fixture", {"nvda"})
    assert len(read["summary"]) == 400 and read["published_at"] == entry["published"]
    assert news._entry_to_article(entry, "Fixture", {"unrelated"}) is None
