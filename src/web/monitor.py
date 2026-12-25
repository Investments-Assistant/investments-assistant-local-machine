"""Authenticated local monitoring, private file imports and delivery controls."""

import json

from fastapi import Depends, Request, Response, APIRouter, HTTPException
from pydantic import Field, BaseModel, ConfigDict, StrictBool, AwareDatetime
from sqlalchemy import func, select

from src import config
from src.events import discord
from src.web.auth import require_csrf
from src.db.models import User, NewsArticle, NewsRevision
from src.operations import runner, lifecycle
from src.db.database import async_session
from src.news.quotes import import_quote
from src.news.traffic import household
from src.events.models import Finding, EventWork
from src.events.resolve import REGISTRY
from src.news.retention import policy_eligible
from src.events.evidence import annotate
from src.events.pipeline import enqueue
from src.news.collection import setup_sources, source_status
from src.execution.policy import PolicyDenied, digest
from src.operations.models import OperationalAlert
from src.news.source_models import MarketQuote
from src.execution.event_models import EventDecision
from src.web.broker_observations import owner
from src.agent.clients.llama_cpp_client import model_status

router = APIRouter(prefix="/api/monitor")
write = [Depends(require_csrf)]


class Subscription(BaseModel):
    model_config = ConfigDict(extra="forbid")
    monitoring: StrictBool
    sources: StrictBool
    discovery: StrictBool
    scans: StrictBool | None = None
    reports: StrictBool | None = None
    macro: StrictBool | None = None
    symbols: list[str] = Field(max_length=32)


class LocalRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    headline: str = Field(min_length=1, max_length=500)
    source: str = Field(min_length=1, max_length=90)
    issuer: str | None = Field(default=None, max_length=80)
    link: str | None = Field(default=None, max_length=800, pattern=r"^https://[a-zA-Z0-9.-]+/[^\s<>]*$")
    published_at: AwareDatetime | None = None
    official: StrictBool = False
    quote: dict | None = None


@router.post("/settings", dependencies=write)
async def configure(body: Subscription, request: Request):
    user_id = await owner(request)
    symbols = sorted(set(body.symbols))
    if not set(symbols) <= {item.symbol for item in REGISTRY.values()}:
        raise HTTPException(422, "Choose symbols from the local registry")
    async with async_session.begin() as session:
        user = await session.get(User, user_id, with_for_update=True)
        if not user or not user.is_active:
            raise HTTPException(401, "Account inactive")
        scans = runner.enabled(user.preferences, "market_scan")
        reports = runner.enabled(user.preferences, "weekly_report")
        user.preferences = {
            **user.preferences,
            "monitoring_enabled": body.monitoring,
            "event_discovery": body.discovery,
            "event_macro": user.preferences.get("event_macro") is True if body.macro is None else body.macro,
            "scan_enabled": scans if body.scans is None else body.scans,
            "report_enabled": reports if body.reports is None else body.reports,
            "event_watchlist": symbols,
        }
        try:
            await setup_sources(session, user_id, body.sources)
        except PolicyDenied as exc:
            raise HTTPException(409, exc.code) from None
    return {"saved": True}


async def import_record(session, user_id, body):
    """Treat all file contents as an owner's private scenario, even an issuer label."""
    now = await session.scalar(select(func.clock_timestamp()))
    if body.published_at and body.published_at > now:
        raise ValueError("Future publication")
    if body.quote:
        await import_quote(session, user_id, body.quote)
    key = digest(
        [user_id, body.link or body.source, body.headline, body.published_at.isoformat() if body.published_at else ""]
    )
    url = "local://" + key
    old = await session.scalar(select(NewsArticle).where(NewsArticle.user_id == user_id, NewsArticle.url == url))
    if old:
        return {"duplicate": True, "article_id": old.id}
    published = body.published_at or now
    article = NewsArticle(
        title=body.headline,
        source=body.source,
        url=url,
        visibility="private",
        user_id=user_id,
        fetched_at=now,
        available_at=now,
        published_at=published,
        content_hash=key,
        provenance={"local_import": True, "publication_assumed": body.published_at is None},
    )
    session.add(article)
    await session.flush()
    revision = NewsRevision(
        article_id=article.id,
        available_at=now,
        content_hash=key,
        evidence=dict(
            title=body.headline,
            source=body.source,
            url=body.link or url,
            published_at=published.isoformat(),
            provenance=article.provenance,
        ),
    )
    session.add(revision)
    await session.flush()
    await enqueue(session, article, revision, issuer=body.issuer, official=body.official, manual=True)
    return dict(article_id=article.id, revision_id=revision.id, received_at=now)


@router.post("/import", dependencies=write)
async def upload(request: Request):
    user_id = await owner(request)
    try:
        data = await request.json()
        async with async_session.begin() as session:
            user = await session.get(User, user_id, with_for_update=True)
            if not user or not user.is_active:
                raise HTTPException(401, "Account inactive")
            if not isinstance(data, dict) or len(json.dumps(data)) > 16000:
                raise ValueError
            if set(data) == {"quote"}:
                return await import_quote(session, user_id, data["quote"])
            return await import_record(session, user_id, LocalRecord.model_validate(data))
    except (ValueError, TypeError):
        raise HTTPException(422, "Invalid local file, quote or timestamp") from None


@router.post("/discord", dependencies=write)
async def destination(request: Request):
    user_id = await owner(request)
    try:
        data = await request.json()
        async with async_session.begin() as session:
            if data == {"test": True}:
                await discord.send_test(session, user_id)
            elif isinstance(data, dict) and set(data) == {"url"}:
                await discord.configure(session, user_id, data["url"])
            else:
                raise ValueError
        return {"saved": True}
    except (ValueError, TypeError):
        # Never echo validation input, even in a malformed webhook request.
        raise HTTPException(422, "Check the webhook, encryption key and offline status") from None


def _recent(user_id, limit, *columns):
    return (
        select(*columns)
        .join(NewsRevision, NewsRevision.id == Finding.revision_id)
        .join(NewsArticle, NewsArticle.id == NewsRevision.article_id)
        .join(OperationalAlert, OperationalAlert.id == Finding.alert_id)
        .join(EventWork, EventWork.revision_id == Finding.revision_id)
        .outerjoin(
            EventDecision, (EventDecision.user_id == user_id) & (EventDecision.revision_id == Finding.revision_id)
        )
        .where(Finding.user_id == user_id, OperationalAlert.user_id == user_id, policy_eligible())
        .order_by(Finding.alerted_at.desc(), Finding.id)
        .limit(limit)
    )


async def feed_tag(session, user_id):
    """Exclude article bodies. Include expiry of older references outside the visible page."""
    rows = (
        await session.execute(
            _recent(
                user_id,
                50,
                Finding.id,
                Finding.ready_at,
                OperationalAlert.status,
                EventDecision.status,
                EventDecision.reason,
                EventDecision.decided_at,
                Finding.assessment["sources"],
            )
        )
    ).all()
    ids = {ref["id"] for row in rows for ref in row[-1] or ()}
    eligible = []
    if ids:
        eligible = list(
            await session.scalars(
                select(NewsRevision.id)
                .join(NewsArticle, NewsArticle.id == NewsRevision.article_id)
                .join(Finding, Finding.revision_id == NewsRevision.id)
                .where(Finding.user_id == user_id, NewsRevision.id.in_(ids), policy_eligible())
                .order_by(NewsRevision.id)
            )
        )
    return 'W/"' + digest([user_id, [tuple(r) for r in rows], eligible]) + '"'


async def feed(session, user_id, limit=50):
    records = (
        await session.execute(
            _recent(user_id, limit, Finding, NewsRevision.evidence, OperationalAlert.status, EventWork, EventDecision)
        )
    ).all()
    rows = [
        dict(
            id=f.alert_id,
            status=status,
            symbol=f.symbol,
            kind=f.kind,
            event_id=f.event_id,
            origin=work.origin,
            revision_id=f.revision_id,
            source=e["source"],
            link=e.get("url"),
            headline=e["title"],
            verification=f.verification,
            manual=work.manual,
            published_at=e.get("published_at"),
            received_at=f.received_at,
            alerted_at=f.alerted_at,
            ready_at=f.ready_at,
            receipt_to_alert_ms=round((f.alerted_at - f.received_at).total_seconds() * 1000),
            assessment=f.assessment,
            decision=(decision.reason or decision.status) if decision else None,
            decided_at=decision.decided_at if decision else None,
        )
        for f, e, status, work, decision in records
    ]
    return await annotate(session, user_id, rows)


@router.get("/feed")
async def latest(request: Request, response: Response):
    user_id = await owner(request)
    async with async_session() as session:
        tag = await feed_tag(session, user_id)
        headers = {"ETag": tag, "Cache-Control": "private, no-store"}
        if request.headers.get("if-none-match") == tag:
            return Response(status_code=304, headers=headers)
        response.headers.update(headers)
        return await feed(session, user_id)


@router.get("")
async def overview(request: Request):
    from src.web.chat_socket import queue

    user_id = await owner(request)
    async with async_session() as session:
        user = await session.get(User, user_id)
        prefs = user.preferences
        watchlist = prefs["event_watchlist"] if isinstance(prefs.get("event_watchlist"), list) else []
        now = await session.scalar(select(func.clock_timestamp()))
        queued, oldest = (
            await session.execute(
                select(func.count(), func.min(Finding.alerted_at)).where(
                    Finding.user_id == user_id, Finding.ready_at.is_(None)
                )
            )
        ).one()
        failures = await session.scalar(
            select(func.count())
            .select_from(Finding)
            .where(Finding.user_id == user_id, Finding.assessment["reason"].as_string().like("MODEL%"))
        )
        latest_quote = await session.scalar(
            select(MarketQuote.observation)
            .where(MarketQuote.user_id == user_id)
            .order_by(MarketQuote.received_at.desc())
            .limit(1)
        )
        if latest_quote:
            from src.events.assessment import observed_move

            latest_quote = observed_move(latest_quote, now)
        return dict(
            offline=config.settings.offline,
            monitoring=prefs.get("monitoring_enabled") is True,
            scans=runner.enabled(prefs, "market_scan"),
            reports=runner.enabled(prefs, "weekly_report"),
            macro=prefs.get("event_macro") is True,
            schedule=await runner.preview(session, user_id, prefs, now),
            storage=lifecycle.status(),
            traffic=household.status(),
            chat=queue.stats(),
            discovery=prefs.get("event_discovery") is True,
            symbols=watchlist,
            registry=sorted(i.symbol for i in REGISTRY.values()),
            model=model_status(),
            quote=latest_quote,
            queue=queued,
            oldest_seconds=round((now - oldest).total_seconds(), 1) if oldest else 0,
            model_failures=failures,
            discord=await discord.status(session, user_id),
            collection=await source_status(session, user_id, symbols=watchlist),
            broker_writes=not config.settings.offline
            and config.settings.ibkr_enabled
            and bool(config.settings.event_broker_grants_file),
            live=config.settings.live_trading_enabled and not config.settings.offline,
        )
