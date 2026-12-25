"""Atomically queue immutable evidence. Facts commit before inference or delivery."""

import uuid
from datetime import datetime, timedelta

from sqlalchemy import or_, cast, func, delete, select
from sqlalchemy.dialects.postgresql import JSONB, insert

from src.events import discord
from src.db.models import User, NewsArticle, NewsRevision
from src.execution import event_dispatch
from src.db.database import async_session
from src.news.quotes import latest_quote
from src.events.models import Finding, EventWork
from src.events.resolve import classify, identities
from src.news.retention import policy_eligible
from src.events.evidence import related, price_context
from src.execution.models import SimulatorAccount, SimulatorPosition, SimulatorInstrument
from src.execution.policy import digest
from src.events.assessment import assess, interpret
from src.operations.alerts import emit
from src.operations.models import OperationalAlert
from src.execution.event_authority import ledger, current


async def enqueue(session, article, revision, *, issuer=None, official=False, notification_allowed=False, manual=False):
    if article.visibility not in ("private", "public") or (article.visibility == "private") != bool(article.user_id):
        return
    if not revision.id or revision.article_id != article.id or not revision.available_at:
        raise ValueError("Missing revision identity or availability")
    await session.execute(
        insert(EventWork)
        .values(
            revision_id=revision.id,
            article_id=article.id,
            received_at=revision.available_at,
            owner=article.user_id,
            issuer=issuer,
            official=official,
            manual=manual,
            notify=notification_allowed and article.visibility == "public" and not manual,
        )
        .on_conflict_do_nothing()
    )


async def _exposure(session, user_id, symbol):
    result = {}
    quantity = await session.scalar(
        select(func.sum(SimulatorPosition.quantity))
        .join(SimulatorInstrument, SimulatorInstrument.id == SimulatorPosition.instrument_id)
        .join(SimulatorAccount, SimulatorAccount.id == SimulatorPosition.account_id)
        .where(
            SimulatorAccount.user_id == user_id,
            SimulatorInstrument.symbol == symbol,
            SimulatorInstrument.account_id == SimulatorAccount.id,
        )
    )
    if quantity:
        result["practice_shares"] = str(quantity)
    mandate = await current(session, user_id, active=True)
    if mandate:
        _, _, positions = await ledger(session, mandate)
        result["allocated_shares"] = str(positions.get(symbol, 0))
    return result


async def _publish(session, user_id, work, evidence, result, material, published):
    title = evidence["title"]
    if work.manual:
        title = "[Local import] " + title
    finding_id = await session.scalar(
        insert(Finding)
        .values(
            user_id=user_id,
            revision_id=work.revision_id,
            event_id=work.event_id,
            material_key=material,
            symbol=result["symbol"],
            kind=result["kind"],
            verification=work.verification,
            received_at=work.received_at,
            alerted_at=func.clock_timestamp(),
        )
        .on_conflict_do_nothing()
        .returning(Finding.id)
    )
    if not finding_id:
        return
    finding = await session.get(Finding, finding_id)
    finding.alert_id = await emit(
        session,
        user_id=user_id,
        rule="market:" + material[:48],
        observed_value=result["symbol"],
        threshold=work.verification,
        severity="info",
        message=f"{result['symbol']} · {work.verification} · {evidence['source']} · {title}"[:512],
        evidence_at=work.received_at,
    )
    if work.notify and published and not work.owner:
        await discord.schedule(
            session,
            user_id,
            work.event_id,
            work.revision_id,
            title,
            result["symbol"],
            work.verification,
            published,
            work.received_at,
            evidence["url"],
        )


def _records():
    return (
        select(EventWork, NewsRevision.evidence)
        .join(NewsRevision, NewsRevision.id == EventWork.revision_id)
        .join(NewsArticle, NewsArticle.id == EventWork.article_id)
        .where(
            NewsRevision.article_id == NewsArticle.id,
            NewsRevision.available_at == EventWork.received_at,
            NewsArticle.user_id.is_not_distinct_from(EventWork.owner),
            policy_eligible(),
            or_(
                (NewsArticle.visibility == "public") & EventWork.owner.is_(None),
                (NewsArticle.visibility == "private") & EventWork.owner.is_not(None),
            ),
        )
    )


async def publish_due(*, sessions=async_session):
    """Claim a bounded newest-first batch. Commit a fact, subscription and intent together."""
    async with sessions.begin() as session:
        now = await session.scalar(select(func.clock_timestamp()))
        batch = (
            await session.execute(
                _records()
                .where(EventWork.state == "queued", EventWork.received_at <= now)
                .order_by(EventWork.received_at.desc())
                .limit(50)
                .with_for_update(of=EventWork, skip_locked=True)
            )
        ).all()
        if not batch:
            return 0
        users = (
            await session.scalars(
                select(User).where(User.is_active, cast(User.preferences, JSONB).contains({"monitoring_enabled": True}))
            )
        ).all()
        for work, evidence in batch:
            work.state = "review"
            policy = evidence.get("provenance", {}).get("source_policy", {}).get("policy", {})
            if not work.manual and (policy.get("unattended") is not True or policy.get("zero_cost") is not True):
                work.state = "permission"
                continue
            if not evidence.get("title") or not evidence.get("source"):
                continue
            try:
                published = datetime.fromisoformat(evidence["published_at"]) if evidence.get("published_at") else None
            except (TypeError, ValueError):
                work.state = "invalid_time"
                continue
            if published and (published.tzinfo is None or published > work.received_at):
                work.state = "invalid_time"
                continue
            result = classify(evidence["title"], official=work.official, issuer=work.issuer, published=published)
            if not result:
                continue
            work.event_id, work.origin, material = identities(result, evidence, work.received_at)
            # A private rehearsal cannot suppress or contradict a later public release.
            if work.manual:
                work.event_id = digest(["practice", work.owner, work.event_id])
                material = digest(["practice", work.owner, material])
            work.verification = result["verification"]
            work.state = "classified"
            for user in users:
                if work.owner and work.owner != user.id:
                    continue
                prefs = user.preferences
                symbol = result["symbol"]
                watchlist = prefs.get("event_watchlist")
                if result["kind"] == "macro":
                    if prefs.get("event_macro") is not True:
                        continue
                elif not (prefs.get("event_discovery") is True or isinstance(watchlist, list) and symbol in watchlist):
                    exposure = await _exposure(session, user.id, symbol)
                    if not any(float(x) > 0 for x in exposure.values()):
                        continue
                await _publish(session, user.id, work, evidence, result, material, published)
        return len(batch)


async def _claim(session):
    now = await session.scalar(select(func.clock_timestamp()))
    row = (
        await session.execute(
            _records()
            .add_columns(Finding)
            .join(Finding, Finding.revision_id == EventWork.revision_id)
            .join(User, User.id == Finding.user_id)
            .where(
                Finding.ready_at.is_(None),
                User.is_active,
                cast(User.preferences, JSONB).contains({"monitoring_enabled": True}),
                or_(Finding.kind != "macro", cast(User.preferences, JSONB).contains({"event_macro": True})),
                or_(EventWork.owner.is_(None), EventWork.owner == User.id),
                or_(
                    Finding.leased_at.is_(None),
                    Finding.leased_at < now - timedelta(seconds=55),
                    Finding.leased_at > now,
                ),
            )
            .order_by(Finding.alerted_at.desc())
            .limit(1)
            .with_for_update(of=Finding, skip_locked=True)
        )
    ).first()
    if not row:
        return None
    work, evidence, finding = row
    finding.lease = uuid.uuid4().hex
    finding.leased_at = now
    quote, exposure = None, {}
    if finding.kind != "macro":
        quote = await latest_quote(session, finding.user_id, finding.symbol)
        exposure = await _exposure(session, finding.user_id, finding.symbol)
    reports, comparison = await related(session, work, finding, evidence, now)
    return (
        finding.id,
        finding.lease,
        work,
        quote,
        dict(
            evidence=evidence,
            finding=finding,
            quote=await price_context(session, finding.user_id, quote, evidence.get("published_at")),
            exposure=exposure,
            conflicting=[],
            reports=reports,
            comparison=comparison,
            now=now,
        ),
    )


async def assess_due(*, sessions=async_session, model=interpret):
    """Keep the database and notification worker free while the bounded model runs."""
    async with sessions.begin() as session:
        claim = await _claim(session)
    if not claim:
        return False
    key, token, work, original_quote, inputs = claim
    result = await assess(**inputs, model=model)
    async with sessions.begin() as session:
        finding = await session.scalar(
            select(Finding)
            .where(Finding.id == key, Finding.lease == token, Finding.ready_at.is_(None))
            .with_for_update()
        )
        if not finding:
            return False
        finding.ready_at = await session.scalar(select(func.clock_timestamp()))
        user = await session.get(User, finding.user_id)
        if (
            not user
            or not user.is_active
            or user.preferences.get("monitoring_enabled") is not True
            or (finding.kind == "macro" and user.preferences.get("event_macro") is not True)
        ):
            finding.assessment = {"outcome": "abstain", "reason": "MONITORING_DISABLED"}
            return False
        ids = result["evidence_ids"]
        eligible = (await session.execute(_records().where(EventWork.revision_id.in_(ids)))).all()
        if len(eligible) != len(ids):
            finding.assessment = {"outcome": "abstain", "reason": "SOURCE_EXPIRED"}
            return False
        evidence = inputs["evidence"]
        if result["outcome"].startswith("candidate"):
            reports, _ = await related(session, work, finding, evidence, finding.ready_at)
            if reports != inputs["reports"]:
                result.update(outcome="abstain", reason="EVIDENCE_CHANGED")
        finding.assessment = result
        if work.notify and not work.manual and not work.owner:
            await discord.schedule_assessment(session, finding)
        if finding.kind == "macro":
            return True
        published = evidence.get("published_at")
        await event_dispatch.enqueue(
            session,
            user_id=finding.user_id,
            revision_id=finding.revision_id,
            symbol=finding.symbol,
            outcome=result["outcome"],
            verified=finding.verification == "confirmed",
            received_at=finding.received_at,
            official=work.official,
            manual=work.manual,
            event_type=finding.kind,
            published_at=datetime.fromisoformat(published) if published else None,
            headline=evidence["title"],
            quote=original_quote,
        )
    return True


async def prune(*, sessions=async_session):
    async with sessions.begin() as session:
        await discord.prune(session)
        cutoff = func.now() - timedelta(days=30)
        expired = (
            select(EventWork.revision_id)
            .join(NewsArticle, NewsArticle.id == EventWork.article_id)
            .where(or_(EventWork.received_at < cutoff, ~policy_eligible()))
            .limit(2000)
        )
        ids = list(await session.scalars(expired))
        if ids:
            await session.execute(
                delete(OperationalAlert).where(
                    OperationalAlert.id.in_(select(Finding.alert_id).where(Finding.revision_id.in_(ids)))
                )
            )
            await session.execute(delete(Finding).where(Finding.revision_id.in_(ids)))
            await session.execute(delete(EventWork).where(EventWork.revision_id.in_(ids)))
