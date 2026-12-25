"""Committed work survives worker loss and remains isolated by owner."""

import uuid
import asyncio
from datetime import timedelta

from sqlalchemy import func, delete, select
import pytest_asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker

from src.db.models import User, NewsArticle, NewsRevision
from src.web.monitor import LocalRecord, feed, import_record
from src.events.models import Finding, EventWork
from src.events.pipeline import prune, assess_due, publish_due
from src.events.assessment import Interpretation
from src.operations.models import OperationalAlert
from src.execution.event_models import EventDecision


@pytest_asyncio.fixture
async def monitors(integration_engine):
    factory = async_sessionmaker(integration_engine, expire_on_commit=False)
    async with factory.begin() as session:
        users = [
            User(
                username="reader-" + uuid.uuid4().hex,
                password_hash="invalid",
                preferences={"monitoring_enabled": True, "event_watchlist": ["NVDA"]},
            )
            for _ in range(2)
        ]
        session.add_all(users)
        await session.flush()
        ids = [u.id for u in users]
    try:
        yield factory, *ids
    finally:
        async with factory.begin() as session:
            await session.execute(delete(EventWork).where(EventWork.owner.in_(ids)))
            articles = select(NewsArticle.id).where(NewsArticle.user_id.in_(ids))
            await session.execute(delete(NewsRevision).where(NewsRevision.article_id.in_(articles)))
            for model in (Finding, OperationalAlert, EventDecision, NewsArticle):
                await session.execute(delete(model).where(model.user_id.in_(ids)))
            await session.execute(delete(User).where(User.id.in_(ids)))


def record(headline, source="Wire", **kwargs):
    return LocalRecord(headline=headline, source=source, issuer="NVIDIA", **kwargs)


async def unavailable(data):
    raise ValueError


async def valid(data):
    return Interpretation(
        evidence="primary", impact="cash_flow", contrary="temporary", horizon="days", outcome="candidate buy"
    )


async def test_commit_copy_receipt_ownership_and_recovery(monitors):
    sessions, a, b = monitors
    title = "NVIDIA raises guidance"
    async with sessions.begin() as session:
        first = await import_record(session, a, record(title))
        assert (await import_record(session, a, record(title)))["duplicate"]
        await import_record(session, a, record(title, "Copy"))
        await import_record(session, a, record("Microsoft raises guidance"))
        await import_record(session, a, record("NVIDIA speaker celebrates a birthday"))
    await asyncio.gather(publish_due(sessions=sessions), publish_due(sessions=sessions))
    async with sessions.begin() as session:
        alerts = await feed(session, a)
        assert not await feed(session, b)
        assert len(alerts) == 1 and alerts[0]["assessment"] is None
        row = await session.scalar(select(Finding).where(Finding.user_id == a))
        row.leased_at = row.alerted_at - timedelta(seconds=60)
        row.lease = "expired"
    assert await assess_due(sessions=sessions, model=unavailable)
    assert not await assess_due(sessions=sessions, model=valid)
    async with sessions.begin() as session:
        alert = (await feed(session, a))[0]
        assert alert["assessment"]["outcome"] == "abstain"
        assert alert["assessment"]["evidence_ids"] == [alert["revision_id"]]
        assert alert["received_at"] >= first["received_at"]
        await import_record(session, a, record(title, "Issuer", official=True))
    await publish_due(sessions=sessions)
    await assess_due(sessions=sessions, model=valid)
    async with sessions.begin() as session:
        alerts = await feed(session, a)
        assert len(alerts) == 2 and alerts[0]["event_id"] == alerts[1]["event_id"]
        assert alerts[0]["verification"] == "confirmed" and alerts[0]["manual"]
        assert alerts[0]["assessment"]["outcome"] == "candidate buy"
        assert (
            await session.scalar(select(func.count()).select_from(EventDecision).where(EventDecision.user_id == a)) == 2
        )
        assert not await feed(session, b)
    await prune(sessions=sessions)


async def test_contrary_forecast_on_another_day_still_blocks_same_period(monitors):
    sessions, owner, _ = monitors
    async with sessions.begin() as session:
        yesterday = await session.scalar(select(func.clock_timestamp())) - timedelta(days=1)
        previous = await import_record(
            session, owner, record("NVIDIA cuts guidance for Q1 2027", official=True, published_at=yesterday)
        )
    await publish_due(sessions=sessions)
    await assess_due(sessions=sessions, model=unavailable)
    async with sessions.begin() as session:
        update = await import_record(session, owner, record("NVIDIA raises guidance for Q12027", official=True))
    await publish_due(sessions=sessions)
    assert await assess_due(sessions=sessions, model=valid)
    async with sessions.begin() as session:
        alerts = {row["revision_id"]: row for row in await feed(session, owner)}
        current = alerts[update["revision_id"]]
        assert current["event_id"] != alerts[previous["revision_id"]]["event_id"]
        assessment = current["assessment"]
        assert assessment["outcome"] == "abstain"
        assert assessment["reason"] == "INSUFFICIENT_OR_CONFLICTING_EVIDENCE"
        assert previous["revision_id"] in assessment["evidence_ids"]


async def test_failure_rolls_back_all_and_unresolved_never_orders(monitors):
    sessions, a, b = monitors
    async with sessions.begin() as session:
        await import_record(session, a, record("NVIDIA cuts guidance"))
        await session.rollback()
    async with sessions.begin() as session:
        await import_record(session, b, record("NVIDIA competitor appoints new CEO"))
    await publish_due(sessions=sessions)
    async with sessions.begin() as session:
        for user in [a, b]:
            assert not await feed(session, user)
            assert not await session.scalar(select(EventDecision).where(EventDecision.user_id == user))


async def test_storage_failure_is_atomic_and_backlog_yields_to_new_receipts(monitors, monkeypatch):
    """Raise PostgreSQL disk_full inside the real transaction without exhausting the host."""
    import pytest
    from sqlalchemy import text
    from sqlalchemy.exc import DBAPIError

    from src.events import pipeline

    sessions, a, b = monitors
    async with sessions.begin() as session:
        for i in range(51):
            await import_record(session, a, record(f"NVIDIA raises guidance for scenario {i}"))

    emit = pipeline.emit

    async def fail_after_alert(session, **kwargs):
        await emit(session, **kwargs)
        await session.execute(text("DO $$ BEGIN RAISE EXCEPTION 'fixture' USING ERRCODE = '53100'; END $$"))

    with monkeypatch.context() as patch:
        patch.setattr(pipeline, "emit", fail_after_alert)
        with pytest.raises(DBAPIError) as error:
            await publish_due(sessions=sessions)
        assert error.value.orig.sqlstate == "53100"
    async with sessions.begin() as session:
        assert not await feed(session, a)
        assert not await session.scalar(select(OperationalAlert).where(OperationalAlert.user_id == a))
        assert not await session.scalar(select(EventDecision).where(EventDecision.user_id == a))
        assert (
            len(
                (
                    await session.scalars(select(EventWork).where(EventWork.owner == a, EventWork.state == "queued"))
                ).all()
            )
            == 51
        )

    assert await publish_due(sessions=sessions) == 50
    async with sessions.begin() as session:
        batch = await feed(session, a)
        assert len(batch) == 50 and all(not row["headline"].endswith("scenario 0") for row in batch)
    assert await publish_due(sessions=sessions) == 1
    assert await publish_due(sessions=sessions) == 0
    async with sessions.begin() as session:
        alerts = await feed(session, a, 60)
        assert len(alerts) == len({row["revision_id"] for row in alerts}) == 51
        assert not await feed(session, b)


async def test_monitoring_is_rechecked_after_inference_and_expired_text_disappears(monitors):
    sessions, a, _ = monitors
    async with sessions.begin() as session:
        await import_record(session, a, record("NVIDIA raises quarterly guidance", official=True))
    await publish_due(sessions=sessions)

    async def disabled_during_inference(data):
        async with sessions.begin() as session:
            user = await session.get(User, a)
            user.preferences = {"monitoring_enabled": False}
        return await valid(data)

    assert not await assess_due(sessions=sessions, model=disabled_during_inference)
    async with sessions.begin() as session:
        alert = (await feed(session, a))[0]
        assert alert["assessment"]["reason"] == "MONITORING_DISABLED"
        assert not await session.scalar(select(EventDecision).where(EventDecision.user_id == a))
        article = await session.scalar(select(NewsArticle).where(NewsArticle.user_id == a))
        article.provenance = {"retention_state": "retired"}
        await session.flush()
        assert not await feed(session, a)
    await prune(sessions=sessions)
    async with sessions.begin() as session:
        assert not await session.scalar(select(OperationalAlert).where(OperationalAlert.user_id == a))
        assert not await session.scalar(select(Finding).where(Finding.user_id == a))


async def test_private_rehearsal_never_masks_public_release_or_egresses(db_session):
    from src.news.policy import SourcePolicy
    from src.news.ingestion import ingest_articles
    from tests.news_policy_fixture import news_policy_fixture

    factory = async_sessionmaker(db_session.bind, expire_on_commit=False, join_transaction_mode="create_savepoint")
    async with factory.begin() as session:
        owner = User(
            username="scope-" + uuid.uuid4().hex,
            password_hash="invalid",
            preferences={"monitoring_enabled": True, "event_discovery": True},
        )
        session.add(owner)
        await session.flush()
        title = "NVIDIA raises quarterly guidance"
        await import_record(session, owner.id, record(title, official=True))
    await publish_due(sessions=factory)
    async with factory.begin() as session:
        now = await session.scalar(select(func.clock_timestamp()))
        url = "https://fixture.invalid/" + uuid.uuid4().hex
        for approved in (False, True):
            await ingest_articles(
                [dict(title=title, source="Issuer", url=url + str(approved), published_at=now)],
                db_session=session,
                issuer="NVIDIA",
                official=True,
                source_identity="rss:fixture",
                source_policy=SourcePolicy.model_validate(news_policy_fixture(allow_notification=True))
                if approved
                else None,
            )
    await publish_due(sessions=factory)
    async with factory() as session:
        alerts = await feed(session, owner.id)
        assert len(alerts) == 2 and len({row["event_id"] for row in alerts}) == 2
        assert {row["manual"] for row in alerts} == {False, True}
        for row in alerts:
            work = await session.get(EventWork, row["revision_id"])
            assert work.notify != row["manual"]
        blocked = await session.scalar(
            select(EventWork)
            .join(NewsArticle, NewsArticle.id == EventWork.article_id)
            .where(NewsArticle.url == url + "False")
        )
        assert blocked.state == "permission"


async def test_holding_alone_subscribes_only_the_position_owner(db_session):
    from src.execution.models import SimulatorPosition, SimulatorInstrument
    from tests.integration.execution_test import seed

    factory = async_sessionmaker(db_session.bind, expire_on_commit=False, join_transaction_mode="create_savepoint")
    async with factory.begin() as session:
        owner, account, instrument = await seed(session)
        (await session.get(User, owner)).preferences = {"monitoring_enabled": True}
        (await session.get(SimulatorInstrument, instrument)).symbol = "NVDA"
        session.add(SimulatorPosition(account_id=account, instrument_id=instrument, quantity=1))
        await import_record(session, owner, record("NVIDIA raises quarterly guidance"))
        await import_record(
            session, owner, LocalRecord(headline="Microsoft raises guidance", source="Test", issuer="Microsoft")
        )
    assert await publish_due(sessions=factory) == 2
    async with factory() as session:
        assert [row["symbol"] for row in await feed(session, owner)] == ["NVDA"]


async def test_revoked_source_and_superseded_inference_lease_never_dispatch(monitors):
    sessions, a, _ = monitors
    async with sessions.begin() as session:
        await import_record(session, a, record("NVIDIA raises guidance", official=True))
    await publish_due(sessions=sessions)

    async def replaced(data):
        async with sessions.begin() as session:
            finding = await session.scalar(select(Finding).where(Finding.user_id == a))
            finding.lease = "replacement"
            finding.leased_at -= timedelta(minutes=1)
        return await valid(data)

    async def expired(data):
        async with sessions.begin() as session:
            row = await session.scalar(select(NewsArticle).where(NewsArticle.user_id == a))
            row.provenance = {"retention_state": "retired"}
        return await valid(data)

    assert not await assess_due(sessions=sessions, model=replaced)
    assert not await assess_due(sessions=sessions, model=expired)
    async with sessions() as session:
        finding = await session.scalar(select(Finding).where(Finding.user_id == a))
        assert finding.assessment["reason"] == "SOURCE_EXPIRED"
        assert not await session.scalar(select(EventDecision).where(EventDecision.user_id == a))


async def test_incomplete_or_impossible_publication_is_withheld(monitors):
    sessions, a, _ = monitors
    async with sessions.begin() as session:
        for i, patch in enumerate([{"source": ""}, {"published_at": "bad"}, {"published_at": "2099-01-01T00:00:00Z"}]):
            receipt = await import_record(session, a, record(f"NVIDIA raises guidance {i}"))
            revision = await session.get(NewsRevision, receipt["revision_id"])
            revision.evidence = revision.evidence | patch
    await publish_due(sessions=sessions)
    async with sessions() as session:
        assert not await feed(session, a)
        states = await session.scalars(select(EventWork.state).where(EventWork.owner == a))
        assert sorted(states) == ["invalid_time", "invalid_time", "review"]


async def test_macro_is_opt_in_even_during_discovery_and_has_no_decision(monitors):
    sessions, a, b = monitors
    title = "Federal Reserve issues FOMC statement"
    async with sessions.begin() as session:
        for owner in (a, b):
            user = await session.get(User, owner)
            user.preferences = {"monitoring_enabled": True, "event_discovery": True, "event_macro": owner == a}
            await import_record(session, owner, LocalRecord(headline=title, source="Fixture"))
    assert await publish_due(sessions=sessions) == 2
    assert await assess_due(sessions=sessions, model=valid)
    async with sessions() as session:
        assert not await feed(session, b)
        (alert,) = await feed(session, a)
        assert alert["symbol"] == "MACRO" and alert["kind"] == "macro"
        assert alert["assessment"]["outcome"] == "abstain" and alert["assessment"]["price"] is None
        assert not await session.scalar(select(EventDecision).where(EventDecision.user_id.in_([a, b])))


async def test_prior_statement_and_distinct_source_references_expire_with_source(monitors):
    sessions, a, b = monitors
    async with sessions.begin() as session:
        now = await session.scalar(select(func.clock_timestamp()))
        year = now.year + 1
        basis = f"FY{year} revenue guidance to USD"
        await import_record(session, b, record(f"NVIDIA raises {basis} 99 million", official=True))
        prior = await import_record(
            session,
            a,
            record(
                f"NVIDIA raises {basis} 95.25 million",
                "Issuer",
                official=True,
                published_at=now - timedelta(days=1),
            ),
        )
        wire = await import_record(session, a, record(f"NVIDIA raises {basis} 100 million"))
        current = await import_record(
            session, a, record(f"NVIDIA raises {basis} 100.00 million", "Issuer", official=True)
        )
    await publish_due(sessions=sessions)
    for _ in range(4):
        assert await assess_due(sessions=sessions, model=valid)
    async with sessions.begin() as session:
        alert = next(row for row in await feed(session, a) if row["revision_id"] == current["revision_id"])
        result = alert["assessment"]
        refs = {item["relation"]: item["id"] for item in result["sources"]}
        assert refs == {
            "primary": current["revision_id"],
            "prior": prior["revision_id"],
            "related": wire["revision_id"],
        }
        assert result["comparison"]["delta"] == "4.75" and result["comparison"]["currency"] == "USD"
        assert result["outcome"] == "candidate buy"
        (await session.get(NewsArticle, prior["article_id"])).provenance = {"retention_state": "retired"}
    async with sessions() as session:
        alert = next(row for row in await feed(session, a) if row["revision_id"] == current["revision_id"])
        assert alert["assessment"]["comparison"] is None
        assert "prior" not in [s["relation"] for s in alert["assessment"]["sources"]]


async def test_contradiction_arriving_during_inference_cancels_candidate(monitors):
    sessions, a, _ = monitors
    async with sessions.begin() as session:
        current = await import_record(session, a, record("NVIDIA raises guidance", official=True))
    await publish_due(sessions=sessions)

    async def delayed(inputs):
        async with sessions.begin() as session:
            await import_record(session, a, record("NVIDIA cuts guidance", official=True))
        await publish_due(sessions=sessions)
        return await valid(inputs)

    assert await assess_due(sessions=sessions, model=delayed)
    async with sessions() as session:
        alert = next(row for row in await feed(session, a) if row["revision_id"] == current["revision_id"])
        assert alert["assessment"]["outcome"] == "abstain"
        assert alert["assessment"]["reason"] == "EVIDENCE_CHANGED"


async def test_measured_pre_event_price_requires_a_matching_owner_and_feed(db_session):
    from src.news.quotes import import_quote
    from src.events.evidence import price_context

    owner = User(username=uuid.uuid4().hex, password_hash="fixture")
    other = User(username=uuid.uuid4().hex, password_hash="fixture")
    db_session.add_all([owner, other])
    await db_session.flush()
    data = dict(symbol="NVDA", bid="99", ask="101", bid_size=20, ask_size=50, reference="95")
    previous = await import_quote(db_session, owner.id, data)
    published = (await db_session.scalar(select(func.clock_timestamp()))).isoformat()
    current = await import_quote(db_session, owner.id, dict(data, bid="104", ask="106"))
    context = await price_context(db_session, owner.id, current, published)
    assert context["reference"] == "100" and context["reference_at"] == previous["observed_at"]
    assert context["reference_basis"] == "pre_event" and current["reference"] == "95"
    assert await price_context(db_session, other.id, current, published) == current
    closing = dict(current, feed="another", reference_basis="prior_close")
    assert await price_context(db_session, owner.id, closing, published) == closing
