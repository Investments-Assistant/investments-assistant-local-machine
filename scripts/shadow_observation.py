"""Disposable public probe or a separately selected read-only local campaign. No execution worker."""

import os
import sys
import json
import asyncio
from pathlib import Path
import argparse
from datetime import UTC, datetime, timedelta
import tempfile
from contextlib import chdir
from unittest.mock import patch

from sqlalchemy import select
from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT = ROOT / ".qa/shadow.json"
sys.path.insert(0, str(ROOT))


def isolated_environment():
    """Never use the developer DATABASE_URL, broker settings, service credentials or private .env."""
    db = os.environ.get("TEST_DATABASE_URL", "")
    marker = os.environ.get("TEST_DATABASE_DISPOSABLE_TOKEN", "")
    if not db or not marker:
        raise RuntimeError("Run via scripts/local_check.sh shadow")
    url = make_url(db)
    if url.host != "127.0.0.1" or url.database != "test_goal" or url.query or url.drivername != "postgresql+asyncpg":
        raise RuntimeError("Expected the local test_goal container")
    return dict(TEST_DATABASE_URL=db, DATABASE_URL=db, TEST_DATABASE_DISPOSABLE_TOKEN=marker, OFFLINE="true")


def frozen_profile():
    from src.news.catalog import FED, TECHDIRT, catalog
    from src.events.resolve import REGISTRY
    from src.execution.event_strategy import VERSION

    feeds = {feed.name: feed for feed in catalog() if feed.url in (FED, TECHDIRT)}
    if len(feeds) != 2 or any(feed.issuer or feed.policy().content_scope != "headline" for feed in feeds.values()):
        raise RuntimeError("Public source profile changed")
    return dict(
        policies={name: feed.policy().fingerprint for name, feed in feeds.items()},
        symbols=sorted(item.symbol for item in REGISTRY.values()),
        strategy=VERSION,
        model="factual-only",
    )


async def observe(profile):
    from src import config
    from src.db.models import User, NewsRevision
    from src.db.database import async_session
    from src.events.models import Finding, EventWork
    from src.events.pipeline import publish_due
    from src.news.collection import poll_due, setup_sources, source_status
    from src.events.discord_models import DiscordDelivery
    from src.execution.event_models import EventDecision

    async with async_session.begin() as session:
        if await session.scalar(select(User.id).limit(1)) or await session.scalar(select(NewsRevision.id).limit(1)):
            raise RuntimeError("Shadow capture requires an empty fixture")
        user = User(
            username="shadow",
            password_hash="!",
            trading_mode="recommend",
            preferences={"monitoring_enabled": True, "event_discovery": True},
        )
        session.add(user)
        await session.flush()
        await setup_sources(session, user.id, True)
        settings = config.settings
        if settings.iex_owner_user_id or settings.news_source_policies or settings.issuer_feeds or settings.sec_issuers:
            raise RuntimeError("Only built-in public feeds are allowed")
    settings.offline = False
    try:
        async with async_session() as session:
            before = await source_status(session, user.id)
            if {s["name"] for s in before["sources"] if s["enabled"]} != set(profile["policies"]):
                raise RuntimeError("Unexpected egress permission")
        await poll_due()
        async with async_session() as session:
            status = await source_status(session, user.id)
            sources = [s for s in status["sources"] if s["enabled"]]
            if {s["name"] for s in sources} != set(profile["policies"]) or any(
                s["status"] != "working" or s["requests_today"] != 1 for s in sources
            ):
                raise RuntimeError(f"Public capture incomplete {sources}")
    finally:
        settings.offline = True
    while await publish_due():
        pass
    async with async_session() as session:
        for model in (DiscordDelivery, EventDecision):
            if await session.scalar(select(model.id).limit(1)):
                raise RuntimeError("Unexpected delivery or decision")
        rows = await session.execute(
            select(NewsRevision, EventWork, Finding)
            .join(EventWork, EventWork.revision_id == NewsRevision.id)
            .outerjoin(Finding, Finding.revision_id == NewsRevision.id)
            .order_by(NewsRevision.available_at, NewsRevision.id)
        )
        records = []
        for revision, work, finding in rows:
            e = revision.evidence
            if (
                work.owner
                or work.official
                or work.manual
                or e.get("summary")
                or e.get("content")
                or e["provenance"]["source_policy"]["sha256"] != profile["policies"][e["source"]]
            ):
                raise RuntimeError("Unexpected projection")
            records.append(
                dict(
                    revision_id=revision.id,
                    article_id=revision.article_id,
                    headline=e["title"],
                    url=e["url"],
                    source=e["source"],
                    published_at=e.get("published_at"),
                    received_at=revision.available_at.isoformat(),
                    state=work.state,
                    verification=work.verification,
                    event_id=work.event_id,
                    alert_id=finding.alert_id if finding else None,
                )
            )
    if not records or len(records) != sum(s["fetched"] for s in sources):
        raise RuntimeError("Incomplete revision trace")
    return dict(profile=profile, sources=sources, records=records)


def replay(snapshot):
    """Use recorded availability, never publication as an earlier opportunity."""
    from src.execution.policy import digest
    from src.research.event_replay import timestamp, replay_events
    from src.execution.event_strategy import Limits

    profile = snapshot["profile"]
    records = snapshot["records"]
    now = datetime.now(UTC)
    for record in records:
        if not now - timedelta(days=30) < timestamp(record["received_at"]) <= now:
            raise RuntimeError("Expired snapshot or clock regression")
    # These pure arithmetic inputs create no mandate. No quotes, inference, fills or valuation are assumed.
    limits = Limits(
        environment="simulator",
        approved=True,
        symbols=profile["symbols"],
        capital="100",
        max_order="100",
        max_position="100",
        daily_loss="1",
        drawdown="1",
        expires_at=timestamp(records[-1]["received_at"]) + timedelta(days=1),
    )
    alerts = {}
    abstentions = 0
    # Keep production outcomes out of the replay inputs.
    fields = ("revision_id", "headline", "url", "source", "published_at", "received_at")
    revisions = [{key: record[key] for key in fields} for record in records if record["state"] != "invalid_time"]
    for symbol in profile["symbols"]:
        result = replay_events(symbol=symbol, limits=limits, revisions=revisions, quotes=[], model=profile["model"])
        if result["orders"] or result["fills"]:
            raise RuntimeError("Unexpected simulated order")
        alerts.update({item["revision"]: (item["event"], item["verification"]) for item in result["alerts"]})
        abstentions += result["metrics"]["abstentions"]
    expected = {r["revision_id"]: (r["event_id"], r["verification"]) for r in records if r["alert_id"]}
    if expected != alerts:
        raise RuntimeError("Offline alerts diverged from production")
    return dict(
        records=len(records),
        alerts=len(alerts),
        abstentions=abstentions,
        orders=0,
        fills=0,
        quote_sessions=0,
        service_cost_eur=0,
        verdict="INSUFFICIENT EVIDENCE",
        sha256=digest(snapshot),
    )


async def run(replay_only):
    from src.config import settings
    from src.db.database import engine, async_session
    from src.execution.broker_submission import BrokerSubmissionJournal

    def audit(event, args):
        if settings.offline and event in {"socket.connect", "socket.getaddrinfo"}:
            host = args[1][0] if event == "socket.connect" else args[0]
            if host not in ("127.0.0.1", "::1"):
                raise OSError("Offline shadow replay")

    sys.addaudithook(audit)
    try:
        await BrokerSubmissionJournal(async_session)._fixture()
        profile = frozen_profile()
        if not replay_only:
            if SNAPSHOT.exists() and datetime.now(UTC).timestamp() - SNAPSHOT.stat().st_mtime < 600:
                raise RuntimeError("Recent public snapshot available. Use shadow --replay")
            snapshot = await observe(profile)
            result = replay(snapshot)
            with tempfile.NamedTemporaryFile(mode="w", dir=SNAPSHOT.parent, delete=False) as file:
                json.dump(dict(snapshot=snapshot, result=result), file, indent=2)
            os.replace(file.name, SNAPSHOT)
        saved = json.loads(SNAPSHOT.read_text())
        if saved["snapshot"]["profile"] != profile or replay(saved["snapshot"]) != saved["result"]:
            raise RuntimeError("Scope, input or result changed")
        print(
            json.dumps(
                dict(**saved["result"], sources=saved["snapshot"]["sources"], offline_replay="matched"), indent=2
            )
        )
    finally:
        await engine.dispose()


async def campaign(args):
    """Local only. Never collect news, request a quote or connect to a gateway here."""
    from hashlib import file_digest

    from sqlalchemy import text

    from src.config import settings
    from src.research import forward
    from src.db.models import User
    from src.db.database import engine, async_session
    from src.news.catalog import catalog
    from src.research.shadow import owner_inputs
    from src.execution.policy import PolicyDenied, digest
    from src.news.source_models import SourceConsent

    path = args.campaign
    now = datetime.now(UTC)
    if args.phase == "report":
        return forward.report(forward.read(path, now=now))
    if args.phase == "review":
        forward.review(path, now=now)
        return forward.report(forward.read(path, now=now))
    if not args.owner:
        raise ValueError("An owner ID is required for a same-day campaign")
    if args.phase == "start":
        if not args.symbol or not args.minimum_eligible or not args.min_quotes:
            raise ValueError("Freeze symbol and both sample minima before starting")
        symbol, minimum, quotes = args.symbol, args.minimum_eligible, args.min_quotes
    else:
        if args.symbol or args.minimum_eligible is not None or args.min_quotes is not None:
            raise ValueError("Recording reuses the frozen plan")
        initial = forward.read(path, now=now)["plan"]
        symbol, minimum, quotes = initial["symbol"], initial["minimum_eligible"], initial["min_quotes"]
    with Path(settings.llm_model_path).open("rb") as file:
        model = file_digest(file, "sha256").hexdigest()
    policies = []
    for feed in catalog():
        try:
            policies.append(digest([feed.identity, feed.policy().fingerprint]))
        except PolicyDenied:
            continue
    plan = forward.profile(
        owner=args.owner,
        symbol=symbol,
        minimum_eligible=minimum,
        min_quotes=quotes,
        model_hash=model,
        policies=policies,
        observed=settings.environment == "production" and not os.environ.get("TEST_DATABASE_DISPOSABLE_TOKEN"),
    )
    try:
        async with async_session.begin() as session:
            await session.execute(text("SET TRANSACTION READ ONLY"))
            user = await session.get(User, args.owner)
            consent = await session.get(SourceConsent, args.owner)
            if not (
                user
                and user.is_active
                and user.preferences.get("monitoring_enabled") is True
                and consent
                and consent.enabled
            ):
                raise ValueError("Owner consent and active monitoring required")
            if args.phase == "record":
                inputs = await owner_inputs(
                    session,
                    args.owner,
                    symbol,
                    now.replace(hour=0, minute=0, second=0, microsecond=0),
                    now,
                    public_only=True,
                )
    finally:
        await engine.dispose()
    if args.phase == "start":
        forward.start(path, plan, now=now)
    else:
        forward.record(path, plan, inputs, now=now)
    return forward.report(forward.read(path, now=now))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--replay", action="store_true", help="Read only the last snapshot. No public connection.")
    parser.add_argument("--campaign", type=Path, help="Local campaign journal. No public connection.")
    parser.add_argument("--phase", choices=["start", "record", "review", "report"])
    parser.add_argument("--owner")
    parser.add_argument("--symbol")
    parser.add_argument("--minimum-eligible", type=int)
    parser.add_argument("--min-quotes", type=int)
    args = parser.parse_args()
    if any(value is not None for key, value in vars(args).items() if key != "replay"):
        if not args.campaign or not args.phase or args.replay:
            parser.error("Use --campaign PATH and --phase without --replay")
        print(json.dumps(asyncio.run(campaign(args)), indent=2))
        raise SystemExit(0)
    if not args.replay and os.environ.get("OFFLINE", "false").lower() not in ("0", "false", "no", "off"):
        parser.error("Use --replay in offline mode")
    with tempfile.TemporaryDirectory() as work, chdir(work), patch.dict(os.environ, isolated_environment(), clear=True):
        asyncio.run(run(args.replay))
