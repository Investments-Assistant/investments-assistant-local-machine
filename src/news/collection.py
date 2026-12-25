"""One non-login ingestion principal, one durable lease per source across all users."""

import random
import asyncio
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from src import config
from src.news import quotes
from src.db.models import User
from src.news.http import PublicFetchError
from src.db.database import async_session
from src.news.budgets import reserve, cooldown
from src.news.catalog import catalog
from src.news.runtime import run_source, source_key
from src.operations.jobs import acquire, complete
from src.execution.policy import PolicyDenied
from src.operations.models import JobLease
from src.security.sessions import assert_active
from src.news.source_models import SourceBudget, SourceConsent
from src.operations.lifecycle import disk_status

SERVICE = "dcf68c9e-ad64-482b-8ab1-f83e09bcf7e6"
SERVICE_HASH = "!no-password-public-news-only"
IEX_HOST = "data.alpaca.markets"
IEX_NAME = "quotes:alpaca-iex"
IEX_BUDGET = 5760


async def setup_sources(session, user_id, enabled):
    await assert_active(session, user_id)
    if type(enabled) is not bool or user_id == SERVICE:
        raise ValueError("Explicit source choice required")
    if enabled:
        await session.execute(
            insert(User)
            .values(
                id=SERVICE,
                username=f"public-news-{SERVICE}",
                password_hash=SERVICE_HASH,
                display_name="Public news service",
                trading_mode="recommend",
                is_active=True,
            )
            .on_conflict_do_nothing()
        )
        if not await _service_active(session):
            raise PolicyDenied("NEWS_SERVICE_CONFLICT")
    await session.execute(
        insert(SourceConsent)
        .values(user_id=user_id, enabled=enabled)
        .on_conflict_do_update(index_elements=["user_id"], set_={"enabled": enabled})
    )


async def _service_active(session):
    return await session.scalar(
        select(User.id).where(User.id == SERVICE, User.password_hash == SERVICE_HASH, User.is_active.is_(True))
    )


async def _subscriber(session, user_id=None):
    query = select(SourceConsent.user_id).join(User).where(SourceConsent.enabled.is_(True), User.is_active.is_(True))
    if user_id:
        query = query.where(SourceConsent.user_id == user_id)
    return await session.scalar(query.limit(1))


async def assert_enabled(session):
    if config.settings.offline or not await _subscriber(session) or not await _service_active(session):
        raise PolicyDenied("COLLECTION_DISABLED")


async def _state(session, owner):
    now = await session.scalar(select(func.clock_timestamp()))
    jobs = await session.scalars(
        select(JobLease).where(
            ((JobLease.user_id == SERVICE) & JobLease.name.startswith("news:"))
            | ((JobLease.user_id == owner) & (JobLease.name == IEX_NAME))
        )
    )
    budgets = await session.scalars(select(SourceBudget))
    return now, {row.name: row for row in jobs}, {row.host: row for row in budgets}


async def source_status(session, user_id, *, symbols=()):
    from src.news.catalog import FED
    from src.events.resolve import REGISTRY, resolve

    await assert_active(session, user_id)
    enabled = bool(await _subscriber(session, user_id))
    now, jobs, budgets = await _state(session, user_id)
    sources = []

    def report(name, key, host, cap, seconds, reason=None):
        row, budget = jobs.get(key), budgets.get(host)
        used = budget.used if budget and budget.day == now.date() else 0
        if key == IEX_NAME and user_id != config.settings.iex_owner_user_id:
            used = 0
        last = row.last_success if row else None
        stale = last is None or now < last or now - last > timedelta(seconds=seconds * 2)
        checkpoint = row.checkpoint if row else {}
        status = reason or ("disabled" if not enabled else "offline" if config.settings.offline else None)
        if not status and row:
            status = row.failure_code
        if not status and used >= cap:
            status = "budget exhausted"
        sources.append(
            dict(
                name=name,
                enabled=enabled and not reason,
                status=status or ("waiting" if not last else "stale" if stale else "working"),
                last_success=last.isoformat() if last else None,
                next_due=row.next_due.isoformat() if row else None,
                last_published=checkpoint.get("last_published"),
                observation_lag_s=checkpoint.get("observation_lag_s"),
                observed_at=checkpoint.get("observed_at"),
                requests_today=used,
                budget=cap,
                stale=stale,
                gap=checkpoint.get("gap"),
                fetched=checkpoint.get("fetched", 0),
            )
        )

    coverage = {sym: {"issuer": [], "edgar": [], "independent": [], "quote": []} for sym in symbols}
    for feed in catalog():
        key = source_key(feed.identity)
        try:
            policy = feed.policy()
        except (ValueError, PolicyDenied) as exc:
            report(feed.name, key, feed.host, 0, 0, getattr(exc, "code", "SOURCE_POLICY_INVALID"))
        else:
            report(feed.name, key, feed.host, policy.daily_budget, policy.minimum_interval_seconds)
        if feed.issuer or feed.cik:
            match = REGISTRY.get(resolve("", issuer=feed.cik or feed.issuer))
            if match and match.symbol in coverage:
                coverage[match.symbol]["edgar" if feed.cik else "issuer"].append(sources[-1])
        elif feed.url != FED:
            for item in coverage.values():
                item["independent"].append(sources[-1])
    if not config.settings.sec_issuers:
        report("SEC EDGAR", "unconfigured", "sec.gov", 0, 0, "TRACKED_CIK_REQUIRED")
    reason = None
    try:
        quotes.iex_scope(user_id)
    except PolicyDenied as exc:
        reason = exc.code
    report("Alpaca IEX quotes", IEX_NAME, IEX_HOST, IEX_BUDGET, 15, reason)
    for symbol, item in coverage.items():
        if not reason and symbol in config.settings.iex_symbols:
            item["quote"].append(sources[-1])
        for role, rows in item.items():
            item[role] = [row["name"] + " · " + row["status"] for row in rows]
    return {"enabled": enabled, "sources": sources, "coverage": coverage}


def _due(job, budget, now, cap):
    if job and (job.next_due > now or job.lease_until > now):
        return False
    return not budget or (budget.next_request <= now and (budget.day < now.date() or budget.used < cap))


async def _poll_quotes(owner):
    async with async_session.begin() as session:
        if not await _subscriber(session, owner):
            return
        symbols = quotes.iex_scope(owner)
        now = await session.scalar(select(func.clock_timestamp()))
        if await asyncio.to_thread(quotes._market_session, now) != "regular":
            return
        lease = await acquire(session, user_id=owner, name=IEX_NAME, lease_seconds=45)
        if not lease:
            return
        await reserve(session, IEX_HOST, IEX_BUDGET)
    try:
        async with asyncio.timeout(12):
            async with async_session() as session:
                if not await _subscriber(session, owner) or quotes.iex_scope(owner) != symbols:
                    raise PolicyDenied("IEX_CONSENT_CHANGED")
            values = await quotes.fetch_iex(owner)
        async with async_session.begin() as session:
            if not await _subscriber(session, owner) or quotes.iex_scope(owner) != symbols:
                raise PolicyDenied("IEX_CONSENT_CHANGED")
            received = await session.scalar(select(func.clock_timestamp()))
            for value in values:
                await quotes._store(session, owner, value, manual=False, received=received)
            await complete(
                session,
                lease_id=lease[0],
                token=lease[1],
                interval_seconds=15,
                checkpoint={"fetched": len(values), "last_published": max(v.observed_at for v in values).isoformat()},
            )
    except Exception as exc:
        code = str(exc) if isinstance(exc, (PolicyDenied, PublicFetchError)) else "IEX_UNAVAILABLE"
        delay = min(86400, max(300, getattr(exc, "retry_after", None) or 0))
        async with async_session.begin() as session:
            await cooldown(session, IEX_HOST, delay, payment_required=code == "IEX_HTTP_402")
            await complete(
                session, lease_id=lease[0], token=lease[1], interval_seconds=delay, failure_code=code, checkpoint={}
            )


async def poll_due(*, requested_by=None, symbols=()):
    """Short scheduler tick. Pick one affordable source per host, oldest due first."""
    if config.settings.offline or disk_status()["paused"]:
        return
    owner = config.settings.iex_owner_user_id
    async with async_session() as session:
        if not await _subscriber(session, requested_by) or not await _service_active(session):
            return
        now, jobs, budgets = await _state(session, owner)

    def due_time(feed):
        row = jobs.get(source_key(feed.identity))
        return row.next_due if row else now - timedelta(days=1)

    work = []
    hosts = set()
    # Reserve room for a due market observation before admitting bulk feed downloads.
    if owner and requested_by in (None, owner) and _due(jobs.get(IEX_NAME), budgets.get(IEX_HOST), now, IEX_BUDGET):
        try:
            quotes.iex_scope(owner)
        except PolicyDenied:
            pass
        else:
            work.append(_poll_quotes(owner))
    for feed in sorted(catalog(), key=due_time):
        if requested_by and feed.issuer:
            from src.events.resolve import REGISTRY, resolve

            match = REGISTRY.get(resolve("", issuer=feed.cik or feed.issuer))
            if not match or match.symbol not in symbols:
                continue
        try:
            policy = feed.policy()
        except (PolicyDenied, ValueError):
            continue
        if feed.host in hosts or not _due(
            jobs.get(source_key(feed.identity)), budgets.get(feed.host), now, policy.daily_budget
        ):
            continue
        hosts.add(feed.host)
        interval = min(86400, policy.minimum_interval_seconds + random.randint(0, 4))
        work.append(run_source(SERVICE, feed.identity, feed.fetch, interval_seconds=interval, feed=feed))
        if len(work) == 2:
            break
    if work:
        await asyncio.gather(*work)
