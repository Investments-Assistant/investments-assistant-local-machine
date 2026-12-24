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
