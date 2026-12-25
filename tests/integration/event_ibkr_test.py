"""Marked PostgreSQL and an in-memory TWS double. No network or broker account."""

import json
from types import SimpleNamespace as Record
import asyncio
from datetime import UTC, datetime, timedelta
from contextlib import asynccontextmanager

import pytest
from sqlalchemy import delete, select
import pytest_asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker

from src.db.models import User, DailyPnL, NewsArticle, NewsRevision, BrokerAccount
from src.execution import event_ibkr as gateway
from src.news.policy import SourcePolicy
from src.events.models import Finding, EventWork
from src.web.authority import status
from src.news.ingestion import ingest_articles
from src.execution.policy import PolicyDenied
from src.operations.models import OperationalAlert
from src.tools.broker_accounts import encrypt_config
from tests.news_policy_fixture import news_policy_fixture
from src.execution.event_models import EventMandate, EventDecision
from src.execution.event_dispatch import enqueue, dispatch_pending
from tests.unit.event_broker_test import fill, trade, grant_values, broker_config
from src.execution.event_authority import Grant, revoke, approve
from tests.unit.event_strategy_test import spec
from src.execution.broker_submission import BrokerSubmissionJournal
from src.execution.broker_submission_models import BrokerSubmissionEvent, BrokerSubmissionIntent
from tests.integration.broker_observations_test import seed, fixture_key  # noqa: F401

pytestmark = pytest.mark.integration


class FakeTWS:
    def __init__(self):
        self.client = Record(getReqId=lambda: 3)
        self.sent = []
        self.cancelled = []
        self.account = "DU0000"
        self.positions = []
        self.cash = "1000"
        self.opens = []
        self.fills = []
        self.completed = []
        self.delay = False

    def isConnected(self):
        return True

    def managedAccounts(self):
        return [self.account]

    def openTrades(self):
        return self.opens

    async def accountSummaryAsync(self, actual):
        assert actual == self.account
        return [Record(value=self.cash, currency="USD", tag=key) for key in ("CashBalance", "SettledCash")]

    async def reqPositionsAsync(self):
        return self.positions

    async def reqAllOpenOrdersAsync(self):
        return self.opens

    async def reqCompletedOrdersAsync(self, _api):
        return self.completed

    async def reqExecutionsAsync(self, filter_):
        assert filter_.acctCode == self.account
        return self.fills

    async def reqContractDetailsAsync(self, contract):
        contract.primaryExchange = "NASDAQ"
        self.contract = contract
        return [Record(contract=contract, minTick=0.01, minSize=1)]

    def reqMktData(self, contract, _ticks, *, snapshot, regulatorySnapshot):
        assert contract == self.contract and not snapshot and not regulatorySnapshot
        stream = Record(halted=0, bid=99.95, ask=100, bidSize=10, askSize=10, close=100)
        event = asyncio.get_running_loop().create_future()
        stream.updateEvent = event
        asyncio.get_running_loop().call_soon(setattr, stream, "marketDataType", 3 if self.delay else 1)
        asyncio.get_running_loop().call_soon(event.set_result, None)
        return stream

    def cancelMktData(self, contract):
        assert contract == self.contract

    def placeOrder(self, contract, ticket):
        self.sent.append(ticket)
        raise ConnectionError("Synthetic lost acknowledgment")

    def cancelOrder(self, ticket):
        self.cancelled.append(ticket)


@pytest_asyncio.fixture
async def sandbox(integration_engine, force_development_env, monkeypatch, tmp_path):
    factory = async_sessionmaker(integration_engine, expire_on_commit=False)
    await BrokerSubmissionJournal(factory)._fixture()
    sdk = FakeTWS()
    force_development_env.news_source_policies = {"rss:fixture": news_policy_fixture()}
    async with factory.begin() as session:
        user, account = await seed(session)
        user.trading_mode = "auto"
        user.preferences = {"monitoring_enabled": True}
        grant = Grant(
            **grant_values(user_id=user.id, account_id=account.id, expires_at=datetime.now(UTC) + timedelta(days=7))
        )
        account.config_encrypted = encrypt_config(broker_config(grant))
        path = tmp_path / "fixture.json"
        path.write_text(grant.model_dump_json())
        force_development_env.event_broker_grants_file = str(path)
        force_development_env.ibkr_enabled = True
        force_development_env.live_trading_enabled = False
        mandate = await approve(
            session,
            user.id,
            spec(account_id=account.id, environment="paper", expires_at=datetime.now(UTC) + timedelta(days=7)),
        )

    @asynccontextmanager
    async def fake_gateway(config, approval):
        yield gateway._Gateway(sdk, config, approval)

    monkeypatch.setattr(gateway, "open_gateway", fake_gateway)
    monkeypatch.setattr(gateway, "_regular", lambda now: True)
    try:
        yield factory, user.id, mandate, sdk, path
    finally:
        async with factory.begin() as session:
            articles = select(NewsArticle.id).where(
                NewsArticle.url.startswith("https://fixture.invalid/" + user.id + "/")
            )
            await session.execute(delete(EventWork).where(EventWork.article_id.in_(articles)))
            await session.execute(delete(NewsRevision).where(NewsRevision.article_id.in_(articles)))
            await session.execute(delete(NewsArticle).where(NewsArticle.id.in_(articles)))
            await session.execute(delete(Finding).where(Finding.user_id == user.id))
            await session.execute(delete(OperationalAlert).where(OperationalAlert.user_id == user.id))
            await session.execute(delete(DailyPnL).where(DailyPnL.user_id == user.id))
            await session.execute(delete(EventDecision).where(EventDecision.user_id == user.id))
            await session.execute(delete(EventMandate).where(EventMandate.user_id == user.id))
            ids = select(BrokerSubmissionIntent.id).where(BrokerSubmissionIntent.user_id == user.id)
            await session.execute(delete(BrokerSubmissionEvent).where(BrokerSubmissionEvent.intent_id.in_(ids)))
            await session.execute(delete(BrokerSubmissionIntent).where(BrokerSubmissionIntent.user_id == user.id))
            await session.execute(delete(BrokerAccount).where(BrokerAccount.id == account.id))
            await session.execute(delete(User).where(User.id == user.id))


async def test_paper_status_shows_earlier_grant_expiry(sandbox):
    factory, user, _, sdk, path = sandbox
    grant = Grant.model_validate_json(path.read_bytes())
    async with factory.begin() as session:
        state = await status(session, user, account_id="another-account")
    assert state["effective_mode"] == "paper"
    assert datetime.fromisoformat(state["expires_at"]) == grant.expires_at
    assert grant.expires_at < datetime.fromisoformat(state["limits"]["expires_at"])
    assert not sdk.sent


async def test_halt_during_slow_preparation_fences_handoff(sandbox, monkeypatch):
    from src.execution.event_authority import locked_user

    factory, user, _, sdk, _ = sandbox
    decision = await issue(factory, user)
    reading, resume = asyncio.Event(), asyncio.Event()

    async def delayed():
        reading.set()
        await resume.wait()
        return []

    monkeypatch.setattr(sdk, "reqPositionsAsync", delayed)
    dispatch = asyncio.create_task(dispatch_pending(sessions=factory))
    try:
        async with asyncio.timeout(3):
            await reading.wait()
            async with factory.begin() as session:
                await locked_user(session, user)
                session.add(DailyPnL(user_id=user, date=datetime.now(UTC).date().isoformat(), auto_trading_halted=True))
    finally:
        resume.set()
        results = await dispatch
    assert results == ["abstain"] and not sdk.sent
    async with factory() as session:
        assert (await session.get(EventDecision, decision)).reason == "DAILY_HALT"


async def issue(factory, user, revision="1"):
    async with factory.begin() as session:
        from src import config

        url = "https://fixture.invalid/" + user + "/" + revision
        article = await session.scalar(select(NewsArticle).where(NewsArticle.url == url))
        if not article:
            policy = SourcePolicy.model_validate(config.settings.news_source_policies["rss:fixture"])
            await ingest_articles(
                [dict(url=url, title="NVIDIA raises guidance", source="fixture", published_at=datetime.now(UTC))],
                db_session=session,
                issuer="NVIDIA",
                official=True,
                source_identity="rss:fixture",
                source_policy=policy,
            )
            article = await session.scalar(select(NewsArticle).where(NewsArticle.url == url))
            key = await session.scalar(select(NewsRevision.id).where(NewsRevision.article_id == article.id))
            session.add(
                Finding(
                    user_id=user,
                    event_id=key,
                    material_key=key,
                    revision_id=key,
                    symbol="NVDA",
                    kind="earnings",
                    verification="confirmed",
                    received_at=article.available_at,
                    alerted_at=article.available_at,
                    ready_at=article.available_at,
                    assessment={"outcome": "candidate buy", "evidence_ids": [key]},
                )
            )
        key = await session.scalar(select(NewsRevision.id).where(NewsRevision.article_id == article.id))
        return await enqueue(
            session,
            user_id=user,
            revision_id=key,
            symbol="NVDA",
            outcome="candidate buy",
            verified=True,
            received_at=article.available_at,
            official=True,
            manual=False,
            event_type="earnings",
            published_at=article.published_at,
            headline="NVIDIA raises guidance",
            quote=None,
        )


async def refresh(factory, user, decision):
    async with factory.begin() as session:
        row = await session.get(EventDecision, decision)
        row.checked_at = datetime.now(UTC) - timedelta(minutes=1)
    await gateway.reconcile_pending(sessions=factory)
    async with factory.begin() as session:
        return await status(session, user)


async def test_uncertain_resume_cancel_late_fill_and_revoke(sandbox):
    factory, user, mandate, sdk, _ = sandbox
    decision = await issue(factory, user)
    assert await dispatch_pending(sessions=factory) == ["uncertain"]
    assert await issue(factory, user) is None
    await issue(factory, user, "2")
    assert await dispatch_pending(sessions=factory) == ["abstain"]
    assert len(sdk.sent) == 1
    ticket = sdk.sent[0]
    assert ticket.account == sdk.account and ticket.orderType == "LMT" and ticket.tif == "GTD" and not ticket.outsideRth
    async with factory.begin() as session:
        intent = await session.scalar(select(BrokerSubmissionIntent).where(BrokerSubmissionIntent.user_id == user))
        assert intent.attempt_id.replace("-", "") == ticket.orderRef
        assert intent.state == "handoff_started"
        assert (await status(session, user))["last_decision"] == "RECONCILIATION_REQUIRED"
        await revoke(session, user, mandate)
    sdk.opens = [trade(intent, "Submitted")]
    sdk.fills = [fill(intent), fill(intent)]
    sdk.cash = "900"
    sdk.positions = [Record(account=sdk.account, position=1, contract=sdk.contract)]
    state = await refresh(factory, user, decision)
    assert state["orders"][0]["status"] == "partial"
    assert state["pending_orders"][0]["id"] == decision
    assert state["unresolved_holdings"][0]["positions"] == {"NVDA": "1"}
    assert state["positions"] == {"NVDA": "1"} and state["cash"] == "900"
    async with factory.begin() as session:
        with pytest.raises(PolicyDenied):
            await gateway.request_cancel(session, "wrong", decision)
        assert await gateway.request_cancel(session, user, decision) == "cancel_requested"
    assert (await refresh(factory, user, decision))["orders"][0]["status"] == "cancel_pending"
    async with factory.begin() as session:
        assert await gateway.request_cancel(session, user, decision) == "cancel_pending"
    assert (await refresh(factory, user, decision))["orders"][0]["status"] == "cancel_pending"
    assert len(sdk.cancelled) == 1
    sdk.opens = []
    sdk.completed = [trade(intent, "Cancelled")]
    assert (await refresh(factory, user, decision))["orders"][0]["status"] == "cancelled"
    sdk.fills.append(fill(intent, execId="trade2.01"))
    sdk.cash = "800"
    sdk.positions[0].position = 2
    state = await refresh(factory, user, decision)
    assert state["positions"] == {"NVDA": "2"} and state["cash"] == "800"
    assert state["orders"][0]["status"] == "filled"
    assert len(sdk.sent) == 1 and len(sdk.cancelled) == 1


@pytest.mark.parametrize(
    ("cause", "code"),
    [
        ("account", "ACCOUNT_OR_ENVIRONMENT_MISMATCH"),
        ("manual", "PENDING_OR_EXTERNAL_ACTIVITY"),
        ("delayed", "DELAYED_OR_HALTED"),
        ("grant", "WRITE_PERMISSION_REQUIRED"),
        ("offline", "RECONNECT_REVIEW_REQUIRED"),
    ],
)
async def test_no_external_dispatch(sandbox, cause, code, force_development_env):
    factory, user, _, sdk, path = sandbox
    if cause == "account":
        sdk.account = "different"
    elif cause == "delayed":
        sdk.delay = True
    elif cause == "manual":
        sdk.opens = [Record()]
    elif cause == "grant":
        path.write_text(json.dumps(json.loads(path.read_text()) | {"write": False}))
    elif cause == "offline":
        force_development_env.offline = True
    await issue(factory, user)
    force_development_env.offline = False
    assert await dispatch_pending(sessions=factory) == ["abstain"]
    async with factory.begin() as session:
        assert (await status(session, user))["last_decision"] == code
    assert not sdk.sent


@pytest.mark.parametrize(
    ("cause", "reason"),
    [
        ("removed", "SOURCE_PERMISSION_REQUIRED"),
        ("changed", "SOURCE_PERMISSION_CHANGED"),
        ("private", "PUBLIC_SOURCE_UNVERIFIED"),
        ("omitted", "SOURCE_OR_ASSESSMENT_CHANGED"),
        ("newer", "SUPERSEDED_EVIDENCE"),
        ("expired", "PUBLIC_SOURCE_UNVERIFIED"),
    ],
)
async def test_external_source_is_revalidated(sandbox, force_development_env, cause, reason):
    factory, user, _, sdk, _ = sandbox
    decision = await issue(factory, user)
    async with factory.begin() as session:
        row = await session.get(EventDecision, decision)
        work = await session.get(EventWork, row.revision_id)
        finding = await session.scalar(select(Finding).where(Finding.revision_id == row.revision_id))
        if cause == "removed":
            force_development_env.news_source_policies = {}
        elif cause == "changed":
            force_development_env.news_source_policies["rss:fixture"]["retention_days"] = 15
        elif cause == "private":
            work.owner = user
        elif cause == "omitted":
            finding.assessment = {"outcome": "candidate buy", "evidence_ids": []}
        elif cause == "newer":
            now = datetime.now(UTC)
            session.add(
                Finding(
                    user_id=user,
                    event_id=finding.event_id,
                    material_key="later",
                    revision_id="later",
                    symbol="NVDA",
                    kind="earnings",
                    verification="denied",
                    received_at=now,
                    alerted_at=now,
                )
            )
        elif cause == "expired":
            article = await session.get(NewsArticle, work.article_id)
            article.provenance = dict(article.provenance, retention_state="retired")
    assert await dispatch_pending(sessions=factory) == ["abstain"]
    assert not sdk.sent
    async with factory.begin() as session:
        assert (await status(session, user))["last_decision"] == reason


async def test_revoke_after_reservation_before_write(sandbox, monkeypatch):
    factory, user, _, sdk, path = sandbox
    original = gateway._Gateway.reserve

    async def disable_after_reserve(*args):
        await original(*args)
        path.write_text(json.dumps(json.loads(path.read_text()) | {"write": False}))

    monkeypatch.setattr(gateway._Gateway, "reserve", disable_after_reserve)
    await issue(factory, user)
    assert await dispatch_pending(sessions=factory) == ["blocked"]
    assert not sdk.sent
    async with factory() as session:
        intent = await session.scalar(select(BrokerSubmissionIntent).where(BrokerSubmissionIntent.user_id == user))
        assert intent.state == "blocked"


async def test_acknowledgement_is_not_a_fill(sandbox, monkeypatch):
    factory, user, _, sdk, _ = sandbox

    def acknowledge(contract, ticket):
        sdk.sent.append(ticket)
        ticket.permId = 9
        return Record(order=ticket)

    monkeypatch.setattr(sdk, "placeOrder", acknowledge)
    decision = await issue(factory, user)
    assert await dispatch_pending(sessions=factory) == ["acknowledged"]
    async with factory.begin() as session:
        row = await session.get(EventDecision, decision)
        intent = await session.get(BrokerSubmissionIntent, row.intent_id)
        assert not row.fills and intent.permanent_id == "9"
    sdk.completed = [trade(intent, "Inactive")]
    assert (await refresh(factory, user, decision))["orders"][0]["status"] == "rejected"


async def test_missing_gateway_surfaces_local_alert(sandbox, monkeypatch):
    factory, user, _, sdk, _ = sandbox
    monkeypatch.setattr(sdk, "isConnected", lambda: False)
    await issue(factory, user)
    assert await dispatch_pending(sessions=factory) == ["abstain"]
    async with factory.begin() as session:
        assert await session.scalar(
            select(OperationalAlert.id).where(
                OperationalAlert.user_id == user, OperationalAlert.rule == "gateway_sign_in"
            )
        )
    assert not sdk.sent


async def test_cash_mismatch_freezes_follow_on_orders(sandbox):
    factory, user, _, sdk, _ = sandbox
    decision = await issue(factory, user)
    await dispatch_pending(sessions=factory)
    async with factory() as session:
        intent = await session.scalar(select(BrokerSubmissionIntent).where(BrokerSubmissionIntent.user_id == user))
    sdk.fills = [fill(intent, shares=2)]
    sdk.positions = [Record(account=sdk.account, position=2, contract=sdk.contract)]
    state = await refresh(factory, user, decision)
    assert state["orders"][0]["status"] == "review" and state["reason"] == "RECONCILIATION_REQUIRED"
    await issue(factory, user, "2")
    assert await dispatch_pending(sessions=factory) == ["abstain"]
    assert len(sdk.sent) == 1


async def test_expired_lease_is_never_retried(sandbox, monkeypatch):
    factory, user, _, sdk, _ = sandbox
    original = gateway._Gateway.reserve

    async def expire(self, session, row, *args):
        await original(self, session, row, *args)
        row.checked_at -= timedelta(seconds=30)

    monkeypatch.setattr(gateway._Gateway, "reserve", expire)
    await issue(factory, user)
    assert await dispatch_pending(sessions=factory) == ["blocked"]
    assert await dispatch_pending(sessions=factory) == []
    assert not sdk.sent


@pytest.mark.parametrize(("settled", "expected"), [("99.99", 0), ("100", 1), ("10000", 2)])
async def test_settled_cash_and_approved_order_cap(sandbox, monkeypatch, settled, expected):
    factory, user, _, sdk, _ = sandbox

    async def balances(_account):
        return [
            Record(value="10000", currency="USD", tag="CashBalance"),
            Record(value=settled, currency="USD", tag="SettledCash"),
        ]

    monkeypatch.setattr(sdk, "accountSummaryAsync", balances)
    decision = await issue(factory, user)
    await dispatch_pending(sessions=factory)
    async with factory() as session:
        row = await session.get(EventDecision, decision)
        if expected:
            assert len(sdk.sent) == 1 and sdk.sent[0].totalQuantity == expected
            assert row.order["reserved_cash"] == str(expected * 100)
            assert row.status == "uncertain"
        else:
            assert row.reason == "NO_HEADROOM" and not row.intent_id and not sdk.sent


async def test_competing_workers_and_reused_gateway_id(sandbox, monkeypatch):
    factory, user, _, sdk, _ = sandbox

    def acknowledge(contract, ticket):
        sdk.sent.append(ticket)
        ticket.permId = 9
        return Record(order=ticket)

    monkeypatch.setattr(sdk, "placeOrder", acknowledge)
    decision = await issue(factory, user)
    await asyncio.gather(dispatch_pending(sessions=factory), dispatch_pending(sessions=factory))
    async with factory() as session:
        row = await session.get(EventDecision, decision)
        intent = await session.get(BrokerSubmissionIntent, row.intent_id)
    sdk.completed = [trade(intent, "Cancelled")]
    await refresh(factory, user, decision)
    duplicate = await issue(factory, user, "2")
    assert await dispatch_pending(sessions=factory) == ["abstain"]
    async with factory() as session:
        assert (await session.get(EventDecision, duplicate)).reason == "BROKER_ORDER_ID_REUSED"
        assert (
            await session.scalars(select(BrokerSubmissionIntent.id).where(BrokerSubmissionIntent.user_id == user))
        ).one() == intent.id
    assert len(sdk.sent) == 1

    # A legitimate second order with a new ID settles. The cancelled order is
    # still checked for late executions and must include the second fill.
    sdk.client.getReqId = lambda: 4
    monkeypatch.setattr(sdk, "placeOrder", FakeTWS.placeOrder.__get__(sdk))
    second = await issue(factory, user, "3")
    assert await dispatch_pending(sessions=factory) == ["uncertain"]
    async with factory() as session:
        second_row = await session.get(EventDecision, second)
        second_intent = await session.get(BrokerSubmissionIntent, second_row.intent_id)
    sdk.fills = [fill(second_intent, shares=2, orderId=4, permId=10)]
    sdk.positions = [Record(account=sdk.account, position=2, contract=sdk.contract)]
    sdk.cash = "800"
    await refresh(factory, user, second)
    await refresh(factory, user, decision)
    async with factory() as session:
        assert (await session.get(EventDecision, decision)).status == "cancelled"
        assert (await session.get(EventDecision, second)).status == "filled"
    assert len(sdk.sent) == 2


async def test_cancel_permission_rechecked_before_network_write(sandbox):
    factory, user, _, sdk, path = sandbox
    decision = await issue(factory, user)
    await dispatch_pending(sessions=factory)
    async with factory.begin() as session:
        row = await session.get(EventDecision, decision)
        intent = await session.get(BrokerSubmissionIntent, row.intent_id)
        assert await gateway.request_cancel(session, user, decision) == "cancel_requested"
    sdk.opens = [trade(intent, "Submitted")]
    path.write_text(json.dumps(json.loads(path.read_text()) | {"cancel": False}))
    await refresh(factory, user, decision)
    async with factory() as session:
        row = await session.get(EventDecision, decision)
        assert row.status == "cancel_requested" and row.reason == "CANCEL_PERMISSION_REQUIRED"
    assert not sdk.cancelled and len(sdk.sent) == 1


async def test_unrepresentable_fee_remains_in_journal_without_corrupting_ledger(sandbox):
    factory, user, _, sdk, _ = sandbox
    decision = await issue(factory, user)
    await dispatch_pending(sessions=factory)
    async with factory() as session:
        intent = await session.scalar(select(BrokerSubmissionIntent).where(BrokerSubmissionIntent.user_id == user))
    sdk.fills = [fill(intent)]
    sdk.fills[0].commissionReport.commission = "0.00000000001"
    state = await refresh(factory, user, decision)
    assert state["cash"] == "1000" and not state["positions"]
    async with factory() as session:
        row = await session.get(EventDecision, decision)
        assert not row.fills and row.status == "review" and row.reason == "ALLOCATED_FILLS_REQUIRE_REVIEW"
        payload = await session.scalar(
            select(BrokerSubmissionEvent.payload).where(
                BrokerSubmissionEvent.intent_id == intent.id, BrokerSubmissionEvent.kind == "disputed_fills"
            )
        )
        assert payload["fills"][0]["fee"] == "1E-11"


@pytest.mark.parametrize(
    ("cause", "reason"),
    [
        ("scope", "AUTHORITY_CHANGED"),
        ("intent", "INTENT_MISMATCH"),
        ("pending", "STALE_MARKET_OR_PENDING"),
    ],
)
async def test_changed_authority_or_order_prevents_handoff(sandbox, monkeypatch, cause, reason):
    factory, user, _, sdk, path = sandbox
    original = gateway._Gateway.reserve

    async def change_after_reserve(self, session, row, *args):
        await original(self, session, row, *args)
        if cause == "scope":
            path.write_text(json.dumps(json.loads(path.read_text()) | {"contract_ids": {"NVDA": 987}}))
        elif cause == "intent":
            intent = await session.get(BrokerSubmissionIntent, row.intent_id)
            intent.request = dict(intent.request, order_id=987)
        else:
            sdk.opens = [Record()]

    monkeypatch.setattr(gateway._Gateway, "reserve", change_after_reserve)
    decision = await issue(factory, user)
    assert await dispatch_pending(sessions=factory) == ["blocked"]
    async with factory() as session:
        row = await session.get(EventDecision, decision)
        assert row.reason == reason and (await session.get(BrokerSubmissionIntent, row.intent_id)).state == "blocked"
    assert not sdk.sent


@pytest.mark.parametrize(
    ("cause", "reason"),
    [
        ("capacity", "BROKER_REVIEW_CAPACITY"),
        ("legacy", "ALLOCATION_BASELINE_REQUIRED"),
        ("intent", "INTENT_MISMATCH"),
        ("disconnect", "GATEWAY_UNAVAILABLE"),
    ],
)
async def test_incomplete_reconciliation_never_releases_funds(sandbox, monkeypatch, cause, reason):
    from src.execution.policy import digest

    factory, user, _, sdk, _ = sandbox
    decision = await issue(factory, user)
    assert await dispatch_pending(sessions=factory) == ["uncertain"]
    async with factory.begin() as session:
        row = await session.get(EventDecision, decision)
        intent = await session.get(BrokerSubmissionIntent, row.intent_id)
        if cause == "capacity":
            sdk.completed = [Record()] * 5001
        elif cause == "legacy":
            intent.request = {k: v for k, v in intent.request.items() if k != "allocated_cash_before"}
            intent.request_sha256 = digest(intent.request)
        elif cause == "intent":
            intent.request = dict(intent.request, order_id=987)
        else:
            monkeypatch.setattr(sdk, "isConnected", lambda: False)
    state = await refresh(factory, user, decision)
    assert state["reason"] == "RECONCILIATION_REQUIRED"
    async with factory() as session:
        row = await session.get(EventDecision, decision)
        assert row.status == "review" and row.reason == reason
    await issue(factory, user, "2")
    assert await dispatch_pending(sessions=factory) == ["abstain"]
    assert len(sdk.sent) == 1


async def test_reconciled_intent_cannot_be_submitted_again(sandbox, monkeypatch):
    factory, user, _, sdk, _ = sandbox
    reserve = gateway._Gateway.reserve

    async def changed(self, session, row, *args):
        await reserve(self, session, row, *args)
        row.status = "review"

    monkeypatch.setattr(gateway._Gateway, "reserve", changed)
    await issue(factory, user)
    assert await dispatch_pending(sessions=factory) == ["review"]
    assert not await dispatch_pending(sessions=factory)
    assert not sdk.sent


@pytest.mark.parametrize("stage", ["prepare", "reconcile"])
async def test_failed_gateway_reads_keep_new_writes_blocked(sandbox, monkeypatch, stage):
    factory, user, _, sdk, _ = sandbox
    await gateway.reconcile_pending(sessions=factory)
    decision = await issue(factory, user)

    async def failed(*args):
        raise ConnectionError("session lost")

    if stage == "reconcile":
        assert await dispatch_pending(sessions=factory) == ["uncertain"]
    monkeypatch.setattr(sdk, "reqPositionsAsync", failed)
    if stage == "reconcile":
        assert (await refresh(factory, user, decision))["orders"][0]["status"] == "uncertain"
        await issue(factory, user, "repeat")
    assert await dispatch_pending(sessions=factory) == ["abstain"]
    assert len(sdk.sent) == int(stage == "reconcile")
    async with factory() as session:
        row = await session.get(EventDecision, decision)
        assert row.reason == "GATEWAY_UNAVAILABLE"
        assert await session.scalar(
            select(OperationalAlert.id).where(
                OperationalAlert.user_id == user, OperationalAlert.rule == "gateway_sign_in"
            )
        )


async def test_partial_position_monitored_and_halt_keeps_pending_visible(sandbox, monkeypatch):
    from src.execution.event_monitor import monitor_event_positions

    factory, user, mandate, sdk, _ = sandbox
    decision = await issue(factory, user)
    assert await dispatch_pending(sessions=factory) == ["uncertain"]
    async with factory() as session:
        intent = await session.scalar(select(BrokerSubmissionIntent).where(BrokerSubmissionIntent.user_id == user))
    sdk.opens = [trade(intent, "Submitted")]
    sdk.fills = [fill(intent)]
    sdk.cash = "900"
    sdk.positions = [Record(account=sdk.account, position=1, contract=sdk.contract)]
    assert (await refresh(factory, user, decision))["positions"] == {"NVDA": "1"}
    await monitor_event_positions(sessions=factory)
    async with factory.begin() as session:
        marked = (await session.get(EventMandate, mandate)).risk
        assert marked["equity"] == "999.95" and marked["warning"] == "OPEN_ORDER_REVIEW"
        session.add(DailyPnL(user_id=user, date=datetime.now(UTC).date().isoformat(), auto_trading_halted=True))
    monkeypatch.setattr(sdk, "reqPositionsAsync", lambda: pytest.fail("No network after halt"))
    await monitor_event_positions(sessions=factory)
    async with factory.begin() as session:
        state = await status(session, user)
        assert state["reason"] == "DAILY_HALT" and "DAILY_HALT" in state["risk"]["warning"]
        assert state["pending_orders"][0]["id"] == decision
    assert len(sdk.sent) == 1 and not sdk.cancelled


async def test_shadow_scope_and_no_broker_reads(sandbox):
    from src.research.shadow import owner_inputs
    from src.execution.policy import digest

    factory, user, _, sdk, _ = sandbox
    decision = await issue(factory, user)
    async with factory.begin() as session:
        now = datetime.now(UTC)
        visible = await owner_inputs(session, user, "NVDA", now - timedelta(hours=1), now, public_only=True)
        other = await owner_inputs(session, "other", "NVDA", now - timedelta(hours=1), now, public_only=True)
        assert not other["revisions"] and not sdk.sent
        row = visible["revisions"][0]
        assert row["headline"] == "NVIDIA raises guidance" and row["outcome"] == "candidate buy"
        assert (await session.get(EventDecision, decision)).status == "queued"
        revision = await session.get(NewsRevision, row["revision_id"])
        declaration = revision.evidence["provenance"]["source_policy"]
        assert row["policy"] == digest([declaration["identity"], declaration["sha256"]])
        article = await session.get(NewsArticle, revision.article_id)
        article.provenance = dict(article.provenance, retention_state="retired")
        await session.flush()
        retired = await owner_inputs(session, user, "NVDA", now - timedelta(hours=1), now, public_only=True)
        assert not retired["revisions"]
