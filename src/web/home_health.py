"""Read-only, household-wide status without user, portfolio or source identifiers."""

from sqlalchemy import func, select

from src.news.collection import SERVICE
from src.operations.models import JobLease
from src.operations.heartbeat import NAME, GRACE_SECONDS, INTERVAL_SECONDS


async def home_health(session, model_available: bool) -> dict:
    # Use the same clock as scheduling. Report the last successful public poll,
    # including HTTP 304. Publication times are not indicators of collector health.
    now, heartbeat, feed, deadline = (
        await session.execute(
            select(
                func.clock_timestamp(),
                func.max(JobLease.last_success).filter(JobLease.name == NAME),
                func.max(JobLease.last_success).filter(JobLease.user_id == SERVICE, JobLease.name.startswith("news:")),
                func.min(JobLease.next_due).filter(JobLease.user_id == SERVICE, JobLease.name.startswith("news:")),
            )
        )
    ).one()
    degraded = (
        not model_available
        or heartbeat is None
        or not 0 <= (now - heartbeat).total_seconds() <= INTERVAL_SECONDS + GRACE_SECONDS
        or feed is None
        or feed > now
        or deadline is None
        or (now - deadline).total_seconds() > GRACE_SECONDS
    )
    return {
        "last_heartbeat": heartbeat.isoformat() if heartbeat else None,
        "feed_age_seconds": int((now - feed).total_seconds()) if feed and feed <= now else None,
        "model_available": model_available,
        "degraded": degraded,
    }
