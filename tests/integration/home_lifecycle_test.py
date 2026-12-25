"""Destructive cases run only on a transaction on the marked test database."""

import uuid

from sqlalchemy import func, text, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from src.db.models import User
from src.operations import lifecycle
from src.news.quotes import QUOTE_BATCH, EXPIRY_INTERVAL
from src.news.source_models import MarketQuote
from tests.integration.news_cleanup_test import seed


def pool(session):
    return async_sessionmaker(session.bind, expire_on_commit=False, join_transaction_mode="create_savepoint")


async def test_full_quote_day_bound_and_restart(db_session, monkeypatch):
    monkeypatch.setattr(lifecycle, "_last", {})
    user = User(username=uuid.uuid4().hex, password_hash="invalid")
    db_session.add(user)
    await db_session.flush()
    await db_session.execute(
        text("""
        INSERT INTO market_quotes (id,user_id,symbol,received_at,observation)
        SELECT gen_random_uuid(),:owner,'NVDA',now() - CASE WHEN n<=115200 THEN interval '31 days'
            ELSE interval '1 minute' END,'{}' FROM generate_series(1,115201) AS n
    """),
        {"owner": user.id},
    )
    assert QUOTE_BATCH * 86400 // EXPIRY_INTERVAL > 115200
    removed = 0
    for _ in range(58):
        report = await lifecycle.sweep(sessions=pool(db_session))
        assert report["removed_quotes"] <= QUOTE_BATCH
        removed += report["removed_quotes"]
        assert report["expired_quotes"] == min(QUOTE_BATCH, 115200 - removed)
        lifecycle._last.clear()
    assert removed == 115200
    assert (
        await db_session.scalar(select(func.count()).select_from(MarketQuote).where(MarketQuote.user_id == user.id))
        == 1
    )


async def test_policy_opt_in_preserves_owner_and_recent_text(db_session, monkeypatch):
    monkeypatch.setattr(lifecycle, "_last", {})
    owner, _, _, articles, _ = await seed(db_session)
    expired, recent, private = articles
    private.user_id = owner
    private.visibility = "private"
    await db_session.flush()
    monkeypatch.setattr(lifecycle.settings, "expire_public_news", False)
    summary = await lifecycle.sweep(sessions=pool(db_session))
    assert "review" in summary["public_state"]
    await db_session.refresh(expired)
    assert expired.summary
    monkeypatch.setattr(lifecycle.settings, "expire_public_news", True)
    result = await lifecycle.sweep(sessions=pool(db_session))
    assert result["public_state"] == "current"
    for row in articles:
        await db_session.refresh(row)
    assert expired.provenance["retention_state"] == "retired"
    assert recent.summary == "second version"
    assert private.summary == "second version"
    monkeypatch.setattr(lifecycle.shutil, "disk_usage", lambda _: (_ for _ in ()).throw(OSError()))
    assert lifecycle.status()["paused"]
