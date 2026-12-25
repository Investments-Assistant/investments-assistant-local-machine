"""News aggregation and sentiment analysis tool."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
import threading

from src.config import settings
from src.news.http import PublicFetchError
from src.news.policy import source_policy, permitted_articles
from src.news.sources import ArticleBatch
from src.news.registry import (
    QUERY_FEEDS as RSS_FEEDS,
    sentiment as _simple_sentiment,
    parse_feed,
)
from src.execution.policy import PolicyDenied
from src.news.syndication import group_evidence
from src.agent.utils.logger import get_logger

logger = get_logger(__name__)


def _public_policy(identity):
    if settings.offline is True:
        raise PolicyDenied("OFFLINE")
    policy = source_policy(settings, identity)
    policy.require_collection()
    if policy.transport != "public_https":
        raise PolicyDenied("SOURCE_POLICY_SCOPE_MISMATCH")
    return policy


def _project(articles, identity, policy):
    if _public_policy(identity).fingerprint != policy.fingerprint:
        raise PolicyDenied("SOURCE_POLICY_CHANGED")
    projected = permitted_articles(articles, policy, identity=identity)
    for row in projected:
        row["sentiment"] = _simple_sentiment(f"{row['title']} {row.get('summary') or ''} {row.get('content') or ''}")
    return projected


def _failure(batch, source, exc):
    # Never expose provider response bodies, API keys or exception messages.
    code = exc.code if isinstance(exc, PolicyDenied) else "SOURCE_FETCH_FAILED"
    if isinstance(exc, ValueError) and not isinstance(exc, PolicyDenied):
        code = "SOURCE_POLICY_OR_RESPONSE_INVALID"
    batch.failures.append({"source": source, "code": code})


# Shared by concurrent synchronous chat and market-refresh workers. This extra
# cap is only for the fixed, keyless RSS subset. Metered providers are excluded.
_read_lock = threading.Lock()
_reads = {}


def _rss_entries(source: str, url: str):
    from src.news.http import fetch_public

    policy = _public_policy("rss:" + url)
    with _read_lock:
        now = datetime.now(UTC)
        due, used, day = _reads.get(url, (now, 0, now.date()))
        if now < due:
            raise PolicyDenied("RSS_COOLDOWN")
        if day < now.date():
            used = 0
        if used >= policy.daily_budget:
            raise PolicyDenied("RSS_DAILY_LIMIT")
        _reads[url] = now + timedelta(seconds=policy.minimum_interval_seconds), used + 1, now.date()
    try:
        feed = parse_feed(fetch_public(url, exact=True).body)
    except PublicFetchError as exc:
        if exc.retry_after:
            with _read_lock:
                due, used, day = _reads[url]
                _reads[url] = max(due, datetime.now(UTC) + timedelta(seconds=exc.retry_after)), used, day
        raise
    for entry in feed.entries[:200]:
        yield source, entry


def _entry_to_article(entry, source: str, query_words: set[str]) -> dict | None:
    """Return an article dict if the entry matches the query, else None."""
    title = entry.get("title", "")
    summary = entry.get("summary", "")
    text = f"{title} {summary}".lower()
    if query_words and not any(w in text for w in query_words):
        return None
    summary_text = summary[:400] if summary else ""
    return {
        "title": title,
        "summary": summary_text,
        "source": source,
        "url": entry.get("link", ""),
        "published_at": entry.get("published", ""),
        "sentiment": _simple_sentiment(f"{title} {summary}"),
    }


def _fetch_rss(query: str, max_articles: int) -> list[dict]:
    """Fetch only reviewed sources; retain typed failure instead of empty success."""
    query_words = set(re.findall(r"\b\w+\b", query.lower()))
    articles = ArticleBatch()
    for source, url in RSS_FEEDS.items():
        identity = "rss:" + url
        try:
            policy = _public_policy(identity)
            raw = [_entry_to_article(entry, src, set()) for src, entry in _rss_entries(source, url)]
            rows = _project(raw, identity, policy)
            articles.extend(
                row
                for row in rows
                if not query_words
                or any(word in f"{row['title']} {row.get('summary') or ''}".lower() for word in query_words)
            )
        except Exception as exc:
            _failure(articles, source, exc)
        if len(articles) >= max_articles:
            break
    del articles[max_articles:]
    return articles


def _fetch_newsapi(query: str, max_articles: int, *, fixture_client=None) -> list[dict]:
    """Keep the legacy projection testable without a production provider or billing fallback."""
    if not settings.newsapi_key or not bool(getattr(settings, "news_api_adapters_enabled", False)):
        return []
    articles = ArticleBatch()
    identity = "newsapi:everything"
    try:
        policy = _public_policy(identity)
        if fixture_client is None:
            raise PolicyDenied("NO_ZERO_COST_PRODUCTION_PLAN")
        client = fixture_client()
        from_date = (datetime.now(UTC) - timedelta(days=7)).strftime("%Y-%m-%d")
        resp = client.get_everything(
            q=query,
            language="en",
            sort_by="publishedAt",
            page_size=min(max_articles, 20),
            from_param=from_date,
        )
        for art in resp.get("articles", [])[:200]:
            title = art.get("title", "")
            description = art.get("description", "")
            content = art.get("content", "")
            full_text = f"{title} {description} {content}"
            articles.append(
                {
                    "title": title,
                    "summary": description or (content[:400] if content else ""),
                    "source": art.get("source", {}).get("name", ""),
                    "url": art.get("url", ""),
                    "published_at": art.get("publishedAt", ""),
                    "sentiment": _simple_sentiment(full_text),
                }
            )
        return ArticleBatch(_project(articles, identity, policy))
    except Exception as exc:
        articles.clear()
        _failure(articles, "NewsAPI", exc)
        return articles


def search_market_news(
    query: str,
    max_articles: int = 10,
    sources: list[str] | None = None,
) -> dict:
    """Search financial news and return articles with sentiment."""
    max_articles = min(max(1, max_articles), 20)

    # Preserve a specific denial if a legacy API key is still configured.
    articles = _fetch_newsapi(query, max_articles)
    failures = list(getattr(articles, "failures", []))
    if not articles:
        articles = _fetch_rss(query, max_articles)
        failures.extend(getattr(articles, "failures", []))

    # Filter by source if requested
    if sources:
        src_lower = {s.lower() for s in sources}
        articles = [a for a in articles if any(s in a["source"].lower() for s in src_lower)]

    # Repeated syndicated text is one observation, not additional votes.
    articles = group_evidence(articles)

    # Aggregate sentiment
    sentiments = [a["sentiment"]["label"] for a in articles]
    overall = max(set(sentiments), key=sentiments.count) if sentiments else "neutral"
    avg_score = round(sum(a["sentiment"]["score"] for a in articles) / len(articles), 3) if articles else 0.0

    return {
        "status": "partial_failure" if failures and articles else "unavailable" if failures else "complete",
        "source_failures": failures,
        "query": query,
        "articles_found": len(articles),
        "overall_sentiment": "unavailable" if failures and not articles else overall,
        "avg_sentiment_score": None if failures and not articles else avg_score,
        "evidence_note": "Exact retrieved-text copies grouped; independent corroboration is unverified. "
        "Lexical sentiment is not a trading signal.",
        "articles": articles,
    }


async def cached_market_news(query: str, max_articles: int = 10, sources: list[str] | None = None) -> dict:
    """All household consumers use the same permission-filtered public snapshot."""
    from src.news.search import search_news

    articles = await search_news(query, sources=sources, limit=max(1, min(20, max_articles)), user_id=None)
    for row in articles:
        row["sentiment"] = {"label": row.get("sentiment") or "unavailable", "score": row.pop("sentiment_score", None)}
    scores = [item["sentiment"]["score"] for item in articles if item["sentiment"]["score"] is not None]
    labels = [item["sentiment"]["label"] for item in articles]
    return {
        "query": query,
        "articles": articles,
        "articles_found": len(articles),
        "status": "complete" if articles else "unavailable",
        "source_failures": [] if articles else [{"code": "NO_ELIGIBLE_CACHED_MATCH"}],
        "overall_sentiment": max(labels, key=labels.count) if labels else "unavailable",
        "avg_sentiment_score": round(sum(scores) / len(scores), 3) if scores else None,
        "evidence_note": "Cached public observations only. Check publication and receipt dates. Copies are grouped.",
    }
