"""Atomically queue immutable evidence. Facts commit before inference or delivery."""

from sqlalchemy.dialects.postgresql import insert

from src.events.models import EventWork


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
