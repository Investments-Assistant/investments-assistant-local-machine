"""Scoped, bounded jobs. Stale schedules fetch fresh evidence instead of replaying orders."""

import asyncio
from datetime import UTC, datetime

from sqlalchemy import or_, cast, func, text, select
from sqlalchemy.dialects.postgresql import JSONB

from src.db.models import User
from src.db.database import async_session
from src.operations.jobs import acquire, complete
from src.operations.alerts import emit
from src.operations.models import JobLease

MAX_MONITORING_BATCH = 100

SCHEDULES = {"market_scan": "scan_enabled", "weekly_report": "report_enabled"}


def enabled(preferences, name):
    """Preserve old consent only until the first independent settings save."""
    if not isinstance(preferences, dict):
        return False
    return preferences.get(SCHEDULES.get(name), preferences.get("monitoring_enabled")) is True


def selection(name):
    prefs = cast(User.preferences, JSONB)
    legacy = prefs.contains({"monitoring_enabled": True})
    key = SCHEDULES.get(name)
    if not key:
        return legacy
    return prefs.contains({key: True}) | (~prefs.bool_op("?")(key) & legacy)


async def monitoring_users(name: str) -> list[str]:
    """Bound eligible due work, so skipped users and recent jobs cannot starve others."""
    if not name or len(name) > 64:
        raise ValueError("Invalid monitoring job name")
    async with asyncio.timeout(10), async_session() as session:
        await session.execute(text("SET LOCAL statement_timeout = '5s'"))
        await session.execute(text("SET LOCAL lock_timeout = '2s'"))
        rows = await session.scalars(
            select(User.id)
            .outerjoin(JobLease, (JobLease.user_id == User.id) & (JobLease.name == name))
            .where(
                User.is_active.is_(True),
                selection(name),
                or_(
                    JobLease.id.is_(None),
                    (JobLease.next_due <= func.clock_timestamp()) & (JobLease.lease_until <= func.clock_timestamp()),
                ),
            )
            .order_by(JobLease.next_due.asc().nullsfirst(), User.id)
            .limit(MAX_MONITORING_BATCH)
        )
        return list(rows)


async def run_scoped(user_id: str, name: str, callback, *, interval_seconds=3600):
    async with asyncio.timeout(10), async_session.begin() as session:
        await session.execute(text("SET LOCAL statement_timeout = '5s'"))
        await session.execute(text("SET LOCAL lock_timeout = '2s'"))
        # Selection can precede dispatch by other users' bounded work. Recheck consent.
        preferences = await session.scalar(select(User.preferences).where(User.id == user_id, User.is_active.is_(True)))
        if not enabled(preferences, name):
            return {"status": "monitoring_disabled"}
        lease = await acquire(session, user_id=user_id, name=name, lease_seconds=180)
    if lease is None:
        return {"status": "leased_or_not_due"}
    failure = None
    try:
        async with asyncio.timeout(120):
            await callback(user_id)
    except asyncio.CancelledError:
        # Leave lease for expiration/recovery; no duplicate dispatch on cancellation.
        raise
    except Exception:
        failure = "JOB_DEPENDENCY_FAILED"
    async with asyncio.timeout(10), async_session.begin() as session:
        await session.execute(text("SET LOCAL statement_timeout = '5s'"))
        await session.execute(text("SET LOCAL lock_timeout = '2s'"))
        await complete(
            session,
            lease_id=lease[0],
            token=lease[1],
            checkpoint={"completed_at": datetime.now(UTC).isoformat(), "execution": "read_only"},
            interval_seconds=interval_seconds,
            failure_code=failure,
        )
        if failure:
            await emit(
                session,
                user_id=user_id,
                rule="job_failure:" + name,
                observed_value="failed",
                threshold="successful completion",
                message="Background monitoring needs attention.",
                evidence_at=datetime.now(UTC),
            )
    return {"status": "failed" if failure else "complete"}


async def preview(session, user_id, prefs, now):
    """Use the actual scheduler triggers and committed leases. Only the display uses Lisbon time."""
    from zoneinfo import ZoneInfo

    from src.scheduler.jobs import settings, scheduler

    leases = {
        row.name: row
        for row in await session.scalars(
            select(JobLease).where(JobLease.user_id == user_id, JobLease.name.in_(SCHEDULES))
        )
    }
    result = {}
    for name, job_id in [("market_scan", "autonomous_scan"), ("weekly_report", "weekly_report")]:
        job = scheduler.get_job(job_id)
        if not enabled(prefs, name) or name == "market_scan" and not settings.autonomous_scans_enabled:
            result[name] = "disabled"
            continue
        next_run = getattr(job, "next_run_time", None)
        if not next_run:
            result[name] = "scheduler inactive"
            continue
        earliest = now
        if lease := leases.get(name):
            earliest = max(now, lease.next_due, lease.lease_until)
        if next_run < earliest:
            next_run = job.trigger.get_next_fire_time(None, earliest)
        result[name] = next_run.astimezone(ZoneInfo("Europe/Lisbon")).isoformat() if next_run else "not scheduled"
    return result
