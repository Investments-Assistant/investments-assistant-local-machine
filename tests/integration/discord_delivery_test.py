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
from src.db.models import User
from src.events.discord_models import (
    DiscordDelivery as Delivery,
    DiscordDestination as Destination,
)

TOKEN = "SYNTHETIC_" * 5
URL = f"https://discord.com/api/webhooks/123456789012345678/{TOKEN}"
pytestmark = pytest.mark.integration


@pytest.fixture
async def hook(db_session, force_development_env):
    force_development_env.broker_credentials_key = Fernet.generate_key().decode()
    force_development_env.offline = False
    sessions = async_sessionmaker(db_session.bind, expire_on_commit=False, join_transaction_mode="create_savepoint")
    async with sessions.begin() as session:
        owner = User(username=uuid.uuid4().hex, password_hash="fixture")
        session.add(owner)
        await session.flush()
        await discord.configure(session, owner.id, URL)
    return sessions, owner.id


async def queue(session, owner, revision="r1", minutes=0):
    now = datetime.now(UTC) - timedelta(minutes=minutes)
    return await discord.schedule(
        session,
        owner,
        "event",
        revision,
        "Public headline @everyone https://example.org",
        "NVDA",
        "reported",
        now - timedelta(seconds=2),
        now,
        "https://example.org/story?tracking=sensitive",
    )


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
