"""Fresh marked PostgreSQL with independently committing workers. All orders synthetic."""

import uuid
import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, select
import pytest_asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker

from src.db.models import User, DailyPnL
from src.news.quotes import import_quote
from src.web.authority import status
from src.execution.policy import PolicyDenied
from src.operations.models import OperationalAlert
from src.news.source_models import MarketQuote
from src.execution.event_models import EventMandate, EventDecision
from src.execution.event_monitor import monitor_event_positions
from src.execution.event_dispatch import confirm, enqueue, dispatch_pending
from src.execution.event_authority import revoke, approve
from tests.unit.event_strategy_test import spec, quote

pytestmark = pytest.mark.integration


@pytest_asyncio.fixture
async def accounts(integration_engine):
    factory = async_sessionmaker(integration_engine, expire_on_commit=False)
    async with factory.begin() as session:
        users = [
            User(
                username="demo-" + uuid.uuid4().hex,
                password_hash="invalid",
                preferences={"monitoring_enabled": True},
                trading_mode=mode,
            )
            for mode in ("auto", "recommend")
        ]
        session.add_all(users)
        await session.flush()
        for user in users:
            await approve(session, user.id, spec(expires_at=datetime.now(UTC) + timedelta(days=7)))
        ids = [user.id for user in users]
    try:
        yield factory, *ids
    finally:
        async with factory.begin() as session:
            for model in (DailyPnL, OperationalAlert, MarketQuote, EventDecision, EventMandate):
                await session.execute(delete(model).where(model.user_id.in_(ids)))
            await session.execute(delete(User).where(User.id.in_(ids)))


async def issue(factory, user, revision="1", *, exit_order=False, **market):
    async with factory.begin() as session:
        now = datetime.now(UTC)
        return await enqueue(
            session,
            user_id=user,
            revision_id=revision,
            symbol="NVDA",
            outcome="candidate exit" if exit_order else "candidate buy",
            verified=True,
            received_at=now,
            official=True,
            manual=True,
            event_type="earnings",
            published_at=now,
            headline="NVIDIA cuts guidance" if exit_order else "NVIDIA raises guidance",
            quote=quote(now, **market),
        )


async def view(factory, user):
    async with factory.begin() as session:
        return await status(session, user)


async def test_recommend_status_shows_actual_blockers_and_alerts_only(accounts):
    factory, auto, recommend = accounts
    assert (await view(factory, auto))["effective_mode"] == "autonomous_practice"
    manual = await view(factory, recommend)
    assert manual["mode"] == "recommend" and manual["effective_mode"] == "manual_confirmation"
    assert manual["symbol_status"] == {"NVDA": "NO_MATCHING_QUOTE_OR_FX"}
    async with factory.begin() as session:
        await revoke(session, recommend, manual["mandate_id"])
    alerts = await view(factory, recommend)
    assert alerts["effective_mode"] == "alerts_only" and alerts["expires_at"] is None
    assert alerts["symbol_status"] == {"NVDA": "APPROVED_MANDATE_REQUIRED"}


async def test_two_workers_and_owners_auto_entry_exit_and_manual(accounts):
    factory, auto, recommend = accounts
    assert await issue(factory, auto)
    assert await issue(factory, auto) is None
    proposal = await issue(factory, recommend)
    await asyncio.gather(dispatch_pending(sessions=factory), dispatch_pending(sessions=factory))
    ui = await view(factory, auto)
    assert ui["cash"] == "800" and ui["positions"] == {"NVDA": "2"}
    assert ui["orders"][0]["side"] == "buy"
    preview = await view(factory, recommend)
    assert not preview["orders"] and preview["proposal_id"] == proposal
    assert {key: preview["proposal"][key] for key in ("symbol", "quantity", "side", "limit", "fee")} == dict(
        symbol="NVDA", quantity="2", side="buy", limit="100", fee="0"
    )
    with pytest.raises(PolicyDenied, match="NO_CURRENT_PROPOSAL"):
        await confirm(auto, proposal, sessions=factory)
    assert await confirm(recommend, proposal, sessions=factory) == "filled"
    with pytest.raises(PolicyDenied, match="NO_CURRENT_PROPOSAL"):
        await confirm(recommend, proposal, sessions=factory)
    await issue(factory, auto, "2", exit_order=True)
    await dispatch_pending(sessions=factory)
    ui = await view(factory, auto)
    assert ui["cash"] == "999.90" and ui["positions"] == {}
    assert [row["side"] for row in ui["orders"]] == ["sell", "buy"]
    assert (await view(factory, recommend))["positions"] == {"NVDA": "2"}


@pytest.mark.parametrize(
    ("cause", "expected"),
    [
        ("mode", "RECOMMEND"),
        ("disabled", "MONITORING_DISABLED"),
        ("switch_back", "AUTHORITY_CHANGED_OR_CLOCK_REGRESSION"),
        ("halt", "DAILY_HALT"),
        ("revoke", "APPROVED_MANDATE_REQUIRED"),
        ("tamper", "EVIDENCE_OR_MANDATE_CHANGED"),
        ("unknown_fee", "UNKNOWN_OR_EXCESS_COST"),
        ("fee", "UNKNOWN_OR_EXCESS_COST"),
    ],
)
async def test_recheck_at_dispatch(accounts, cause, expected):
    factory, user, other = accounts
    decision = await issue(factory, user, fee=None if cause == "unknown_fee" else "0.01" if cause == "fee" else "0")
    async with factory.begin() as session:
        account = await session.get(User, user)
        if cause in ("mode", "switch_back"):
            account.trading_mode = "recommend"
        elif cause == "disabled":
            account.preferences = {}
        elif cause == "halt":
            session.add(DailyPnL(user_id=user, date=datetime.now(UTC).date().isoformat(), auto_trading_halted=True))
        elif cause == "revoke":
            mandate_id = await session.scalar(select(EventMandate.id).where(EventMandate.user_id == user))
            with pytest.raises(PolicyDenied, match="MANDATE_NOT_OWNED"):
                await revoke(session, other, mandate_id)
            await revoke(session, user, mandate_id)
        elif cause == "tamper":
            (await session.get(EventDecision, decision)).evidence = {}
    if cause == "switch_back":
        async with factory.begin() as session:
            (await session.get(User, user)).trading_mode = "auto"
    await dispatch_pending(sessions=factory)
    view_data = await view(factory, user)
    assert view_data["last_decision"] == expected
    assert not view_data["orders"]
    assert await dispatch_pending(sessions=factory) == []


async def test_competing_orders_on_same_allocation(accounts):
    factory, user, _ = accounts
    await issue(factory, user)
    await issue(factory, user, "2")
    await asyncio.gather(dispatch_pending(sessions=factory), dispatch_pending(sessions=factory))
    assert len((await view(factory, user))["orders"]) == 1


async def test_proposal_superseded_or_withheld(accounts):
    factory, _, user = accounts
    old = await issue(factory, user)
    assert await dispatch_pending(sessions=factory) == ["proposal"]
    await issue(factory, user, "2", fee=None)
    assert await dispatch_pending(sessions=factory) == ["abstain"]
    assert await confirm(user, old, sessions=factory) == "abstain"
    result = await view(factory, user)
    assert not result["proposal_id"] and not result["proposal"] and not result["orders"]


async def test_timer_uses_only_allocated_long_shares(accounts):
    from src.execution.event_dispatch import time_exits

    factory, user, _ = accounts
    decision = await issue(factory, user)
    await dispatch_pending(sessions=factory)
    async with factory.begin() as session:
        old = await session.get(EventDecision, decision)
        (await session.get(EventMandate, old.mandate_id)).created_at -= timedelta(days=7)
    await time_exits(sessions=factory)
    assert not await dispatch_pending(sessions=factory)
    async with factory.begin() as session:
        old = await session.get(EventDecision, decision)
        old.decided_at -= timedelta(days=6)
    await time_exits(sessions=factory)
    assert not await dispatch_pending(sessions=factory)
    async with factory.begin() as session:
        await import_quote(
            session, user, dict(symbol="NVDA", bid="99", ask="99.10", reference="100", bid_size=10, ask_size=10)
        )
    await time_exits(sessions=factory)
    await time_exits(sessions=factory)
    assert await dispatch_pending(sessions=factory) == ["filled"]
    result = await view(factory, user)
    assert result["positions"] == {} and result["cash"] == "998"


@pytest.mark.parametrize(
    "change,reason",
    [
        ("inactive", "PRINCIPAL_INACTIVE"),
        ("mandate", "MANDATE_CHANGED_AFTER_APPROVAL"),
        ("expiry", "MANDATE_EXPIRED"),
        ("loss", "MARKED_LOSS_LIMIT"),
        ("symbol", "NOT_ALLOWLISTED"),
        ("forged_timer", "EXIT_NOT_DUE"),
    ],
)
async def test_dispatch_denies_stale_or_altered_authority(accounts, change, reason):
    from src.execution.policy import digest
    from src.execution.mandates import immutable_details

    factory, user, _ = accounts
    key = await issue(factory, user)
    async with factory.begin() as session:
        row = await session.get(EventDecision, key)
        mandate = await session.get(EventMandate, row.mandate_id)
        if change == "inactive":
            (await session.get(User, user)).is_active = False
        elif change == "mandate":
            mandate.specification = dict(mandate.specification, max_order="400")
        elif change == "expiry":
            mandate.specification = dict(
                mandate.specification, expires_at=(datetime.now(UTC) - timedelta(seconds=1)).isoformat()
            )
            mandate.details_hash = digest(immutable_details(mandate))
            mandate.approval = dict(mandate.approval, details_hash=mandate.details_hash)
        elif change == "loss":
            mandate.risk = {"halt": "MARKED_LOSS_LIMIT"}
        elif change == "symbol":
            row.symbol = "AMD"
            row.evidence = dict(row.evidence, symbol=row.symbol)
            row.evidence_hash = digest(row.evidence)
        elif change == "forged_timer":
            row.evidence = dict(row.evidence, timer="absent", outcome="candidate exit")
            row.evidence_hash = digest(row.evidence)
    assert await dispatch_pending(sessions=factory) == ["abstain"]
    async with factory() as session:
        row = await session.get(EventDecision, key)
        assert row.reason == reason and not row.order and not row.intent_id
    assert await dispatch_pending(sessions=factory) == []


async def test_no_replacement_with_active_or_unreconciled_mandate(accounts):
    factory, user, _ = accounts
    now = datetime.now(UTC)
    pending_id = await issue(factory, user)
    async with factory.begin() as session:
        for days in [-1, 31]:
            with pytest.raises(PolicyDenied, match="MANDATE_REVIEW_WINDOW"):
                await approve(session, user, spec(expires_at=now + timedelta(days=days)))
        valid = spec(expires_at=now + timedelta(days=1))
        with pytest.raises(PolicyDenied, match="REVOKE_BEFORE_REPLACING"):
            await approve(session, user, valid)
        row = await session.get(EventDecision, pending_id)
        row.status = "uncertain"
        await revoke(session, user, row.mandate_id)
        with pytest.raises(PolicyDenied, match="RECONCILIATION_REQUIRED"):
            await approve(session, user, valid)


async def test_changed_economics_need_new_proposal(accounts):
    from src.execution.policy import digest

    factory, _, user = accounts
    key = await issue(factory, user)
    assert await dispatch_pending(sessions=factory) == ["proposal"]
    async with factory.begin() as session:
        row = await session.get(EventDecision, key)
        row.evidence = dict(row.evidence, quote=dict(row.evidence["quote"], ask="100.01"))
        row.evidence_hash = digest(row.evidence)
    assert await confirm(user, key, sessions=factory) == "abstain"
    result = await view(factory, user)
    assert result["last_decision"] == "PROPOSAL_CHANGED_OR_EXPIRED"
    assert not result["orders"] and not result["proposal_id"]


async def test_browser_api_requires_explicit_owner_confirmation_and_fences_retries(accounts, monkeypatch):
    import httpx
    from fastapi import FastAPI
    from cryptography.fernet import Fernet

    from src.db import database
    from src.web import auth, monitor, authority
    from src.execution import event_dispatch
    from tests.integration.sessions_test import production

    factory, other, owner = accounts
    cfg = production()
    cfg.broker_credentials_key = Fernet.generate_key().decode()
    monkeypatch.setattr(auth.config, "settings", cfg)
    for module in (database, monitor, authority):
        monkeypatch.setattr(module, "async_session", factory)
    # Bind confirmation to the marked database, including the actual decision and ledger.
    monkeypatch.setattr(event_dispatch, "confirm", lambda user, key: confirm(user, key, sessions=factory))
    async with factory() as session:
        users = [await session.get(User, user) for user in (other, owner)]
        cookies = [auth.create_session(user.username, user.id) for user in users]
    key = await issue(factory, owner)
    assert await dispatch_pending(sessions=factory) == ["proposal"]
    async with factory.begin() as session:
        await import_quote(
            session, owner, dict(symbol="NVDA", bid="98", ask="98.10", reference="100", bid_size=10, ask_size=10)
        )
    app = FastAPI()
    app.include_router(authority.router)
    app.include_router(monitor.router)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://fixture") as client:
        path = "/api/authority/confirm"
        body = {"decision_id": key, "confirmed": True}
        shadow = "/api/authority/shadow?symbol=NVDA"
        assert (await client.get(shadow)).status_code in {401, 403}
        assert (await client.post(path, json=body)).status_code in {401, 403}
        client.cookies.set("ia_session", cookies[0])
        assert (await client.get(shadow)).json()["observations"] == 0
        assert (await client.post(path, json=body)).status_code == 403
        client.cookies.set("ia_csrf", "test-csrf")
        client.headers["X-CSRF-Token"] = "test-csrf"
        assert (await client.post(path, json=body)).status_code == 409
        mandate = (await view(factory, owner))["mandate_id"]
        assert (await client.post("/api/authority/revoke", json={"mandate_id": mandate})).status_code == 409
        assert (await client.post("/api/authority/cancel", json={"order_id": key})).status_code == 409

        client.cookies.set("ia_session", cookies[1])
        comparison = (await client.get(shadow)).json()
        assert comparison["hypothetical"] and comparison["observations"] == 1
        assert "carry" not in comparison and "input_sha256" not in comparison
        assert not (await view(factory, owner))["orders"]
        assert (await client.post(path, json=body | {"confirmed": 1})).status_code == 422
        assert (await client.post(path, json=body | {"confirmed": False})).status_code == 409
        assert not (await view(factory, owner))["orders"]
        assert (await client.post(path, json=body)).json() == {"status": "filled"}
        assert (await client.post(path, json=body)).status_code == 409
        assert len((await view(factory, owner))["orders"]) == 1
        assert not (await view(factory, other))["orders"]
        params = spec(expires_at=datetime.now(UTC) + timedelta(days=2)).model_dump(mode="json")
        assert (await client.post("/api/authority/approve", json=params)).status_code == 409

        hook = "/api/monitor/discord"
        for payload in ({"url": "https://example.invalid/secret"}, {"test": True}, {"key": "secret"}):
            rejected = await client.post(hook, json=payload)
            assert rejected.status_code == 422 and "secret" not in rejected.text
        url = "https://discord.com/api/webhooks/123456789012345678/" + "SYNTHETIC_" * 5
        for payload in ({"url": url}, {"test": True}, {"url": None}):
            assert (await client.post(hook, json=payload)).json() == {"saved": True}


async def test_holdings_monitored_between_events_and_recovery(accounts):
    factory, user, other = accounts
    await issue(factory, user)
    assert await dispatch_pending(sessions=factory) == ["filled"]
    initial = await view(factory, user)
    data = dict(symbol="NVDA", bid="98", ask="98.10", reference="100", bid_size=10, ask_size=10)
    async with factory.begin() as session:
        await import_quote(session, user, dict(data, observed_at=datetime.now(UTC) - timedelta(minutes=5)))
        await import_quote(session, other, data)
    await monitor_event_positions(sessions=factory)
    stale = await view(factory, user)
    assert stale["risk"]["warning"] == "STALE_QUOTE" and stale["risk"]["at"] == initial["risk"]["at"]
    assert stale["symbol_status"] == {"NVDA": "STALE_QUOTE"}
    async with factory.begin() as session:
        await import_quote(session, user, data)
    await monitor_event_positions(sessions=factory)
    recovered = await view(factory, user)
    assert recovered["risk"]["warning"] is None and recovered["risk"]["equity"] == "996"
    async with factory.begin() as session:
        await import_quote(session, user, dict(data, bid="45", ask="45.10"))
    await monitor_event_positions(sessions=factory)
    state = await view(factory, user)
    assert state["risk"]["equity"] == "890" and state["reason"] == "MARKED_LOSS_LIMIT"
    async with factory.begin() as session:
        await import_quote(session, user, data)
        alert = await session.scalar(select(OperationalAlert).where(OperationalAlert.rule == "event_marked_loss_limit"))
        assert alert.user_id == user and alert.severity == "critical"
    await monitor_event_positions(sessions=factory)
    assert (await view(factory, user))["risk"]["halt"] == "MARKED_LOSS_LIMIT"
    assert not (await view(factory, other))["risk"]
    await issue(factory, user, "later", exit_order=True)
    assert await dispatch_pending(sessions=factory) == ["abstain"]


async def test_expiry_warns_and_prior_holdings_remain_owner_visible(accounts):
    from src.execution.policy import digest
    from src.execution.mandates import immutable_details

    factory, user, other = accounts
    await issue(factory, user)
    assert await dispatch_pending(sessions=factory) == ["filled"]
    key = (await view(factory, user))["mandate_id"]
    for hours, warning in [(12, "MANDATE_EXPIRING"), (-1, "EXPIRED_WITH_HOLDINGS")]:
        async with factory.begin() as session:
            row = await session.get(EventMandate, key)
            row.specification = dict(
                row.specification, expires_at=(datetime.now(UTC) + timedelta(hours=hours)).isoformat()
            )
            row.details_hash = digest(immutable_details(row))
            row.approval = dict(row.approval, details_hash=row.details_hash)
        await monitor_event_positions(sessions=factory)
        assert warning in (await view(factory, user))["risk"]["warning"]
    assert (await view(factory, user))["reason"] == "MANDATE_EXPIRED"
    async with factory.begin() as session:
        await revoke(session, user, key)
        valid = spec(expires_at=datetime.now(UTC) + timedelta(days=2))
        with pytest.raises(PolicyDenied, match="STRATEGY_REVIEW_REQUIRED"):
            await approve(session, user, valid.model_copy(update={"version": "guidance-v1"}))
        await approve(session, user, valid)
    state = await view(factory, user)
    assert not state["positions"]
    assert state["unresolved_holdings"] == [
        dict(mandate_id=key, status="revoked", environment="simulator", positions={"NVDA": "2"})
    ]
    assert not (await view(factory, other))["unresolved_holdings"]


async def test_local_campaign_needs_consent_and_matching_model(accounts, monkeypatch, tmp_path, force_development_env):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from src.db import database
    from scripts import shadow_observation
    from src.news import catalog
    from src.research import forward
    from src.news.source_models import SourceConsent

    factory, owner, _ = accounts
    monkeypatch.setattr(database, "async_session", factory)
    monkeypatch.setattr(database, "engine", SimpleNamespace(dispose=AsyncMock()))
    feed = SimpleNamespace(identity="rss:fixture", policy=lambda: SimpleNamespace(fingerprint="b" * 64))
    monkeypatch.setattr(catalog, "catalog", lambda: [feed])
    clock = datetime(2026, 1, 1, tzinfo=UTC)
    monkeypatch.setattr(shadow_observation, "datetime", SimpleNamespace(now=lambda zone: clock))
    model = tmp_path / "fake.gguf"
    model.write_bytes(b"fixture")
    force_development_env.llm_model_path = str(model)
    path = tmp_path / "observations.jsonl"
    args = SimpleNamespace(campaign=path, phase="start", owner=owner, symbol="NVDA", minimum_eligible=5, min_quotes=3)
    with pytest.raises(ValueError, match="consent"):
        await shadow_observation.campaign(args)
    assert not path.exists()
    async with factory.begin() as session:
        session.add(SourceConsent(user_id=owner, enabled=True))
    assert (await shadow_observation.campaign(args))["scheduled"] == 0
    args.phase, args.symbol, args.minimum_eligible, args.min_quotes = "record", None, None, None
    clock = forward.schedule(clock)[0][1]
    result = await shadow_observation.campaign(args)
    assert result["scheduled"] == 1 and result["forward"]["sessions"] == 0
    model.write_bytes(b"changed")
    with pytest.raises(ValueError, match="Frozen plan"):
        await shadow_observation.campaign(args)
    args.phase = "report"
    assert (await shadow_observation.campaign(args)) == result
