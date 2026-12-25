"""Bounded expiry and process-local pressure indicators. Never erase owner files."""

import shutil
from pathlib import Path

from sqlalchemy import func, text, select

from src.config import settings
from src.db.models import NewsArticle
from src.db.database import async_session
from src.news.quotes import QUOTE_BATCH, prune_quotes, expired_quotes
from src.news.cleanup import cleanup_plan, remove_expired_content
from src.news.retention import policy_expired

_last = {}


def disk_status():
    # Report the application filesystem only. PostgreSQL may have a separate volume.
    try:
        path = Path(settings.reports_dir)
        free = shutil.disk_usage(path if path.is_dir() else ".").free // 2**20
    except OSError:
        free = None
    return {"free_mib": free, "paused": free is None or free * 2**20 < settings.storage_minimum_free_bytes}


def status():
    return {**_last, **disk_status()}


def expired_public():
    return (
        select(NewsArticle.provenance["source_policy"]["identity"].as_string())
        .where(
            NewsArticle.user_id.is_(None),
            NewsArticle.visibility == "public",
            NewsArticle.provenance["retention_state"].as_string().is_distinct_from("retired"),
            NewsArticle.provenance["source_policy"]["identity"].as_string().is_not(None),
            policy_expired(),
        )
        .order_by(NewsArticle.fetched_at, NewsArticle.id)
        .limit(1)
    )


async def sweep(*, sessions=async_session):
    """Separate commits so a source policy error cannot block quote expiry."""
    async with sessions.begin() as session:
        await session.execute(text("SET LOCAL statement_timeout = '10s'"))
        removed = await prune_quotes(session)
        remaining = await session.scalar(
            select(func.count()).select_from(expired_quotes().limit(QUOTE_BATCH).subquery())
        )
        now = await session.scalar(select(func.clock_timestamp()))
        size = await session.scalar(select(func.pg_database_size(func.current_database())))
    _last.update(
        checked_at=now.isoformat(),
        removed_quotes=removed,
        expired_quotes=remaining,
        database_mib=size // 2**20,
        public_state="check pending",
    )
    async with sessions.begin() as session:
        await session.execute(text("SET LOCAL statement_timeout = '10s'"))
        await session.execute(text("SET LOCAL lock_timeout = '1s'"))
        identity = await session.scalar(expired_public())
        if identity is None:
            state = "current"
        elif not settings.expire_public_news:
            state = "expired public text awaiting review"
        else:
            args = dict(identity=identity, owner_user_id=None, as_of=now, now=now)
            preview, _, _ = await cleanup_plan(session, **args)
            await remove_expired_content(session, **args, expected_plan=preview["plan_sha256"])
            state = "backlog" if await session.scalar(expired_public()) else "current"
    _last["public_state"] = state
    return status()
