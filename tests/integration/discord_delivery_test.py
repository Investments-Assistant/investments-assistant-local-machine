"""Transactional notifications with PostgreSQL and an in-memory Discord transport only."""

import json
import uuid
import logging
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import func, select, update
from cryptography.fernet import Fernet
from sqlalchemy.ext.asyncio import async_sessionmaker

from src.events import discord
from src.db.models import User, NewsArticle, NewsRevision
from src.news.policy import source_policy
from src.events.models import Finding, EventWork
from src.events.discord_models import (
    DiscordDelivery as Delivery,
    DiscordDestination as Destination,
)
from tests.news_policy_fixture import news_policy_fixture

TOKEN = "SYNTHETIC_" * 5
URL = f"https://discord.com/api/webhooks/123456789012345678/{TOKEN}"
pytestmark = pytest.mark.integration


@pytest.fixture
async def hook(db_session, force_development_env):
    force_development_env.broker_credentials_key = Fernet.generate_key().decode()
    force_development_env.offline = False
    force_development_env.news_source_policies = {
        "rss:fixture": news_policy_fixture(allow_notification=True, article_hosts=["example.org"])
    }
    sessions = async_sessionmaker(db_session.bind, expire_on_commit=False, join_transaction_mode="create_savepoint")
    async with sessions.begin() as session:
        owner = User(
            username=uuid.uuid4().hex,
            password_hash="fixture",
            preferences={"monitoring_enabled": True, "event_watchlist": ["NVDA"]},
        )
        session.add(owner)
        await session.flush()
        await discord.configure(session, owner.id, URL)
    return sessions, owner.id


async def queue(session, owner, revision="r1", minutes=0):
    now = datetime.now(UTC) - timedelta(minutes=minutes)
    title = "Public headline @everyone https://example.org"
    link = f"https://example.org/story/{revision}?tracking=sensitive"
    published = now - timedelta(seconds=2)
    if not await discord.schedule(
        session,
        owner,
        "event",
        revision,
        title,
        "NVDA",
        "reported",
        published,
        now,
        link,
    ):
        return False
    policy = source_policy(discord.config.settings, "rss:fixture")
    provenance = {
        "source_policy": dict(identity="rss:fixture", sha256=policy.fingerprint, policy=policy.model_dump(mode="json"))
    }
    article = NewsArticle(
        title=title,
        source="Wire",
        url=link,
        published_at=published,
        available_at=now,
        provenance=provenance,
        content_hash=revision,
    )
    session.add(article)
    await session.flush()
    session.add_all(
        [
            NewsRevision(
                id=revision,
                article_id=article.id,
                content_hash=revision,
                available_at=now,
                evidence=dict(
                    title=title, source="Wire", url=link, published_at=published.isoformat(), provenance=provenance
                ),
            ),
            EventWork(
                revision_id=revision,
                article_id=article.id,
                received_at=now,
                official=False,
                manual=False,
                notify=True,
                event_id="event",
                state="classified",
            ),
            Finding(
                user_id=owner,
                event_id="event",
                revision_id=revision,
                material_key=revision,
                symbol="NVDA",
                kind="earnings",
                verification="reported",
                received_at=now,
                alerted_at=now,
            ),
        ]
    )
    await session.flush()
    return True


def mock(requests, code=200, **body):
    def handle(request):
        requests.append(request)
        return httpx.Response(code, json=body)

    return httpx.MockTransport(handle)


async def test_commit_rollback_dedup_update_receipts_and_privacy(hook, caplog):
    sessions, owner = hook
    requests = []
    caplog.set_level(logging.DEBUG, logger="httpx")
    async with sessions() as session:
        assert await queue(session, owner)
        await session.rollback()
    await discord.deliver_due(sessions=sessions, transport=mock(requests))
    assert requests == []
    async with sessions.begin() as session:
        assert await queue(session, owner)
        assert not await queue(session, owner)
        assert not await queue(session, "another-owner")
        assert TOKEN not in (await session.get(Destination, owner)).encrypted_url
        assert (await discord.status(session, "another-owner"))["pending"] == 0
    await discord.deliver_due(sessions=sessions, transport=mock(requests, id="123"))
    async with sessions.begin() as session:
        receipt = await discord.status(session, owner)
        assert receipt["state"] == "delivered" and receipt["message_id"] == "123"
        assert receipt["acknowledged_at"] >= receipt["attempted_at"]
        assert TOKEN not in repr(receipt)
        assert await queue(session, owner, "r2")
    await discord.deliver_due(sessions=sessions, transport=mock(requests, id="123"))
    assert [r.method for r in requests] == ["POST", "PATCH"]
    assert requests[0].url.params["wait"] == "true"
    assert requests[1].url.path.endswith("/messages/123")
    for request in requests:
        data = json.loads(request.content)
        assert data["allowed_mentions"] == {"parse": []}
        assert all(item in data["content"] for item in ["NVDA", "Public headline", "reported", "Published", "Received"])
        assert all(item not in data["content"] for item in [owner, TOKEN, "@everyone", "tracking", "sensitive"])
    assert TOKEN not in caplog.text


async def test_attempt_without_receipt_never_retried(hook):
    sessions, owner = hook
    calls = []

    def lost(request):
        calls.append(request)
        raise httpx.ReadTimeout("Lost acknowledgement")

    async with sessions.begin() as session:
        await discord.send_test(session, owner)
    await discord.deliver_due(sessions=sessions, transport=httpx.MockTransport(lost))
    async with sessions.begin() as session:
        await session.execute(update(Destination).where(Destination.user_id == owner).values(next_due=func.now()))
        assert (await discord.status(session, owner))["uncertain"] == 1
        await discord.send_test(session, owner)
    # Simulate another worker committing a claim, then terminating before the receipt.
    async with sessions.begin() as session:
        assert await discord._claim(session)
    await discord.deliver_due(sessions=sessions, transport=mock(calls))
    async with sessions.begin() as session:
        assert (await discord.status(session, owner))["uncertain"] == 2
    assert len(calls) == 1


async def test_honors_rate_limit_across_restarts_and_stops(hook):
    sessions, owner = hook
    calls = []
    async with sessions.begin() as session:
        await discord.send_test(session, owner)
    for count in range(1, discord.MAX_ATTEMPTS + 1):
        await discord.deliver_due(sessions=sessions, transport=mock(calls, 429, retry_after=20.5, **{"global": True}))
        await discord.deliver_due(sessions=sessions, transport=mock(calls))
        assert len(calls) == count
        async with sessions.begin() as session:
            status = await discord.status(session, owner)
            assert status["next_due"] - status["attempted_at"] >= timedelta(seconds=20.5)
            await session.execute(update(Destination).where(Destination.user_id == owner).values(next_due=func.now()))
    assert status["state"] == "throttled"


@pytest.mark.parametrize(
    "code,state", [(403, "revoked"), (404, "revoked"), (302, "rejected"), (500, "uncertain"), (200, "uncertain")]
)
async def test_no_follow_redirect_invalid_receipt_or_revoke(hook, code, state):
    sessions, owner = hook
    calls = []
    async with sessions.begin() as session:
        await discord.send_test(session, owner)
    await discord.deliver_due(sessions=sessions, transport=mock(calls, code))
    async with sessions.begin() as session:
        assert (await discord.status(session, owner))["state"] == state
        if state == "revoked":
            assert (await session.get(Destination, owner)).encrypted_url is None
            with pytest.raises(ValueError, match="NOT_CONFIGURED"):
                await discord.send_test(session, owner)
    assert len(calls) == 1


async def test_offline_digest_retention_and_budget(hook, force_development_env):
    sessions, owner = hook
    force_development_env.offline = True
    calls = []
    async with sessions.begin() as session:
        with pytest.raises(ValueError, match="OFFLINE"):
            await discord.send_test(session, owner)
        await queue(session, owner, minutes=31 * 1440)
        await queue(session, owner, "r2", minutes=35)
    await discord.deliver_due(sessions=sessions, transport=mock(calls))
    assert not calls
    force_development_env.offline = False
    await discord.deliver_due(sessions=sessions, transport=mock(calls, id="456"))
    assert len(calls) == 1
    assert "2 expired alerts" in json.loads(calls[0].content)["content"]
    async with sessions.begin() as session:
        assert not await queue(session, owner)
        await discord.prune(session)
        assert await session.scalar(select(func.count()).select_from(Delivery).where(Delivery.user_id == owner)) == 1
        (await session.get(Destination, owner)).attempts_today = discord.DAILY_LIMIT
        await discord.send_test(session, owner)
    await discord.deliver_due(sessions=sessions, transport=mock(calls))
    assert len(calls) == 1


async def test_consent_rotation_and_vault_mismatch(hook, force_development_env):
    sessions, owner = hook
    calls = []
    async with sessions.begin() as session:
        await discord.send_test(session, owner)
        await discord.configure(session, owner, None)
        assert not await queue(session, owner)
        await discord.configure(session, owner, URL)
    await discord.deliver_due(sessions=sessions, transport=mock(calls))
    async with sessions.begin() as session:
        await discord.send_test(session, owner)
    force_development_env.broker_credentials_key = Fernet.generate_key().decode()
    await discord.deliver_due(sessions=sessions, transport=mock(calls))
    assert not calls
    async with sessions.begin() as session:
        assert (await discord.status(session, owner))["state"] == "unavailable"


async def test_receipt_only_confirms_latest_test_on_current_destination(hook):
    sessions, owner = hook
    calls = []
    async with sessions.begin() as session:
        await discord.send_test(session, owner)
    await discord.deliver_due(sessions=sessions, transport=mock(calls, id="101"))
    async with sessions.begin() as session:
        receipt = (await discord.status(session, owner))["test_receipt"]
        assert receipt["state"] == "delivered" and receipt["message_id"] == "101"
        assert receipt["acknowledged_at"] >= receipt["attempted_at"]
        await discord.send_test(session, owner)
        pending = await discord.status(session, owner)
        assert pending["test_receipt"]["state"] == "pending"
        assert not pending["test_receipt"]["message_id"] and not pending["message_id"]
        await discord.configure(session, owner, URL + "new")
        rotated = await discord.status(session, owner)
        assert rotated["state"] == "enabled" and not rotated["test_receipt"] and not rotated["message_id"]
        await discord.send_test(session, owner)
    await discord.deliver_due(sessions=sessions, transport=mock(calls, id="102"))
    async with sessions.begin() as session:
        assert await queue(session, owner)
    await discord.deliver_due(sessions=sessions, transport=mock(calls, id="103"))
    async with sessions.begin() as session:
        status = await discord.status(session, owner)
        assert status["message_id"] == "103" and status["test_receipt"]["message_id"] == "102"
        assert not (await discord.status(session, "other"))["test_receipt"]
    assert len(calls) == 3


@pytest.mark.parametrize("reason", ["disabled", "rotated", "offline", "inactive"])
async def test_recheck_consent_between_claim_and_send(hook, force_development_env, reason):
    sessions, owner = hook
    calls = []
    async with sessions.begin() as session:
        await discord.send_test(session, owner)
        claimed = await discord._claim(session)
    async with sessions.begin() as session:
        if reason == "offline":
            force_development_env.offline = True
        elif reason == "inactive":
            (await session.get(User, owner)).is_active = False
            with pytest.raises(ValueError, match="INACTIVE_OWNER"):
                await discord.configure(session, owner, URL)
        else:
            await discord.configure(session, owner, None if reason == "disabled" else URL + "rotated")
    async with sessions.begin() as session:
        await discord._send(session, claimed, mock(calls, id="123"))
        assert (await session.get(Delivery, claimed)).state == "cancelled"
    assert not calls


@pytest.mark.parametrize("problem", ["key", "owner", "generation"])
async def test_vault_credentials_are_scoped_and_invalid_key_denied(hook, force_development_env, problem):
    sessions, owner = hook
    calls = []
    async with sessions.begin() as session:
        if problem == "key":
            force_development_env.broker_credentials_key = "invalid"
            with pytest.raises(ValueError, match="^DISCORD_VAULT_UNAVAILABLE$"):
                await discord.configure(session, owner, URL)
        else:
            destination = await session.get(Destination, owner)
            subject = "other" if problem == "owner" else owner
            generation = "old" if problem == "generation" else destination.generation
            payload = f"{subject}\n{generation}\n{URL}".encode()
            destination.encrypted_url = Fernet(force_development_env.broker_credentials_key).encrypt(payload).decode()
            with pytest.raises(ValueError, match="^DISCORD_CREDENTIAL_MISMATCH$"):
                discord._url(destination)
        await discord.send_test(session, owner)
    await discord.deliver_due(sessions=sessions, transport=mock(calls))
    async with sessions.begin() as session:
        status = await discord.status(session, owner)
        assert status["state"] == "unavailable" and not status["enabled"] and TOKEN not in repr(status)
    assert not calls


async def test_unsafe_source_links_never_queued(hook):
    sessions, owner = hook
    now = datetime.now(UTC)
    async with sessions.begin() as session:
        for index, link in enumerate(["", "http://example.org/news", URL, "https://example.org/" + "a" * 500]):
            assert not await discord.schedule(
                session, owner, "event", str(index), "Title", "NVDA", "reported", now, now, link
            )
        assert (await discord.status(session, owner))["pending"] == 0


@pytest.mark.parametrize("reply", [b"{", b"[]", b'{"id":"12"}' + b" " * 65536, b'{"id":"invalid"}'])
async def test_malformed_or_oversized_acknowledgement_stays_uncertain(hook, reply):
    sessions, owner = hook
    calls = []

    def respond(request):
        calls.append(request)
        return httpx.Response(200, content=reply)

    async with sessions.begin() as session:
        await discord.send_test(session, owner)
    await discord.deliver_due(sessions=sessions, transport=httpx.MockTransport(respond))
    async with sessions.begin() as session:
        test = (await discord.status(session, owner))["test_receipt"]
        assert test["state"] == "uncertain" and not test["message_id"] and not test["acknowledged_at"]
    assert len(calls) == 1


async def test_budget_rollover_and_per_tick_ceiling(hook):
    sessions, owner = hook
    calls = []
    async with sessions.begin() as session:
        destination = await session.get(Destination, owner)
        destination.attempts_today = discord.DAILY_LIMIT
        for _ in range(6):
            await discord.send_test(session, owner)
    await discord.deliver_due(sessions=sessions, transport=mock(calls, id="456"))
    assert not calls
    async with sessions.begin() as session:
        destination = await session.get(Destination, owner)
        destination.budget_day -= timedelta(days=1)
        assert (await discord.status(session, owner))["attempts_today"] == 0
    await discord.deliver_due(sessions=sessions, transport=mock(calls, id="456"))
    async with sessions.begin() as session:
        status = await discord.status(session, owner)
        assert status["attempts_today"] == len(calls) == 5 and status["pending"] == 1


async def test_expired_test_is_never_an_alert_digest_or_an_acknowledgement(hook):
    sessions, owner = hook
    calls = []
    async with sessions.begin() as session:
        assert await queue(session, owner, minutes=45)
        await discord.send_test(session, owner)
        await session.execute(
            update(Delivery)
            .where(Delivery.user_id == owner, Delivery.event_id == "test")
            .values(received_at=func.clock_timestamp() - timedelta(minutes=20))
        )
    await discord.deliver_due(sessions=sessions, transport=mock(calls, id="456"))
    async with sessions.begin() as session:
        test = (await discord.status(session, owner))["test_receipt"]
        assert test["state"] == "expired" and not test["message_id"]
        assert await queue(session, owner, "revision")
    await discord.deliver_due(sessions=sessions, transport=mock(calls, id="789"))
    assert [r.method for r in calls] == ["POST", "POST"]
    assert "1 expired alert." in json.loads(calls[0].content)["content"]


async def test_public_fact_assessment_and_correction_share_one_message(hook):
    from src.news.ingestion import ingest_articles
    from src.events.pipeline import assess_due, publish_due

    sessions, owner = hook
    calls = []

    async def publish(title):
        async with sessions.begin() as session:
            await ingest_articles(
                [dict(title=title, source="Synthetic", url="https://example.org/news", published_at=datetime.now(UTC))],
                db_session=session,
                issuer="NVIDIA",
                official=True,
                source_identity="rss:fixture",
                source_policy=source_policy(discord.config.settings, "rss:fixture"),
            )
        await publish_due(sessions=sessions)
        await discord.deliver_due(sessions=sessions, transport=mock(calls, id="123"))

    async def model(inputs):
        return dict(
            evidence="primary", impact="cash_flow", contrary="temporary", horizon="days", outcome="candidate buy"
        )

    await publish("NVIDIA raises guidance")
    assert await assess_due(sessions=sessions, model=model)
    await discord.deliver_due(sessions=sessions, transport=mock(calls, id="123"))
    await publish("Correction to NVIDIA earnings")
    assert [r.method for r in calls] == ["POST", "PATCH", "PATCH"]
    assert all(r.url.path.endswith("/messages/123") for r in calls[1:])
    contents = [json.loads(r.content)["content"] for r in calls]
    assert "Assessment" not in contents[0]
    assert "Assessment" in contents[1] and "cash flows" in contents[1]
    assert "correction" in contents[2] and "raises guidance" not in contents[2]
    assert all(owner not in text and "candidate" not in text and "exposure" not in text for text in contents)


@pytest.mark.parametrize("reason", ["revoked", "superseded", "withdrawn", "disabled", "private"])
async def test_cancel_before_external_send_when_public_rights_change(hook, force_development_env, reason):
    sessions, owner = hook
    calls = []
    async with sessions.begin() as session:
        assert await queue(session, owner)
        claimed = await discord._claim(session)
    async with sessions.begin() as session:
        work = await session.get(EventWork, "r1")
        if reason == "revoked":
            force_development_env.news_source_policies["rss:fixture"]["allow_notification"] = False
        elif reason == "superseded":
            (await session.get(NewsArticle, work.article_id)).content_hash = "replacement"
        elif reason == "withdrawn":
            work.notify = False
        elif reason == "private":
            (await session.get(NewsArticle, work.article_id)).visibility = "private"
        else:
            (await session.get(User, owner)).preferences = {"monitoring_enabled": False}
    async with sessions.begin() as session:
        await discord._send(session, claimed, mock(calls, id="123"))
        assert (await session.get(Delivery, claimed)).state == "cancelled"
        assert (await session.get(Destination, owner)).next_due <= await session.scalar(select(func.clock_timestamp()))
    assert not calls


async def test_no_assessment_post_after_lost_ack_and_unresolved_receipt_survives_prune(hook):
    sessions, owner = hook
    calls = []
    async with sessions.begin() as session:
        assert await queue(session, owner)
        finding = await session.scalar(select(Finding).where(Finding.user_id == owner))
        finding.ready_at = datetime.now(UTC)
        assert await discord.schedule_assessment(session, finding)
    await discord.deliver_due(sessions=sessions, transport=mock(calls, 500))
    assert [req.method for req in calls] == ["POST"]
    async with sessions.begin() as session:
        await session.execute(
            update(Delivery)
            .where(Delivery.user_id == owner)
            .values(received_at=func.clock_timestamp() - timedelta(days=31))
        )
        await discord.prune(session)
        (receipt,) = (await session.scalars(select(Delivery).where(Delivery.user_id == owner))).all()
        assert receipt.state == "uncertain" and receipt.content == ""
