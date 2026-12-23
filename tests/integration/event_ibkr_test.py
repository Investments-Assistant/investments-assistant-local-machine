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

from src.db.models import User, BrokerAccount
from src.execution import event_ibkr as gateway
from src.web.authority import status
from src.execution.policy import PolicyDenied
from src.tools.broker_accounts import encrypt_config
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
            await session.execute(delete(EventDecision).where(EventDecision.user_id == user.id))
            await session.execute(delete(EventMandate).where(EventMandate.user_id == user.id))
            ids = select(BrokerSubmissionIntent.id).where(BrokerSubmissionIntent.user_id == user.id)
            await session.execute(delete(BrokerSubmissionEvent).where(BrokerSubmissionEvent.intent_id.in_(ids)))
            await session.execute(delete(BrokerSubmissionIntent).where(BrokerSubmissionIntent.user_id == user.id))
            await session.execute(delete(BrokerAccount).where(BrokerAccount.id == account.id))
            await session.execute(delete(User).where(User.id == user.id))


async def issue(factory, user, revision="1"):
    async with factory.begin() as session:
        now = datetime.now(UTC)
        return await enqueue(
            session,
            user_id=user,
            revision_id=revision,
            symbol="NVDA",
            outcome="candidate buy",
            verified=True,
            received_at=now,
            official=True,
            manual=False,
            event_type="earnings",
            published_at=now,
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
    assert state["positions"] == {"NVDA": "1"} and state["cash"] == "900"
    async with factory.begin() as session:
        with pytest.raises(PolicyDenied):
            await gateway.request_cancel(session, "wrong", decision)
        assert await gateway.request_cancel(session, user, decision) == "cancel_requested"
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
