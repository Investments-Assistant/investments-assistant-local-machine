"""One-way Discord delivery. Only the public event pipeline may schedule an alert."""

import re
import json
import math
import uuid
import asyncio
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

import httpx
from sqlalchemy import func, delete, select, update
from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy.dialects.postgresql import insert

from src import config
from src.db.models import User, NewsArticle, NewsRevision
from src.db.database import async_session
from src.news.policy import source_policy
from src.events.models import Finding, EventWork
from src.news.retention import policy_eligible
from src.events.discord_models import (
    DiscordDelivery as Delivery,
    DiscordDestination as Destination,
)

WEBHOOK = re.compile(r"https://discord\.com/api/(?:v10/)?webhooks/[1-9][0-9]{15,19}/[A-Za-z0-9_-]{32,200}")
DAILY_LIMIT = 500
MAX_ATTEMPTS = 3
EXPIRES = timedelta(minutes=15)
EDIT = "assessment:"
PUBLIC_IMPACT = {
    "earnings": "Revised expectations could affect future cash flows.",
    "leadership": "A leadership change could affect execution of the current strategy.",
    "regulatory": "A ruling may change market access or compliance costs.",
    "macro": "Rate decisions can affect financing costs. The market response is uncertain.",
}


def _vault():
    try:
        return Fernet(config.settings.broker_credentials_key.strip().encode("ascii"))
    except (ValueError, TypeError):
        raise ValueError("DISCORD_VAULT_UNAVAILABLE") from None


def _validate(url):
    if not isinstance(url, str) or not WEBHOOK.fullmatch(url):
        raise ValueError("INVALID_DISCORD_WEBHOOK")
    return url


def _url(destination):
    try:
        owner, generation, url = _vault().decrypt(destination.encrypted_url.encode()).decode().split("\n")
    except (InvalidToken, ValueError):
        raise ValueError("DISCORD_VAULT_UNAVAILABLE") from None
    if owner != destination.user_id or generation != destination.generation:
        raise ValueError("DISCORD_CREDENTIAL_MISMATCH")
    return _validate(url)


async def configure(session, user_id, url: str | None):
    if not await session.scalar(select(User.id).where(User.id == user_id, User.is_active).with_for_update()):
        raise ValueError("INACTIVE_OWNER")
    now = await session.scalar(select(func.clock_timestamp()))
    generation = uuid.uuid4().hex
    sealed = None
    if url is not None:
        payload = f"{user_id}\n{generation}\n{_validate(url)}"
        sealed = _vault().encrypt(payload.encode()).decode()
    values = dict(generation=generation, encrypted_url=sealed, state="enabled" if sealed else "disabled")
    # Rotating a URL never redirects old work or resets a rate limit.
    statement = insert(Destination).values(
        user_id=user_id, attempts_today=0, budget_day=now.date(), next_due=now, **values
    )
    await session.execute(statement.on_conflict_do_update(index_elements=["user_id"], set_=values))
    await session.execute(
        update(Delivery).where(Delivery.user_id == user_id, Delivery.state == "pending").values(state="cancelled")
    )


async def status(session, user_id):
    destination = await session.scalar(
        select(Destination).where(Destination.user_id == user_id).execution_options(populate_existing=True)
    )
    enabled = bool(destination and destination.state == "enabled")
    receipt = test_receipt = None
    if enabled:
        # A previous channel or a concurrent public alert cannot confirm a new test.
        latest = (
            select(Delivery.state, Delivery.message_id, Delivery.attempted_at, Delivery.acknowledged_at)
            .where(Delivery.user_id == user_id, Delivery.generation == destination.generation)
            .order_by(Delivery.received_at.desc(), Delivery.id.desc())
            .limit(1)
        )
        receipt = (await session.execute(latest)).first()
        test = (await session.execute(latest.where(Delivery.event_id == "test"))).first()
        if test:
            test_receipt = test._asdict()
    counts = dict(
        (
            await session.execute(
                select(Delivery.state, func.count()).where(Delivery.user_id == user_id).group_by(Delivery.state)
            )
        ).all()
    )
    now = await session.scalar(select(func.clock_timestamp()))
    return {
        "enabled": enabled,
        "offline": config.settings.offline,
        "state": receipt.state if receipt else destination.state if destination else "disabled",
        "message_id": receipt.message_id if receipt else None,
        "attempted_at": receipt.attempted_at if receipt else None,
        "acknowledged_at": receipt.acknowledged_at if receipt else None,
        "test_receipt": test_receipt,
        "pending": counts.get("pending", 0),
        "uncertain": counts.get("uncertain", 0),
        "attempts_today": destination.attempts_today if destination and destination.budget_day >= now.date() else 0,
        "daily_limit": DAILY_LIMIT,
        "next_due": destination.next_due if destination else None,
    }


async def _queue(session, user_id, event_id, revision_id, content, received_at, generation=None):
    generation = generation or await session.scalar(
        select(Destination.generation).where(Destination.user_id == user_id, Destination.state == "enabled")
    )
    if not generation:
        return False
    statement = insert(Delivery).values(
        id=uuid.uuid4().hex,
        user_id=user_id,
        generation=generation,
        event_id=event_id,
        revision_id=revision_id,
        received_at=received_at,
        state="pending",
        attempts=0,
        content=content,
    )
    return bool(await session.scalar(statement.on_conflict_do_nothing().returning(Delivery.id)))


async def send_test(session, user_id):
    if config.settings.offline:
        raise ValueError("DISCORD_OFFLINE")
    now = await session.scalar(select(func.clock_timestamp()))
    if not await _queue(session, user_id, "test", uuid.uuid4().hex, "Investment Assistant · Test notification", now):
        raise ValueError("DISCORD_NOT_CONFIGURED")


async def schedule(
    session, user_id, event_id, revision_id, headline, symbol, verification, published_at, received_at, link
):
    """Call within the alert transaction, after checking publication and redistribution rights."""
    content = _fact(headline, symbol, verification, published_at, received_at, link)
    if not content:
        return False
    # Keep only the reference. Reconstruct the text after checking current rights at dispatch.
    return await _queue(session, user_id, event_id, revision_id, "", received_at)


def _fact(headline, symbol, verification, published_at, received_at, link):
    if not link or not re.fullmatch(r"https://[A-Za-z0-9.-]+/[^\s<>]*", link):
        return False
    # Strip tracking parameters, mentions and embedded links in untrusted headlines.
    source = urlsplit(link)._replace(query="", fragment="").geturl()
    if len(source) > 500 or "/webhooks/" in source:
        return False
    title = re.sub(r"https?://\S+", "", " ".join(headline.split()), flags=re.I).replace("@", "＠")[:260]
    published = published_at.astimezone(UTC).isoformat(timespec="seconds")
    received = received_at.astimezone(UTC).isoformat(timespec="seconds")
    return f"{symbol[:16]} · {verification[:60]} · {title}\nPublished {published} · Received {received}\n<{source}>"


async def schedule_assessment(session, finding):
    """Reserve an edit in the original generation, never a new message or new destination."""
    original = await session.scalar(
        select(Delivery)
        .join(Destination, Destination.user_id == Delivery.user_id)
        .where(
            Delivery.user_id == finding.user_id,
            Delivery.event_id == finding.event_id,
            Delivery.revision_id == finding.revision_id,
            Delivery.digest.is_(False),
            Delivery.state.in_(("pending", "uncertain", "delivered")),
            Destination.generation == Delivery.generation,
            Destination.state == "enabled",
        )
    )
    if not original or finding.ready_at - original.received_at > EXPIRES:
        return False
    # Do not put model output, another revision or an owner's holdings into the outbox.
    return await _queue(
        session,
        finding.user_id,
        finding.event_id,
        EDIT + finding.revision_id,
        "",
        original.received_at,
        generation=original.generation,
    )


def _conclusion(finding):
    # Only the current public revision contributes. Never disclose a local decision or its reason.
    if finding.verification in ("filing", "correction"):
        return "Review the underlying disclosure before inferring an impact."
    if finding.verification != "confirmed" and finding.kind != "macro":
        return "The outcome is unconfirmed. A later disclosure could change this report."
    return PUBLIC_IMPACT.get(finding.kind, "The market impact remains uncertain.")


def _allowed(evidence):
    from src.news.catalog import catalog

    declaration = evidence.get("provenance", {}).get("source_policy", {})
    identity = declaration.get("identity")
    if not identity:
        return False
    try:
        feed = next((f for f in catalog() if f.identity == identity), None)
        policy = feed.policy() if feed else source_policy(config.settings, identity).require_collection()
        return (
            policy.allow_notification
            and policy.transport == "public_https"
            and declaration.get("sha256") == policy.fingerprint
            and urlsplit(evidence["url"]).hostname in policy.article_hosts
        )
    except (ValueError, KeyError, TypeError):
        return False


async def _permitted_content(session, delivery):
    """Regenerate content from a still-current public revision immediately before sending."""
    now = await session.scalar(select(func.clock_timestamp()))
    if now < delivery.received_at or (not delivery.digest and now - delivery.received_at > EXPIRES):
        return False
    if delivery.event_id == "test":
        return delivery.content
    prefs = await session.scalar(select(User.preferences).where(User.id == delivery.user_id))
    if not prefs or prefs.get("monitoring_enabled") is not True:
        return False
    if delivery.digest:
        return delivery.content  # A local expiry count only, with no report content.
    editing = delivery.revision_id.startswith(EDIT)
    revision = delivery.revision_id.removeprefix(EDIT)
    row = (
        await session.execute(
            select(Finding, NewsRevision.evidence)
            .join(NewsRevision, NewsRevision.id == Finding.revision_id)
            .join(NewsArticle, NewsArticle.id == NewsRevision.article_id)
            .join(EventWork, EventWork.revision_id == Finding.revision_id)
            .where(
                Finding.user_id == delivery.user_id,
                Finding.event_id == delivery.event_id,
                Finding.revision_id == revision,
                Finding.received_at == delivery.received_at,
                EventWork.notify,
                EventWork.manual.is_(False),
                EventWork.owner.is_(None),
                EventWork.article_id == NewsArticle.id,
                NewsArticle.visibility == "public",
                NewsArticle.user_id.is_(None),
                NewsArticle.available_at == NewsRevision.available_at,
                NewsArticle.content_hash == NewsRevision.content_hash,
                policy_eligible(),
            )
        )
    ).first()
    if not row:
        return False
    finding, evidence = row
    if finding.kind == "macro":
        if prefs.get("event_macro") is not True:
            return False
    elif prefs.get("event_discovery") is not True and finding.symbol not in (prefs.get("event_watchlist") or []):
        from src.events.pipeline import _exposure

        if not any(float(x) > 0 for x in (await _exposure(session, delivery.user_id, finding.symbol)).values()):
            return False
    if not _allowed(evidence):
        return False
    newer = select(Finding.id).where(
        Finding.user_id == delivery.user_id,
        Finding.event_id == delivery.event_id,
        Finding.received_at > finding.received_at,
    )
    if not editing:
        newer = newer.where(Finding.verification.in_(("denied", "correction")))
    if await session.scalar(newer.limit(1)):
        return False
    published = datetime.fromisoformat(evidence["published_at"])
    if published > delivery.received_at or now - published > EXPIRES:
        return False
    fact = _fact(
        evidence["title"], finding.symbol, finding.verification, published, finding.received_at, evidence["url"]
    )
    if not fact or (editing and not finding.ready_at):
        return False
    return fact + ("\nAssessment · " + _conclusion(finding) if editing else "")


async def _claim(session):
    now = await session.scalar(select(func.clock_timestamp()))
    query = (
        select(Destination, Delivery)
        .join(Delivery, (Delivery.user_id == Destination.user_id) & (Delivery.generation == Destination.generation))
        .join(User, User.id == Destination.user_id)
        .where(
            User.is_active,
            Destination.state == "enabled",
            Destination.next_due <= now,
            (Destination.budget_day < now.date()) | (Destination.attempts_today < DAILY_LIMIT),
            Delivery.state == "pending",
            Delivery.received_at <= now,
        )
        .order_by(Delivery.revision_id.startswith(EDIT), Delivery.received_at, Delivery.id)
        .with_for_update(of=Destination, skip_locked=True)
        .limit(1)
    )
    pair = (await session.execute(query)).first()
    if not pair:
        return None
    destination, delivery = pair
    if now.date() > destination.budget_day:
        destination.budget_day, destination.attempts_today = now.date(), 0
    if now - delivery.received_at > EXPIRES and not delivery.digest:
        if delivery.event_id == "test" or delivery.revision_id.startswith(EDIT):
            delivery.state = "expired"
            return None
        # Keep each local alert. Use the oldest pending intent as a single dated digest.
        expired = await session.execute(
            update(Delivery)
            .where(
                Delivery.user_id == delivery.user_id,
                Delivery.generation == delivery.generation,
                Delivery.id != delivery.id,
                Delivery.event_id != "test",
                ~Delivery.revision_id.startswith(EDIT),
                Delivery.state == "pending",
                Delivery.received_at < now - EXPIRES,
            )
            .values(state="summarized")
        )
        delivery.digest = True
        count = expired.rowcount + 1
        delivery.content = (
            f"Since {delivery.received_at.date()} UTC, {count} expired alert{'s' if count > 1 else ''}. "
            "Review the local Investment Assistant history."
        )
    destination.attempts_today += 1
    destination.next_due = now + timedelta(seconds=10)
    # Once committed, even a process crash after sending cannot trigger a blind retry.
    delivery.state = "uncertain"
    delivery.attempts += 1
    delivery.attempted_at = delivery.attempted_at or now
    return delivery.id


def _cooldown(response, body):
    if response.status_code != 429 and response.headers.get("X-RateLimit-Remaining") != "0":
        return 0
    values = [
        response.headers.get("Retry-After"),
        response.headers.get("X-RateLimit-Reset-After"),
        body.get("retry_after"),
    ]
    try:
        delay = max(float(value) for value in values if value is not None)
    except (TypeError, ValueError):
        return 60
    return max(1, delay) if math.isfinite(delay) and delay <= 31536000 else 31536000


async def _request(transport, url, content, previous):
    # Direct transport avoids client URL logging, proxy discovery and redirects.
    path = f"/messages/{previous}" if previous else "?wait=true"
    request = httpx.Request(
        "PATCH" if previous else "POST",
        url + path,
        json={"content": content, "allowed_mentions": {"parse": []}, "flags": 4},
    )
    async with asyncio.timeout(4):
        response = await transport.handle_async_request(request)
        try:
            raw = bytearray()
            async for chunk in response.aiter_bytes():
                raw.extend(chunk)
                if len(raw) > 65536:
                    raise ValueError("DISCORD_RESPONSE_TOO_LARGE")
            try:
                payload = json.loads(raw)
            except ValueError:
                payload = {}
            return response, payload if isinstance(payload, dict) else {}
        finally:
            await response.aclose()


async def _send(session, delivery_id, transport):
    delivery = await session.get(Delivery, delivery_id)
    destination = await session.scalar(
        select(Destination)
        .join(User, User.id == Destination.user_id)
        .where(
            Destination.user_id == delivery.user_id,
            Destination.generation == delivery.generation,
            Destination.state == "enabled",
            User.is_active,
        )
        .with_for_update(of=Destination)
    )
    if not destination or config.settings.offline:
        delivery.state = "cancelled"
        return
    try:
        url = _url(destination)
    except ValueError:
        destination.state = delivery.state = "unavailable"
        return
    editing = delivery.revision_id.startswith(EDIT)
    previous = (
        await session.scalar(
            select(Delivery.message_id)
            .where(
                Delivery.user_id == delivery.user_id,
                Delivery.generation == delivery.generation,
                Delivery.event_id == delivery.event_id,
                Delivery.state == "delivered",
                Delivery.digest.is_(False),
                Delivery.revision_id == delivery.revision_id.removeprefix(EDIT) if editing else True,
            )
            .order_by(Delivery.acknowledged_at.desc())
            .limit(1)
        )
        if delivery.event_id != "test" and not delivery.digest
        else None
    )
    content = await _permitted_content(session, delivery)
    if config.settings.offline or not content or (editing and not previous):
        delivery.state = "cancelled"
        # No request left the process. Release only this claim's crash fence, never a provider cooldown.
        if delivery.attempted_at and destination.next_due == delivery.attempted_at + timedelta(seconds=10):
            destination.next_due = await session.scalar(select(func.clock_timestamp()))
        return
    try:
        response, body = await _request(transport, url, content, previous)
    except (TimeoutError, httpx.HTTPError, ValueError, OSError):
        # A late acknowledgement is indistinguishable from a lost message. Keep uncertain.
        return
    now = await session.scalar(select(func.clock_timestamp()))
    delay = _cooldown(response, body)
    destination.next_due = now + timedelta(seconds=delay)
    if response.status_code == 429:
        if body.get("global") or response.headers.get("X-RateLimit-Global"):
            await session.execute(
                update(Destination)
                .where(Destination.next_due < destination.next_due)
                .values(next_due=destination.next_due)
            )
        delivery.state = "pending" if delivery.attempts < MAX_ATTEMPTS else "throttled"
    elif response.status_code in {401, 403, 404}:
        destination.state = delivery.state = "revoked"
        destination.encrypted_url = None
        await session.execute(
            update(Delivery)
            .where(Delivery.user_id == delivery.user_id, Delivery.state == "pending")
            .values(state="cancelled")
        )
    elif response.status_code == 200:
        message = body.get("id")
        if (
            isinstance(message, str)
            and re.fullmatch("[1-9][0-9]{0,19}", message)
            and (not previous or message == previous)
        ):
            delivery.message_id = message
            delivery.state = "delivered"
            delivery.acknowledged_at = now
    elif 300 <= response.status_code < 500:
        delivery.state = "rejected"


async def deliver_due(*, sessions=async_session, transport=None):
    if config.settings.offline:
        return
    async with sessions.begin() as session:
        delivery_id = await _claim(session)
    if not delivery_id:
        return
    async with transport or httpx.AsyncHTTPTransport(trust_env=False, retries=0) as outbound:
        for index in range(5):
            async with sessions.begin() as session:
                await _send(session, delivery_id, outbound)
            if index == 4:
                break
            async with sessions.begin() as session:
                delivery_id = await _claim(session)
            if not delivery_id:
                break


async def prune(session):
    cutoff = await session.scalar(select(func.clock_timestamp())) - timedelta(days=30)
    resolved = (
        select(Delivery.id)
        .where(Delivery.received_at < cutoff, Delivery.state.not_in(("pending", "uncertain")))
        .order_by(Delivery.received_at)
        .limit(2000)
    )
    await session.execute(delete(Delivery).where(Delivery.id.in_(resolved)))
    # Keep unresolved receipts for reconciliation without retaining stale public text.
    stale = (
        select(Delivery.id)
        .where(
            Delivery.received_at < cutoff,
            Delivery.state.in_(("pending", "uncertain")),
            Delivery.content != "",
            Delivery.digest.is_(False),
        )
        .order_by(Delivery.received_at)
        .limit(2000)
    )
    await session.execute(update(Delivery).where(Delivery.id.in_(stale)).values(content=""))
