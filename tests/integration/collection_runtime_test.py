"""Marked PostgreSQL only. Every response is synthetic, including the SEC contact and URL examples."""

import uuid
import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock, AsyncMock

import pytest
from sqlalchemy import func, delete, select, update
import pytest_asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker

from src import config
from src.news import sec, quotes, runtime, sources, collection
from src.config import Settings
from src.db.models import User, NewsArticle, NewsRevision
from src.news.http import PublicResponse, PublicFetchError
from src.news.budgets import reserve, cooldown
from src.news.catalog import FED, INTEL, NVIDIA, TECHDIRT, catalog
from src.events.models import EventWork
from src.news.ingestion import ingest_articles
from src.news.collection import SERVICE, poll_due, setup_sources, source_status
from src.operations.models import JobLease, OperationalAlert
from src.news.source_models import MarketQuote, SourceBudget
from tests.news_policy_fixture import news_policy_fixture
from tests.unit.source_collection_test import CIK, IEX, filings

pytestmark = pytest.mark.integration
QUOTE = dict(symbol="NVDA", bid="10", ask="10.02", reference="10", bid_size=70, ask_size=10)


async def user(session):
    item = User(username=str(uuid.uuid4()), password_hash="disabled")
    session.add(item)
    await session.flush()
    return item.id


@pytest_asyncio.fixture
async def pool(integration_engine, monkeypatch):
    cfg = Settings(
        _env_file=None,
        offline=False,
        sec_issuers={CIK: "NVIDIA"},
        sec_user_agent="Test fixture@example.invalid",
        iex_owner_user_id="",
        issuer_feeds={},
        news_source_policies={
            "rss:" + url: news_policy_fixture(
                content_scope="headline",
                minimum_interval_seconds=60,
                daily_budget=1440,
                allow_notification=url == INTEL,
            )
            for url in (NVIDIA, INTEL)
        },
    )
    factory = async_sessionmaker(integration_engine, expire_on_commit=False)
    monkeypatch.setattr(config, "settings", cfg)
    monkeypatch.setattr(runtime, "async_session", factory)
    monkeypatch.setattr(collection, "async_session", factory)
    monkeypatch.setattr(sources, "fetch_public", Mock(side_effect=AssertionError("external read blocked")))
    monkeypatch.setattr(sec, "fetch_public", Mock(side_effect=AssertionError("external read blocked")))
    tag = uuid.uuid4().hex
    async with factory.begin() as session:
        owner = await user(session)
        second = await user(session)
        assert not await session.get(User, SERVICE)
    try:
        yield factory, owner, second, cfg, tag
    finally:
        async with factory.begin() as session:
            urls = select(NewsArticle.id).where(
                NewsArticle.url.contains(tag)
                | NewsArticle.url.like("https://www.sec.gov/Archives/edgar/data/1045810/00010458102600009%")
            )
            await session.execute(delete(EventWork).where(EventWork.article_id.in_(urls)))
            await session.execute(delete(NewsRevision).where(NewsRevision.article_id.in_(urls)))
            await session.execute(delete(NewsArticle).where(NewsArticle.id.in_(urls)))
            for model in (JobLease, OperationalAlert):
                await session.execute(delete(model).where(model.user_id.in_([owner, second, SERVICE])))
            await session.execute(delete(User).where(User.id.in_([owner, second, SERVICE])))
            hosts = [f.host for f in catalog()] + [collection.IEX_HOST]
            await session.execute(delete(SourceBudget).where(SourceBudget.host.in_(hosts)))


def rss(url, title, link):
    return PublicResponse(
        200,
        f"""<rss version="2.0"><channel>
    <item><title>{title}</title><link>{link}</link><pubDate>Wed, 18 Mar 2026 10:00:00 GMT</pubDate>
    <description>Outside scope</description></item></channel></rss>""".encode(),
        {"etag": "v1"},
        url,
    )


async def due(factory, key):
    async with factory.begin() as session:
        await session.execute(
            update(JobLease).where(JobLease.name == key).values(next_due=func.now() - timedelta(days=1))
        )


async def test_single_subscription_multiple_users_issuer_sec_broader_and_restart(pool, monkeypatch):
    factory, owner, other, cfg, tag = pool
    responses = {
        NVIDIA: rss(NVIDIA, "NVIDIA raises guidance", f"https://fixture.invalid/{tag}/nvda"),
        INTEL: rss(INTEL, "Intel announces financial results", f"https://fixture.invalid/{tag}/intel"),
        FED: rss(FED, "Rate decision", f"https://www.federalreserve.gov/{tag}"),
        TECHDIRT: rss(TECHDIRT, "NVIDIA raises guidance", f"https://www.techdirt.com/{tag}"),
    }
    get = Mock(side_effect=lambda url, **_: responses[url])
    monkeypatch.setattr(sources, "fetch_public", get)
    filing = Mock(status=200, headers={})
    filing.json.return_value = filings()
    monkeypatch.setattr(sec, "fetch_public", Mock(return_value=filing))
    await poll_due()
    get.assert_not_called()
    async with factory.begin() as session:
        await setup_sources(session, owner, True)
        await setup_sources(session, other, True)
        assert (await session.get(User, SERVICE)).password_hash.startswith("!")
    await asyncio.gather(poll_due(), poll_due())
    for _ in range(3):
        await poll_due()
    assert get.call_count == 4 and sec.fetch_public.call_count == 1
    async with factory() as session:
        state = await source_status(session, other)
        assert state["enabled"] and "fixture@example.invalid" not in str(state)
        assert sum(row["status"] == "working" for row in state["sources"]) == 5
        assert all(row["requests_today"] == 1 for row in state["sources"][:5])
        articles = (await session.scalars(select(NewsArticle).where(NewsArticle.url.contains(tag)))).all()
        assert len(articles) == 4 and all(not row.summary for row in articles)
        assert all(row.published_at.isoformat() == "2026-03-18T10:00:00+00:00" for row in articles)
        row = next(row for row in articles if row.source == "NVIDIA")
        original_id, first_seen = row.id, row.fetched_at
        work = await session.scalar(select(EventWork).where(EventWork.article_id == original_id))
        assert work.issuer == "NVIDIA" and work.official and not work.notify
        assert not (
            await session.scalar(
                select(EventWork).where(EventWork.article_id == next(r.id for r in articles if r.source == "Techdirt"))
            )
        ).official
        assert (
            await session.scalar(
                select(func.count())
                .select_from(EventWork)
                .join(NewsArticle, NewsArticle.id == EventWork.article_id)
                .where(NewsArticle.source == "SEC EDGAR")
            )
            == 2
        )
        lease = await session.scalar(select(JobLease).where(JobLease.name == runtime.source_key("rss:" + NVIDIA)))
        assert 60 <= (lease.next_due - lease.last_success).total_seconds() <= 64
    key = runtime.source_key("rss:" + NVIDIA)
    await due(factory, key)
    await poll_due()
    assert get.call_args.kwargs["headers"] == {"If-None-Match": "v1"}
    responses[NVIDIA] = rss(NVIDIA, "Correction: NVIDIA cuts guidance", f"https://fixture.invalid/{tag}/nvda")
    await due(factory, key)
    await poll_due()
    async with factory.begin() as session:
        assert (await session.get(NewsArticle, original_id)).fetched_at == first_seen
        work = await session.scalars(select(EventWork).where(EventWork.article_id == original_id))
        assert len(work.all()) == 2
        await setup_sources(session, owner, False)
        assert not (await source_status(session, owner))["enabled"]
        await setup_sources(session, other, False)
    await due(factory, key)
    await poll_due()
    assert get.call_count == 6


async def test_authority_fenced_mid_fetch_quota_rollback_and_unavailable(pool, monkeypatch):
    factory, owner, other, cfg, tag = pool
    feed = next(f for f in catalog() if f.url == NVIDIA)
    url = f"https://fixture.invalid/{tag}"
    async with factory.begin() as session:
        await setup_sources(session, owner, True)

    async def disable(headers):
        async with factory.begin() as session:
            await setup_sources(session, owner, False)
        return [{"title": "late", "source": "Fixture", "url": url}], None

    result = await runtime.run_source(SERVICE, feed.identity, disable, feed=feed)
    assert result["error_code"] == "COLLECTION_DISABLED"
    key = runtime.source_key(feed.identity)
    async with factory.begin() as session:
        assert (await session.get(SourceBudget, feed.host)).used == 1
        assert not await session.scalar(select(NewsArticle.id).where(NewsArticle.url == url))
        await setup_sources(session, other, True)
    await due(factory, key)
    fail = AsyncMock(side_effect=PublicFetchError("PUBLIC_HTTP_429", retry_after=720))
    assert (await runtime.run_source(SERVICE, feed.identity, fail, feed=feed))["error_code"] == "PUBLIC_HTTP_429"
    async with factory.begin() as session:
        assert (await session.get(SourceBudget, feed.host)).next_request > datetime.now(UTC) + timedelta(minutes=10)
        state = await source_status(session, other)
        assert "PUBLIC_HTTP_429" in str(state)
        cfg.offline = True
        assert "offline" in str(await source_status(session, other))
    await poll_due()
    fail.assert_awaited_once()


async def test_private_revisions_and_work_commit_together(db_session):
    owner = await user(db_session)
    rows = [dict(title="NVDA", source="Newsletter", url="newsletter://" + "a" * 64)]
    assert await ingest_articles(rows, owner_user_id=owner, db_session=db_session) == 1
    work = await db_session.scalar(select(EventWork).where(EventWork.owner == owner))
    assert not work.notify and not work.official
    assert (await db_session.get(NewsRevision, work.revision_id)).article_id == work.article_id
    assert await ingest_articles(rows, owner_user_id=owner, db_session=db_session) == 0


async def test_host_rate_limits_shared_cooldown_and_day_rollover(db_session):
    host = "sec.gov"
    with pytest.raises(PublicFetchError, match="FREE_LIMIT_UNKNOWN"):
        await reserve(db_session, host, 0)
    await reserve(db_session, host, 1)
    with pytest.raises(PublicFetchError, match="HOST_COOLDOWN"):
        await reserve(db_session, host, 1)
    row = await db_session.get(SourceBudget, host)
    row.next_request = datetime.now(UTC) - timedelta(days=1)
    with pytest.raises(PublicFetchError, match="DAILY_BUDGET_EXHAUSTED"):
        await reserve(db_session, host, 1)
    row.day -= timedelta(days=1)
    await reserve(db_session, host, 1)
    assert row.used == 1
    await cooldown(db_session, host, 900)
    assert row.next_request > datetime.now(UTC) + timedelta(minutes=14)


async def test_manual_quotes_private_offline_bounded_and_untrusted(db_session, monkeypatch):
    owner, other = await user(db_session), await user(db_session)
    monkeypatch.setattr(config.settings, "offline", True)
    now = datetime.now(UTC)
    for invalid in [
        {"received_at": now},
        {"manual": False},
        {"fee": "NaN"},
        {"reference": None},
        {"bid": 11},
        {"observed_at": now + timedelta(days=1)},
        {"bid_size": False},
        {"entitled": True},
    ]:
        with pytest.raises(ValueError):
            await quotes.import_quote(db_session, owner, QUOTE | invalid)
    delayed = await quotes.import_quote(db_session, owner, QUOTE | dict(delay_seconds=900, fee=None))
    assert delayed["manual"] and not delayed["entitled"] and delayed["fee"] is None
    assert await quotes.latest_quote(db_session, other, "NVDA") is None
    assert await quotes.latest_quote(db_session, owner, "NVDA") == delayed
    await db_session.execute(
        update(MarketQuote).where(MarketQuote.user_id == owner).values(received_at=func.now() - timedelta(days=31))
    )
    await quotes.prune_quotes(db_session)
    assert await quotes.latest_quote(db_session, owner, "NVDA") is None


async def test_iex_separate_grant_incomplete_and_owner_scoped(pool, monkeypatch):
    factory, owner, other, cfg, _ = pool
    cfg.iex_zero_cost_entitled = True
    monkeypatch.setattr(quotes, "_market_session", lambda _: "regular")
    cfg.iex_owner_user_id = owner
    cfg.iex_symbols = ["NVDA"]
    cfg.alpaca_api_key = cfg.alpaca_secret_key = "fake-test"
    async with factory.begin() as session:
        await setup_sources(session, other, True)
    fetch = AsyncMock(return_value=quotes.parse_iex(IEX, ["NVDA"]))
    monkeypatch.setattr(quotes, "fetch_iex", fetch)
    await collection._poll_quotes(owner)
    fetch.assert_not_awaited()
    async with factory.begin() as session:
        await setup_sources(session, owner, True)
    monkeypatch.setattr(quotes, "_market_session", lambda _: "closed")
    await collection._poll_quotes(owner)
    fetch.assert_not_awaited()
    async with factory() as session:
        assert await session.get(SourceBudget, collection.IEX_HOST) is None
    monkeypatch.setattr(quotes, "_market_session", lambda _: "regular")
    await asyncio.gather(collection._poll_quotes(owner), collection._poll_quotes(owner))
    fetch.assert_awaited_once()
    async with factory() as session:
        result = await quotes.latest_quote(session, owner, "NVDA")
        assert result["entitled"] and result["venue"] == "IEX" and result["fee"] is None
        assert result["size_unit"] == "round_lots" and result["halted"] is None
        assert await quotes.latest_quote(session, other, "NVDA") is None
    fetch.side_effect = PublicFetchError("IEX_HTTP_429", retry_after=600)
    await due(factory, collection.IEX_NAME)
    await collection._poll_quotes(owner)
    async with factory() as session:
        assert "IEX_HTTP_429" in str(await source_status(session, owner))


async def test_public_service_identity_and_explicit_choice_are_mandatory(pool):
    factory, owner, other, _, _ = pool
    async with factory.begin() as session:
        with pytest.raises(collection.PolicyDenied, match="NEWS_SERVICE_CONFLICT"):
            session.add(User(id=SERVICE, username=uuid.uuid4().hex, password_hash="preexisting"))
            await session.flush()
            await setup_sources(session, owner, True)
        for principal, enabled in ((other, "true"), (SERVICE, True)):
            with pytest.raises(ValueError, match="Explicit source choice"):
                await setup_sources(session, principal, enabled)
        assert not await collection._subscriber(session)
    await poll_due()


async def test_due_tick_checks_entitlement_consent_and_payment_challenge(pool, monkeypatch):
    factory, owner, other, cfg, _ = pool
    monkeypatch.setattr(quotes, "_market_session", lambda _: "regular")
    cfg.iex_owner_user_id = owner
    cfg.iex_symbols = ["NVDA"]
    cfg.iex_zero_cost_entitled = False
    cfg.alpaca_api_key = cfg.alpaca_secret_key = "synthetic"
    cfg.news_source_policies = {}
    monkeypatch.setattr(collection, "catalog", lambda: [f for f in catalog() if f.url == NVIDIA])

    async def disable(_owner):
        async with factory.begin() as session:
            await setup_sources(session, owner, False)
        return quotes.parse_iex(IEX, ["NVDA"])

    fetch = AsyncMock(side_effect=disable)
    monkeypatch.setattr(quotes, "fetch_iex", fetch)
    async with factory.begin() as session:
        for subscriber in (owner, other):
            await setup_sources(session, subscriber, True)
    await poll_due()
    fetch.assert_not_awaited()
    cfg.iex_zero_cost_entitled = True
    await poll_due()
    fetch.assert_awaited_once_with(owner)
    async with factory.begin() as session:
        assert not await quotes.latest_quote(session, owner, "NVDA")
        await setup_sources(session, owner, True)
        assert "IEX_CONSENT_CHANGED" in str(await source_status(session, owner))
        budget = await session.get(SourceBudget, collection.IEX_HOST)
        budget.used = collection.IEX_BUDGET
        budget.next_request = datetime.now(UTC)
        job = await session.scalar(select(JobLease).where(JobLease.name == collection.IEX_NAME))
        job.failure_code = None
        await session.flush()
        assert "budget exhausted" in str(await source_status(session, owner))
    await due(factory, collection.IEX_NAME)
    await poll_due()
    fetch.assert_awaited_once()
    async with factory.begin() as session:
        (await session.get(SourceBudget, collection.IEX_HOST)).day -= timedelta(days=1)
    fetch.side_effect = PublicFetchError("IEX_HTTP_402")
    await poll_due()
    await due(factory, collection.IEX_NAME)
    await poll_due()
    assert fetch.await_count == 2
    async with factory() as session:
        assert (await session.get(SourceBudget, collection.IEX_HOST)).next_request.year == 9999
        assert "IEX_HTTP_402" in str(await source_status(session, owner))


async def test_queued_quote_revoked_after_calendar_check_never_dials(pool, monkeypatch):
    factory, owner, other, cfg, _ = pool
    cfg.iex_owner_user_id = owner
    cfg.iex_symbols = ["NVDA"]
    cfg.iex_zero_cost_entitled = True
    cfg.alpaca_api_key = cfg.alpaca_secret_key = "synthetic"
    monkeypatch.setattr(quotes, "_market_session", lambda _: "regular")
    fetch = AsyncMock()
    monkeypatch.setattr(quotes, "fetch_iex", fetch)
    async with factory.begin() as s:
        for reader in (owner, other):
            await setup_sources(s, reader, True)

    async def revoke(session, host, cap):
        await setup_sources(session, owner, False)

    monkeypatch.setattr(collection, "reserve", revoke)
    await collection._poll_quotes(owner)
    fetch.assert_not_awaited()
    async with factory() as s:
        assert await collection._subscriber(s, other)
        assert not await collection._subscriber(s, owner)
