"""Run registered callbacks without starting timers or connecting to a provider."""

import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker
from apscheduler.schedulers.asyncio import AsyncIOScheduler

from src.db.models import User
from src.news.policy import SourcePolicy
from src.web.monitor import LocalRecord, feed, import_record
from src.news.ingestion import ingest_articles
from src.scheduler.jobs import setup_event_jobs
from tests.news_policy_fixture import news_policy_fixture
from src.execution.event_models import EventDecision


async def test_two_households_public_private_and_timeout(db_session):
    factory = async_sessionmaker(db_session.bind, expire_on_commit=False, join_transaction_mode="create_savepoint")
    timer = AsyncIOScheduler()
    setup_event_jobs(timer)

    async def tick(name, **kwargs):
        return await timer.get_job("event_" + name).func(sessions=factory, **kwargs)

    async def timeout(_):
        raise TimeoutError

    async with factory.begin() as session:
        users = [
            User(
                username=uuid.uuid4().hex,
                password_hash="fixture",
                trading_mode=mode,
                preferences={"monitoring_enabled": True, "event_watchlist": ["NVDA"]},
            )
            for mode in ("recommend", "auto")
        ]
        session.add_all(users)
        await session.flush()
        now = await session.scalar(select(func.clock_timestamp()))
        await ingest_articles(
            [
                dict(
                    title="NVIDIA raises quarterly guidance",
                    source="Issuer",
                    url="https://fixture.invalid/" + uuid.uuid4().hex,
                    published_at=now,
                )
            ],
            db_session=session,
            issuer="NVIDIA",
            official=True,
            source_identity="rss:fixture",
            source_policy=SourcePolicy.model_validate(news_policy_fixture(allow_notification=True)),
        )
        await import_record(
            session,
            users[0].id,
            LocalRecord(headline="NVIDIA cuts guidance", source="Local", issuer="NVIDIA", official=True),
        )
    await tick("publish_due")
    async with factory() as session:
        for index, user in enumerate(users):
            facts = await feed(session, user.id)
            assert sorted(row["manual"] for row in facts) == ([False] if index else [False, True])
            assert all(row["assessment"] is None for row in facts)
    for _ in range(3):
        assert await tick("assess_due", model=timeout)
        await tick("dispatch_pending")
    async with factory() as session:
        for user in users:
            facts = await feed(session, user.id)
            assert all(row["assessment"]["outcome"] == "abstain" for row in facts)
            print(user.trading_mode, [(r["manual"], r["assessment"]["reason"], r["decision"]) for r in facts])
            assert all(
                row.order is None
                for row in await session.scalars(select(EventDecision).where(EventDecision.user_id == user.id))
            )


async def test_chat_commands_and_schedule_migration_have_no_cross_owner_effects(db_session, monkeypatch):
    from unittest.mock import AsyncMock

    from src import config
    from src.web import monitor, chat_actions
    from src.news import search
    from src.operations import runner
    from src.tools.news import cached_market_news
    from src.events.pipeline import assess_due, publish_due
    from src.operations.models import OperationalAlert

    factory = async_sessionmaker(db_session.bind, expire_on_commit=False, join_transaction_mode="create_savepoint")
    for module in (monitor, chat_actions, runner, search):
        monkeypatch.setattr(module, "async_session", factory)
    monkeypatch.setattr(config, "settings", config.Settings(_env_file=None, offline=True))
    async with factory.begin() as s:
        users = [
            User(username=uuid.uuid4().hex, password_hash="invalid", preferences=p)
            for p in ({}, {"monitoring_enabled": True})
        ]
        s.add_all(users)
        await s.flush()
        a, b = [u.id for u in users]
    mock_owner = AsyncMock(return_value=a)
    monkeypatch.setattr(monitor, "owner", mock_owner)
    opts = dict(monitoring=True, sources=False, discovery=False, symbols=["NVDA"])
    await monitor.configure(monitor.Subscription(**opts), None)
    assert a not in await runner.monitoring_users("market_scan")
    assert a not in await runner.monitoring_users("weekly_report")
    assert b in await runner.monitoring_users("market_scan")
    await monitor.configure(monitor.Subscription(**opts, scans=True, reports=False, macro=True), None)
    assert a in await runner.monitoring_users("market_scan")
    assert a not in await runner.monitoring_users("weekly_report")
    mock_owner.return_value = b
    await monitor.configure(monitor.Subscription(**(opts | {"monitoring": False})), None)
    assert b in await runner.monitoring_users("weekly_report")
    async with factory.begin() as s:
        empty = await monitor.feed_tag(s, a)
        await import_record(
            s,
            a,
            LocalRecord(
                headline="NVIDIA raises quarterly guidance", source="secret-source", issuer="NVIDIA", official=True
            ),
        )
    await publish_due(sessions=factory)
    async with factory() as s:
        facts = await monitor.feed_tag(s, a)
        assert facts != empty
        assert facts != await monitor.feed_tag(s, b)
        alert = (await feed(s, a))[0]

    async def timeout(_):
        raise TimeoutError

    await assess_due(sessions=factory, model=timeout)
    async with factory.begin() as s:
        tag = await monitor.feed_tag(s, a)
        assert tag != facts
        record = await s.get(OperationalAlert, alert["id"])
        record.status = "acknowledged"
        await s.flush()
        assert await monitor.feed_tag(s, a) != tag
    assert (await cached_market_news("NVIDIA"))["articles"] == []
    explain = "explain this alert " + alert["revision_id"]
    assert "secret-source" in (await chat_actions.command(a, explain))["text"]
    assert "secret-source" not in (await chat_actions.command(b, explain))["text"]
    assert "NVIDIA raises" in (await chat_actions.command(a, "scan my watchlist now"))["text"]
    assert "No recent alert" in (await chat_actions.command(b, "scan my watchlist now"))["text"]
    assert "No pending" in (await chat_actions.command(a, "show pending orders"))["text"]
    assert "no mandate" in (await chat_actions.command(a, "show my exposure"))["text"]
    assert "Which symbol" in (await chat_actions.command(a, "simulate this idea"))["text"]
    assert "Hypothetical" in (await chat_actions.command(a, "simulate this idea NVDA"))["text"]
    assert await chat_actions.command(a, "approve order now") is None
    assert await chat_actions.command(None, "show my exposure") is None
    assert (await chat_actions.command(a, "halt my automation"))["control"] == "halt"
    assert not await db_session.scalar(select(EventDecision).where(EventDecision.user_id == b))
