"""News source adapters: RSS feeds, optional APIs, and web scraping.

The catalog is not proof of availability or permission. Persistent ingestion
requires an explicit current source policy before invoking these adapters.
RSS, bounded HTML retrieval and optional API adapters remain distinct paths;
no publisher license or right to full-text storage is inferred from access.
"""

from __future__ import annotations

import re
from typing import Any
import asyncio
from datetime import UTC, datetime

from bs4 import BeautifulSoup

from src.config import settings
from src.news.http import PublicFetchError, fetch_public
from src.news.policy import source_policy
from src.news.registry import RSS_FEEDS, sentiment, parse_feed
from src.agent.utils.logger import get_logger
from src.operations.workloads import WorkPool

source_work = WorkPool(2, "NEWS_FETCH")
rss_work = WorkPool(1, "RSS_READ", dedicated=True)


class ArticleBatch(list):
    """List-compatible article batch with explicit source failures."""

    def __init__(self, *args):
        super().__init__(*args)
        self.failures = []


logger = get_logger(__name__)

# Common financial ticker symbols used to auto-tag articles
_TICKER_RE = re.compile(r"\b([A-Z]{1,5})\b")
_KNOWN_TICKERS = {
    "AAPL",
    "MSFT",
    "GOOGL",
    "AMZN",
    "NVDA",
    "TSLA",
    "META",
    "BRK",
    "SPY",
    "QQQ",
    "VTI",
    "GLD",
    "BTC",
    "ETH",
    "SOL",
    "BNB",
    "EUR",
    "USD",
    "GBP",
    "JPY",
    "CHF",
    "CAD",
}


def _sentiment(text: str) -> tuple[str, float]:
    result = sentiment(text)
    return result["label"], result["score"]


def _extract_tags(text: str) -> list[str]:
    """Return known ticker symbols found in the text."""
    candidates = set(_TICKER_RE.findall(text))
    return sorted(candidates & _KNOWN_TICKERS)


def _parse_date(value: str) -> datetime | None:
    """Best-effort ISO-8601 / RFC-2822 date parse."""
    if not value:
        return None
    import email.utils

    try:
        ts = email.utils.parsedate_to_datetime(value)
        return ts.astimezone(UTC)
    except Exception:
        pass
    for fmt in ("%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(value[:25], fmt)
            return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
        except ValueError:
            pass
    return None


def _article(
    title: str,
    summary: str,
    source: str,
    url: str,
    published_raw: str = "",
    content: str | None = None,
    language: str | None = None,
) -> dict[str, Any]:
    full_text = f"{title} {summary} {content or ''}"
    label, score = _sentiment(full_text)
    return {
        "title": title[:500],
        "summary": summary[:2000],
        "content": content,
        "source": source,
        "url": url,
        "published_at": _parse_date(published_raw),
        "sentiment_label": label,
        "sentiment_score": score,
        "tags": _extract_tags(full_text),
        "language": language,
    }


# ---------------------------------------------------------------------------
# RSS adapter
# ---------------------------------------------------------------------------


def fetch_rss_source(source, url, *, max_per_feed=20, headers=None):
    """One bounded feed request; validators are supplied only by durable ingestion."""
    if settings.offline is True:
        raise PublicFetchError("OFFLINE")
    response = fetch_public(url, headers=headers, exact=True)
    if response.status == 304:
        return [], response
    feed = parse_feed(response.body)
    articles = ArticleBatch()
    articles.truncated = len(feed.entries) > max_per_feed
    for entry in feed.entries[:max_per_feed]:
        link = getattr(entry, "link", "") or ""
        if link:
            articles.append(
                _article(
                    getattr(entry, "title", "") or "",
                    getattr(entry, "summary", "") or "",
                    source,
                    link,
                    getattr(entry, "published", "") or getattr(entry, "updated", "") or "",
                    language=getattr(entry, "language", None) or getattr(getattr(feed, "feed", None), "language", None),
                )
            )
    return articles, response


def _require_public(identity):
    """Legacy standalone batches have no scheduler checking rights for them."""
    if settings.offline is True:
        raise PublicFetchError("OFFLINE")
    policy = source_policy(settings, identity).require_collection()
    if policy.transport != "public_https":
        raise PublicFetchError("SOURCE_POLICY_SCOPE_MISMATCH")


def fetch_rss(max_per_feed: int = 20) -> list[dict[str, Any]]:
    """Direct read adapter; scheduled ingestion uses per-source durable leases."""
    articles = ArticleBatch()
    for source, url in RSS_FEEDS.items():
        try:
            _require_public("rss:" + url)
            batch, _ = fetch_rss_source(source, url, max_per_feed=max_per_feed)
            articles.extend(batch)
        except Exception as exc:
            articles.failures.append(
                {
                    "source": source,
                    "code": str(exc) if isinstance(exc, PublicFetchError) else type(exc).__name__,
                    "retry_after": getattr(exc, "retry_after", None),
                }
            )
            logger.debug("RSS %s failed (%s)", source, type(exc).__name__)
    return articles


# ---------------------------------------------------------------------------
# The Guardian API adapter
# ---------------------------------------------------------------------------

_GUARDIAN_SECTIONS = [
    "business",
    "money",
    "technology",
    "world",
    "environment",
]


async def fetch_guardian(days_back: int = 1, *, sections=None, fixture_fetch=None) -> list[dict[str, Any]]:
    """Legacy parser for synthetic responses. Paid/uncertain API access is disabled."""
    if (
        settings.offline is True
        or not settings.guardian_api_key
        or not bool(getattr(settings, "news_api_adapters_enabled", False))
    ):
        return []

    articles = ArticleBatch()
    if fixture_fetch is None:
        articles.failures.append({"source": "The Guardian", "code": "NO_ZERO_COST_PRODUCTION_PLAN"})
        return articles
    for section in _GUARDIAN_SECTIONS if sections is None else sections:
        try:
            resp = await source_work.arun(fixture_fetch, section, days_back, timeout=25)
            for item in resp.json().get("response", {}).get("results", []):
                fields = item.get("fields", {})
                body = fields.get("bodyText", "")
                trail = fields.get("trailText", "")
                articles.append(
                    _article(
                        title=item.get("webTitle", ""),
                        summary=trail or body[:500],
                        source="The Guardian",
                        url=item.get("webUrl", ""),
                        published_raw=item.get("webPublicationDate", ""),
                        content=body[:5000] if body else None,
                    )
                )
        except Exception as exc:
            articles.failures.append(
                {
                    "source": "The Guardian:" + section,
                    "code": str(exc) if isinstance(exc, PublicFetchError) else type(exc).__name__,
                    "retry_after": getattr(exc, "retry_after", None),
                }
            )
            logger.warning("Guardian API section=%s failed (%s)", section, type(exc).__name__)
    return articles


# ---------------------------------------------------------------------------
# Web scraper (open-access sites only)
# ---------------------------------------------------------------------------

# Each entry: (source_name, url, article_selector, title_selector, summary_selector)
_SCRAPE_TARGETS: list[tuple[str, str, str, str, str]] = [
    (
        "ECB Speeches",
        "https://www.ecb.europa.eu/press/key/html/index.en.html",
        "div.title",
        "a",
        "div.subtitle",
    ),
    (
        "Banco de Portugal",
        "https://www.bportugal.pt/en/publications/banco-de-portugal/all",
        "li.views-row",
        "h3 a",
        "div.field-body",
    ),
]


async def fetch_scraped(max_per_site: int = 10, *, targets=None) -> list[dict[str, Any]]:
    """Scrape open-access financial sites that have no suitable RSS/API."""
    articles = ArticleBatch()
    if settings.offline is True:
        return articles
    headers = {"User-Agent": "InvestmentAssistantBot/1.0 (research; non-commercial)"}

    for source, url, item_sel, title_sel, summary_sel in _SCRAPE_TARGETS if targets is None else targets:
        try:
            _require_public("scrape:" + url)
            resp = await source_work.arun(fetch_public, url, headers=headers, exact=True, timeout=25)
            soup = BeautifulSoup(resp.text, "lxml")
            for i, item in enumerate(soup.select(item_sel)):
                if i >= max_per_site:
                    break
                title_el = item.select_one(title_sel)
                summary_el = item.select_one(summary_sel)
                if not title_el:
                    continue
                title = title_el.get_text(strip=True)
                link_el = title_el if title_el.name == "a" else title_el.find("a")
                href = link_el["href"] if link_el and link_el.get("href") else url
                if href.startswith("/"):
                    from urllib.parse import urlparse

                    base = urlparse(url)
                    href = f"{base.scheme}://{base.netloc}{href}"
                summary = summary_el.get_text(strip=True)[:500] if summary_el else ""
                articles.append(_article(title, summary, source, href))
        except Exception as exc:
            articles.failures.append(
                {
                    "source": source,
                    "code": str(exc) if isinstance(exc, PublicFetchError) else type(exc).__name__,
                    "retry_after": getattr(exc, "retry_after", None),
                }
            )
            logger.debug("Scrape %s failed (%s)", source, type(exc).__name__)
    return articles


# ---------------------------------------------------------------------------
# Unified entry point
# ---------------------------------------------------------------------------


async def fetch_all(days_back: int = 1) -> list[dict[str, Any]]:
    """Legacy batch helper. The scheduler uses durable run_sources instead."""
    rss, guardian, scraped = await asyncio.gather(
        rss_work.arun(fetch_rss, timeout=30),
        fetch_guardian(days_back=days_back),
        fetch_scraped(),
    )
    results: list[dict[str, Any]] = [*rss, *guardian, *scraped]
    # Drop articles with no URL (unfilterable duplicates)
    seen: set[str] = set()
    deduped: list[dict[str, Any]] = []
    for a in results:
        u = a.get("url", "").strip()
        if u and u not in seen:
            seen.add(u)
            deduped.append(a)
    batch = ArticleBatch(deduped)
    batch.failures = [
        failure for source_batch in (rss, guardian, scraped) for failure in getattr(source_batch, "failures", [])
    ]
    return batch
