"""Charge before I/O. Worker crashes, restarts and 304s consume the same host budget."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from src.news.http import PublicFetchError
from src.news.source_models import SourceBudget


async def reserve(session, host, limit):
    if not host or not isinstance(limit, int) or not 1 <= limit <= 30000:
        raise PublicFetchError("FREE_LIMIT_UNKNOWN")
    now = await session.scalar(select(func.clock_timestamp()))
    await session.execute(
        insert(SourceBudget).values(host=host, day=now.date(), used=0, next_request=now).on_conflict_do_nothing()
    )
    row = await session.get(SourceBudget, host, with_for_update=True, populate_existing=True)
    now = await session.scalar(select(func.clock_timestamp()))
    if now < row.next_request or row.day > now.date():
        raise PublicFetchError("HOST_COOLDOWN", retry_after=int((row.next_request - now).total_seconds()) + 1)
    if row.day < now.date():
        row.day, row.used = now.date(), 0
    if row.used >= limit:
        midnight = datetime.combine(row.day + timedelta(days=1), datetime.min.time(), tzinfo=UTC)
        raise PublicFetchError("DAILY_BUDGET_EXHAUSTED", retry_after=int((midnight - now).total_seconds()) + 1)
    row.used += 1
    # Even across independent workers we allow at most two SEC starts per second.
    row.next_request = now + timedelta(milliseconds=500 if host == "sec.gov" else 0)


async def cooldown(session, host, seconds, *, payment_required=False):
    if not seconds:
        return
    row = await session.get(SourceBudget, host, with_for_update=True, populate_existing=True)
    if row:
        now = await session.scalar(select(func.clock_timestamp()))
        # A payment challenge invalidates the operator's prior free-access review.
        until = datetime(9999, 1, 1, tzinfo=UTC) if payment_required else now + timedelta(seconds=min(86400, seconds))
        row.next_request = max(row.next_request, until)
