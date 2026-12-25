"""One bounded selected-account IBKR session. No SDK objects enter web request bodies."""

import math
import asyncio
from decimal import Decimal
from datetime import UTC, datetime, timedelta
from contextlib import asynccontextmanager

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from src import config as app_config
from src.db.database import async_session
from src.execution.models import identifier
from src.execution.policy import PolicyDenied, digest, positive
from src.execution.event_models import EventMandate, EventDecision
from src.execution.event_strategy import (
    Limits,
    us_regular_session as _regular,
)
from src.execution.event_authority import PENDING, ledger, preflight, permission, locked_user
from src.execution.broker_submission import begin_handoff, _attempt_reference
from src.execution.broker_submission_models import BrokerSubmissionEvent, BrokerSubmissionIntent


async def journal(session, intent, kind, payload):
    # Repeated snapshots do not multiply callback receipts.
    payload = dict(payload, scope="event_execution")
    await session.execute(
        insert(BrokerSubmissionEvent)
        .values(
            intent_id=intent.id,
            event_key=kind + ":" + digest(payload),
            kind=kind,
            payload=payload,
            payload_sha256=digest(payload),
        )
        .on_conflict_do_nothing(index_elements=["intent_id", "event_key"])
    )


def _preserve_halt_state(wrapper):
    # ib_async 2.1.0 maps *both* -1 (unknown) and 0 (not halted) to emptySize.
    # Preserve the actual wire value on this private session's ticker only.
    original = wrapper.tickGeneric

    def tick(req_id, kind, value):
        original(req_id, kind, value)
        if kind == 49 and (ticker := wrapper.reqId2Ticker.get(req_id)):
            ticker.halted = float(value)

    wrapper.tickGeneric = tick


@asynccontextmanager
async def open_gateway(config, grant):
    from src.tools.brokers.ibkr import _connection_lock, _connect_selected, _scope_owned_reads

    if app_config.settings.offline or not app_config.settings.ibkr_enabled:
        raise PolicyDenied("OFFLINE")
    if not _connection_lock.acquire(blocking=False):
        raise PolicyDenied("GATEWAY_BUSY")
    ib = None
    try:
        try:
            from ib_async import IB

            ib = IB()
            ib.RaiseRequestErrors = True
            _scope_owned_reads(ib, grant.managed_account)
            _preserve_halt_state(ib.wrapper)
            await _connect_selected(ib, config, grant.managed_account)
        except Exception:
            raise PolicyDenied("GATEWAY_UNAVAILABLE") from None
        yield _Gateway(ib, config, grant)
    finally:
        try:
            if ib:
                ib.disconnect()
        finally:
            _connection_lock.release()


def _cash(values, tag):
    found = [Decimal(item.value) for item in values if item.tag == tag and item.currency == "USD"]
    if len(found) != 1 or not found[0].is_finite():
        raise PolicyDenied("USD_CASH_UNAVAILABLE")
    return found[0]


def _snapshot(values, positions, grant):
    cash = _cash(values, "CashBalance")
    settled = min(_cash(values, "SettledCash"), cash)
    holdings = {}
    for pos in positions:
        if not pos.position:
            continue
        contract = pos.contract
        if (
            pos.account != grant.managed_account
            or contract.secType != "STK"
            or contract.currency != "USD"
            or contract.symbol in holdings
            or contract.conId != grant.contract_ids.get(contract.symbol)
        ):
            raise PolicyDenied("EXTERNAL_HOLDINGS_REQUIRE_REVIEW")
        holdings[contract.symbol] = positive(pos.position)
    return cash, settled, holdings


class _Gateway:
    def __init__(self, ib, config, grant):
        self.ib, self.config, self.grant = ib, config, grant
        self.contracts = {}
        self.balance = None

    def check(self):
        from src.tools.brokers.ibkr import require_selected_account

        if app_config.settings.offline or not self.ib.isConnected():
            raise PolicyDenied("GATEWAY_UNAVAILABLE")
        try:
            require_selected_account(self.ib, self.grant.managed_account)
        except (ValueError, RuntimeError):
            raise PolicyDenied("ACCOUNT_OR_ENVIRONMENT_MISMATCH") from None

    async def snapshot(self):
        self.check()
        values = await self.ib.accountSummaryAsync(self.grant.managed_account)
        positions = await self.ib.reqPositionsAsync()
        open_orders = await self.ib.reqAllOpenOrdersAsync()
        self.check()
        return _snapshot(values, positions, self.grant), open_orders

    async def prepare(self, symbol, positions):
        if not _regular(datetime.now(UTC)):
            raise PolicyDenied("MARKET_CLOSED")
        (cash, settled, holdings), open_orders = await self.snapshot()
        if open_orders or holdings != positions:
            raise PolicyDenied("PENDING_OR_EXTERNAL_ACTIVITY")
        self.balance = cash
        market = await self.quote(symbol)
        _, precision = self.contracts[symbol]
        return market, settled, precision

    async def quote(self, symbol):
        from ib_async import Stock

        self.check()
        if not self.grant.free_api_smart_stream:
            raise PolicyDenied("FREE_API_ENTITLEMENT_REQUIRED")
        details = await self.ib.reqContractDetailsAsync(
            Stock(symbol, "SMART", "USD", conId=self.grant.contract_ids[symbol])
        )
        if len(details) != 1:
            raise PolicyDenied("AMBIGUOUS_CONTRACT")
        detail = details[0]
        contract = detail.contract
        if (
            contract.secType != "STK"
            or contract.conId != self.grant.contract_ids[symbol]
            or contract.currency != "USD"
            or contract.symbol != symbol
            or contract.exchange != "SMART"
            or contract.multiplier not in ("", "1")
            or not contract.primaryExchange
        ):
            raise PolicyDenied("CONTRACT_MISMATCH")
        self.contracts[symbol] = (
            contract,
            dict(tick=positive(detail.minTick), lot=max(Decimal(1), positive(detail.minSize))),
        )
        self.check()
        # The SDK defaults marketDataType to live even before the first callback.
        # Require a fresh type callback and positive new two-sided ticks.
        stream = self.ib.reqMktData(contract, "", snapshot=False, regulatorySnapshot=False)
        stream.marketDataType = 0
        started = datetime.now(UTC)
        try:
            async with asyncio.timeout(5):
                while not (
                    stream.marketDataType == 1
                    and stream.halted == 0
                    and all(
                        math.isfinite(v) and v > 0
                        for v in (stream.bid, stream.ask, stream.bidSize, stream.askSize, stream.close)
                    )
                ):
                    await stream.updateEvent
                    self.check()
                    if stream.marketDataType not in (0, 1):
                        raise PolicyDenied("DELAYED_OR_HALTED")
                now = datetime.now(UTC)
                return dict(
                    symbol=symbol,
                    bid=str(stream.bid),
                    ask=str(stream.ask),
                    bid_size=str(stream.bidSize),
                    ask_size=str(stream.askSize),
                    currency="USD",
                    venue="SMART",
                    feed="IBKR",
                    session="regular",
                    manual=False,
                    entitled=True,
                    delay_seconds=0,
                    halted=False,
                    reference=str(stream.close),
                    reference_basis="prior_close",
                    observed_at=started.isoformat(),
                    received_at=now.isoformat(),
                    fee=str(self.grant.guaranteed_order_fee),
                )
        finally:
            self.ib.cancelMktData(contract)

    async def reserve(self, session, row, mandate, order, quote, binding, allocated_cash):
        self.check()
        client_id = self.grant.client_id
        order_id = self.ib.client.getReqId()
        key = digest([client_id, order_id])
        if await session.scalar(
            select(BrokerSubmissionIntent.id).where(
                BrokerSubmissionIntent.account_id == mandate.account_id,
                BrokerSubmissionIntent.account_binding == binding,
                BrokerSubmissionIntent.broker_order_key == key,
            )
        ):
            raise PolicyDenied("BROKER_ORDER_ID_REUSED")
        request = dict(
            environment=self.grant.environment,
            order=order,
            client_id=client_id,
            order_id=order_id,
            con_id=self.contracts[row.symbol][0].conId,
            quote=quote,
            cash_before=str(self.balance),
            allocated_cash_before=str(allocated_cash),
            mandate_hash=mandate.details_hash,
            revision=row.revision_id,
            decision_id=row.id,
        )
        intent = BrokerSubmissionIntent(
            id=identifier(),
            user_id=row.user_id,
            account_id=mandate.account_id,
            account_binding=binding,
            configuration_sha256=digest(self.config),
            idempotency_key=digest([row.user_id, row.id]),
            broker_order_key=key,
            request=request,
            request_sha256=digest(request),
            state="staged",
        )
        session.add(intent)
        await session.flush()
        await journal(session, intent, "staged", dict(request_sha256=intent.request_sha256))
        attempt = begin_handoff(intent, timeout_seconds=5)
        await journal(session, intent, "handoff_started", attempt)
        self.attempt_id = intent.attempt_id
        row.intent_id = intent.id
        row.order = order
        row.checked_at = datetime.now(UTC)
        row.status = "uncertain"

    async def send(self, session, row):
        from ib_async import LimitOrder

        intent = await session.get(BrokerSubmissionIntent, row.intent_id, with_for_update=True)
        request = intent.request
        contract = self.contracts[row.symbol][0]
        now = datetime.now(UTC)
        expiry = datetime.fromisoformat(row.order["expires_at"])
        if (
            intent.state != "handoff_started"
            or intent.attempt_id != self.attempt_id
            or intent.request_sha256 != digest(request)
            or request["decision_id"] != row.id
            or request["order"] != row.order
            or request["con_id"] != contract.conId
            or intent.user_id != row.user_id
            or intent.account_id != self.grant.account_id
            or request["client_id"] != self.grant.client_id
        ):
            raise PolicyDenied("INTENT_MISMATCH")
        if not row.checked_at <= now < row.checked_at + timedelta(seconds=5) or now + timedelta(seconds=1) >= expiry:
            raise PolicyDenied("LEASE_OR_QUOTE_EXPIRED")
        if not _regular(now) or self.ib.openTrades():
            raise PolicyDenied("STALE_MARKET_OR_PENDING")
        ticket = LimitOrder(
            row.order["side"].upper(),
            int(positive(row.order["quantity"])),
            float(positive(row.order["limit"])),
            orderId=request["order_id"],
            account=self.grant.managed_account,
            orderRef=_attempt_reference(intent.attempt_id),
            tif="GTD",
            outsideRth=False,
            goodTillDate=expiry.astimezone(UTC).strftime("%Y%m%d-%H:%M:%S"),
        )
        self.check()
        try:
            # From the first write onward even a synchronous exception is ambiguous.
            trade = self.ib.placeOrder(contract, ticket)
            self.check()
            # Late acknowledgements go through reconciliation. Never wait for
            # a callback while the owner's halt control is fenced.
            if trade.order.orderId == request["order_id"] and trade.order.permId > 0:
                intent.permanent_id = str(trade.order.permId)
                row.status = intent.state = "acknowledged"
            else:
                row.reason = "SUBMISSION_UNCERTAIN"
        except Exception:
            row.reason = "SUBMISSION_UNCERTAIN"
        await journal(
            session,
            intent,
            "write_attempt",
            dict(uncertain=row.status == "uncertain", permanent_id=intent.permanent_id),
        )

    async def block(self, session, row):
        intent = await session.get(BrokerSubmissionIntent, row.intent_id, with_for_update=True)
        intent.state = "blocked"
        await journal(session, intent, "blocked", dict(reason=row.reason))

    async def reconcile(self, session, row, mandate, intent):
        from ib_async import ExecutionFilter

        from src.execution.event_reconcile import match_receipts

        (cash, _, positions), open_orders = await self.snapshot()
        self.check()
        completed = await self.ib.reqCompletedOrdersAsync(False)
        executions = await self.ib.reqExecutionsAsync(ExecutionFilter(acctCode=self.grant.managed_account))
        self.check()
        if len(open_orders) + len(completed) + len(executions) > 5000:
            raise PolicyDenied("BROKER_REVIEW_CAPACITY")
        await locked_user(session, row.user_id)
        await session.refresh(mandate)
        config, binding, grant = await permission(
            session,
            row.user_id,
            Limits.model_validate(mandate.specification),
            datetime.now(UTC),
            mandate=mandate,
            purpose="reconcile",
        )
        if (config, binding, grant) != (self.config, intent.account_binding, self.grant):
            raise PolicyDenied("AUTHORITY_CHANGED")
        result, ticket = match_receipts(
            self.grant.managed_account, intent, row.fills, open_orders, completed, executions, datetime.now(UTC)
        )
        if result["permanent_id"]:
            intent.permanent_id = result["permanent_id"]
        # Rechecking cancelled orders must include later transactions from
        # the same allocation. Preserve cash outside the mandate separately.
        request = intent.request
        if "allocated_cash_before" not in request:
            raise PolicyDenied("ALLOCATION_BASELINE_REQUIRED")
        previous = row.fills
        row.fills = result["fills"]
        try:
            with session.no_autoflush:
                _, allocated_cash, expected = await ledger(session, mandate)
        except (ValueError, ArithmeticError, PolicyDenied):
            row.fills = previous
            await journal(session, intent, "disputed_fills", result)
            raise PolicyDenied("ALLOCATED_FILLS_REQUIRE_REVIEW") from None
        cash_expected = Decimal(request["cash_before"]) - Decimal(request["allocated_cash_before"]) + allocated_cash
        result.update(
            cash=str(cash), cash_expected=str(cash_expected), positions={k: str(v) for k, v in positions.items()}
        )
        if cash_expected != cash or expected != positions:
            result.update(status="review", reason="BALANCE_DISCREPANCY")
        if row.status == "cancel_requested" and ticket:
            await permission(
                session,
                row.user_id,
                Limits.model_validate(mandate.specification),
                datetime.now(UTC),
                mandate=mandate,
                purpose="cancel",
            )
            self.check()
            self.ib.cancelOrder(ticket)
            result.update(status="cancel_pending", reason="WAITING_FOR_BROKER")
        elif row.status in {"cancel_requested", "cancel_pending"} and result["status"] in PENDING:
            result["status"] = row.status
        row.status = intent.state = result["status"]
        row.reason = result["reason"]
        await journal(session, intent, "reconciliation", result)
        if row.status not in PENDING:
            mandate.reconciled_at = datetime.now(UTC)


async def request_cancel(session, user_id, order_id):
    row = await session.scalar(
        select(EventDecision).where(EventDecision.id == order_id, EventDecision.user_id == user_id).with_for_update()
    )
    if not row or not row.intent_id or row.status not in PENDING:
        raise PolicyDenied("NO_OWNED_PENDING_ORDER")
    await locked_user(session, user_id)
    mandate = await session.get(EventMandate, row.mandate_id)
    await permission(
        session,
        user_id,
        Limits.model_validate(mandate.specification),
        datetime.now(UTC),
        mandate=mandate,
        purpose="cancel",
    )
    if row.status != "cancel_pending":
        row.status = "cancel_requested"
        intent = await session.get(BrokerSubmissionIntent, row.intent_id)
        await journal(session, intent, "cancel_requested", dict(decision=row.id))
    return row.status


async def reconcile_pending(*, sessions=async_session):
    """No resend on reconnect. An expired GTD order still needs broker evidence."""
    from src.execution.event_dispatch import gateway_alert

    if app_config.settings.offline or not app_config.settings.ibkr_enabled:
        return
    async with sessions.begin() as session:
        now = datetime.now(UTC)
        row = await session.scalar(
            select(EventDecision)
            .where(
                EventDecision.intent_id.is_not(None),
                EventDecision.status.in_(PENDING)
                | (
                    EventDecision.status.in_(("cancelled", "expired", "rejected"))
                    & (EventDecision.decided_at > now - timedelta(days=1))
                ),
                EventDecision.checked_at < now - timedelta(seconds=10),
            )
            .order_by(EventDecision.status.in_(PENDING).desc(), EventDecision.checked_at)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if not row:
            return
        row.checked_at = now
        try:
            mandate = await session.get(EventMandate, row.mandate_id)
            async with preflight(session) as check:
                await locked_user(check, row.user_id)
                config, binding, grant = await permission(
                    check,
                    row.user_id,
                    Limits.model_validate(mandate.specification),
                    now,
                    mandate=mandate,
                    purpose="reconcile",
                )
            intent = await session.get(BrokerSubmissionIntent, row.intent_id, with_for_update=True)
            if (
                intent.account_binding != binding
                or intent.user_id != row.user_id
                or intent.account_id != mandate.account_id
                or intent.request_sha256 != digest(intent.request)
                or intent.request["order"] != row.order
            ):
                raise PolicyDenied("INTENT_MISMATCH")
            async with asyncio.timeout(15), open_gateway(config, grant) as broker:
                await broker.reconcile(session, row, mandate, intent)
        except PolicyDenied as exc:
            row.reason = exc.code
            if row.status not in ("cancel_requested", "cancel_pending"):
                row.status = "review"
            if exc.code == "GATEWAY_UNAVAILABLE":
                await gateway_alert(session, row.user_id)
        except Exception:
            row.reason = "GATEWAY_UNAVAILABLE"
            await gateway_alert(session, row.user_id)
