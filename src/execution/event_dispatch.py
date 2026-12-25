"""One owner lock fences Auto, manual confirmation, mandate changes and daily halt.

Only this consumer can hand off an order. A crashed handoff is never queued again.
"""

import json
import asyncio
from decimal import Decimal
from datetime import UTC, datetime
from contextlib import AsyncExitStack
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from src import config as app_config
from src.db.database import async_session
from src.events.models import Finding
from src.execution.policy import PolicyDenied, digest
from src.execution.numeric import execution_precision
from src.operations.alerts import emit
from src.execution.event_models import EventMandate, EventDecision
from src.execution.event_strategy import MAX_HOLD, Limits, decide, direction, check_news, quote_check
from src.execution.event_authority import (
    ledger,
    current,
    pending,
    authorize,
    mark_risk,
    preflight,
    permission,
    locked_user,
    verify_source,
)

BOOT = datetime.now(UTC)


async def enqueue(
    session,
    *,
    user_id,
    revision_id,
    symbol,
    outcome,
    verified,
    received_at,
    official,
    manual,
    event_type,
    published_at,
    headline,
    quote,
):
    """Same transaction as assessment. Once recorded, a revision is never rearmed."""
    if not symbol:
        return None
    mandate = await current(session, user_id, active=True)
    evidence = dict(
        revision_id=revision_id,
        symbol=symbol,
        outcome=outcome,
        verified=verified,
        received_at=received_at.isoformat(),
        official=official,
        manual=manual,
        event_type=event_type,
        published_at=published_at.isoformat() if published_at else None,
        headline_digest=digest(headline),
        direction=direction(headline, as_of=received_at),
        quote=json.loads(json.dumps(quote, default=str)),
        offline=app_config.settings.offline,
    )
    return await _queue(session, user_id, mandate, evidence)


async def _queue(session, user_id, mandate, evidence):
    return await session.scalar(
        insert(EventDecision)
        .values(
            user_id=user_id,
            revision_id=evidence["revision_id"],
            symbol=evidence["symbol"],
            evidence=evidence,
            evidence_hash=digest(evidence),
            status="queued",
            mandate_id=mandate.id if mandate else None,
        )
        .on_conflict_do_nothing(index_elements=["user_id", "revision_id"])
        .returning(EventDecision.id)
    )


async def time_exits(*, sessions=async_session):
    """Call every minute. A new review needs a fresh quote and live authority."""
    from src.news.quotes import latest_quote

    async with sessions.begin() as session:
        now = datetime.now(UTC)
        mandates = (
            await session.scalars(
                select(EventMandate).where(EventMandate.status == "approved", EventMandate.created_at <= now - MAX_HOLD)
            )
        ).all()
        for mandate in mandates:
            if now >= Limits.model_validate(mandate.specification).expires_at:
                continue
            rows, _, positions = await ledger(session, mandate)
            for symbol in positions:
                buy = next(
                    row for row in reversed(rows) if row.symbol == symbol and row.order["side"] == "buy" and row.fills
                )
                if now - buy.decided_at < MAX_HOLD:
                    continue
                quote = await latest_quote(session, mandate.user_id, symbol)
                if mandate.specification["environment"] == "simulator" and not quote:
                    continue
                await _queue(
                    session,
                    mandate.user_id,
                    mandate,
                    dict(
                        revision_id="time-" + digest([buy.id, now.isoformat(timespec="minutes")]),
                        symbol=symbol,
                        received_at=now.isoformat(),
                        timer=buy.id,
                        quote=quote,
                        outcome="candidate exit",
                        offline=app_config.settings.offline,
                    ),
                )


async def _eligible(session, row, user, now, manual):
    mandate = await current(session, user.id, active=True)
    spec = await authorize(session, user, mandate, now, manual=manual)
    if (
        row.mandate_id != mandate.id
        or row.evidence_hash != digest(row.evidence)
        or row.symbol != row.evidence["symbol"]
    ):
        raise PolicyDenied("EVIDENCE_OR_MANDATE_CHANGED")
    received = datetime.fromisoformat(row.evidence["received_at"])
    if received < max(user.updated_at, mandate.created_at) or not received <= row.created_at <= now:
        raise PolicyDenied("AUTHORITY_CHANGED_OR_CLOCK_REGRESSION")
    if row.symbol not in spec.symbols:
        raise PolicyDenied("NOT_ALLOWLISTED")
    if spec.environment != "simulator" and (row.evidence["offline"] or received < BOOT):
        raise PolicyDenied("RECONNECT_REVIEW_REQUIRED")
    if await session.scalar(
        select(EventDecision.id)
        .where(
            EventDecision.user_id == user.id,
            EventDecision.symbol == row.symbol,
            EventDecision.created_at > row.created_at,
        )
        .limit(1)
    ):
        raise PolicyDenied("SUPERSEDED_EVIDENCE")
    # A newer denial can be visible before the model has finished with the first story.
    if await session.scalar(
        select(Finding.id)
        .where(Finding.user_id == user.id, Finding.symbol == row.symbol, Finding.received_at > received)
        .limit(1)
    ):
        raise PolicyDenied("SUPERSEDED_EVIDENCE")
    check_news(row.evidence, now, spec.environment != "simulator", version=spec.version)
    if spec.environment != "simulator" and not row.evidence.get("timer"):
        await verify_source(session, row, received, now)
    return mandate, spec


@dataclass(frozen=True)
class _Prepared:
    broker: object
    binding: str
    cash: Decimal
    positions: dict
    settled: Decimal
    precision: dict
    quotes: dict


async def _prepare(session, row, manual, stack):
    env = await session.scalar(
        select(EventMandate.specification["environment"].as_string()).where(
            EventMandate.id == row.mandate_id, EventMandate.user_id == row.user_id
        )
    )
    if env in (None, "simulator"):
        return None
    async with preflight(session) as check:
        user = await locked_user(check, row.user_id)
        now = datetime.now(UTC)
        mandate, spec = await _eligible(check, row, user, now, manual or user.trading_mode == "recommend")
        if await pending(check, user.id):
            raise PolicyDenied("RECONCILIATION_REQUIRED")
        _, cash, positions = await ledger(check, mandate)
        config, binding, grant = await permission(check, user.id, spec, now, mandate=mandate)
    from src.execution.event_ibkr import open_gateway

    broker = await stack.enter_async_context(open_gateway(config, grant))
    try:
        quote, settled, precision = await broker.prepare(row.symbol, positions)
        quotes = {symbol: await broker.quote(symbol) for symbol in positions if symbol != row.symbol}
    except PolicyDenied:
        raise
    except Exception:
        raise PolicyDenied("GATEWAY_UNAVAILABLE") from None
    return _Prepared(broker, binding, cash, positions, settled, precision, {**quotes, row.symbol: quote})


async def _recheck(session, user_id, mandate, spec, prepared, cash, positions, now):
    config, binding, grant = await permission(session, user_id, spec, now, mandate=mandate)
    if (
        not prepared
        or (config, binding, grant) != (prepared.broker.config, prepared.binding, prepared.broker.grant)
        or (cash, positions) != (prepared.cash, prepared.positions)
    ):
        raise PolicyDenied("AUTHORITY_CHANGED")
    for symbol, quote in prepared.quotes.items():
        quote_check(spec, symbol, quote, now)


@execution_precision
async def _evaluate(session, row, user, manual, prepared):
    now = datetime.now(UTC)
    preview = not manual and user.trading_mode == "recommend"
    if preview and (not row.mandate_id or user.updated_at > row.created_at):
        raise PolicyDenied("RECOMMEND")
    mandate, spec = await _eligible(session, row, user, now, manual or preview)
    if await pending(session, user.id):
        raise PolicyDenied("RECONCILIATION_REQUIRED")
    rows, cash, positions = await ledger(session, mandate)
    if row.evidence.get("timer") and not any(
        old.id == row.evidence["timer"]
        and old.symbol == row.symbol
        and old.order["side"] == "buy"
        and old.fills
        and old.decided_at <= now - MAX_HOLD
        for old in rows
    ):
        raise PolicyDenied("EXIT_NOT_DUE")
    quote = row.evidence.get("quote")
    broker = None
    available = cash
    precision = {}
    if spec.environment != "simulator":
        await _recheck(session, user.id, mandate, spec, prepared, cash, positions, now)
        broker, quote = prepared.broker, prepared.quotes[row.symbol]
        precision = prepared.precision
        available = min(cash, prepared.settled)
    exposure = Decimal(0)
    for symbol, quantity in positions.items():
        mark = quote
        if symbol != row.symbol:
            if broker:
                mark = prepared.quotes[symbol]
            else:
                from src.news.quotes import latest_quote

                mark = await latest_quote(session, user.id, symbol)
        bid, _, _ = quote_check(spec, symbol, mark, datetime.now(UTC))
        exposure += bid * quantity
    now = datetime.now(UTC)
    day_count = sum(old.decided_at.date() == now.date() for old in rows)
    mark_risk(mandate, spec, now, exposure + cash, day_count)
    order = decide(
        spec,
        row.evidence,
        quote,
        now=now,
        cash=available,
        owned=positions.get(row.symbol, 0),
        exposure=exposure,
        **precision,
    )
    row.decided_at = now
    if preview:
        # Store only a fully priced preview. It reserves no shares or cash.
        row.evidence = {**row.evidence, "proposal": order}
        row.evidence_hash = digest(row.evidence)
        row.status, row.reason = "proposal", "RECOMMEND"
        return None
    if manual:
        # A newly sampled quote may shorten validity but cannot change the
        # economics or extend the expiry the owner reviewed.
        proposal = row.evidence["proposal"]
        original_expiry = datetime.fromisoformat(proposal["expires_at"])
        if now >= original_expiry or (order | {"expires_at": proposal["expires_at"]}) != proposal:
            raise PolicyDenied("PROPOSAL_CHANGED_OR_EXPIRED")
        order["expires_at"] = min(original_expiry, datetime.fromisoformat(order["expires_at"])).isoformat()
    row.reason = None
    order["actor"] = "manual_confirmation" if manual else "approved_event_mandate"
    if broker:
        await broker.reserve(session, row, mandate, order, quote, prepared.binding, cash)
        return broker
    row.order = order
    row.status = "filled"
    row.fills = [dict(id=row.id, quantity=order["quantity"], price=order["limit"], fee=order["fee"])]
    await session.flush()
    await ledger(session, mandate)
    mandate.reconciled_at = now
    return None


async def gateway_alert(session, owner):
    await emit(
        session,
        user_id=owner,
        rule="gateway_sign_in",
        observed_value="unavailable",
        threshold="connected",
        message="IBKR gateway unavailable. Check sign-in and reconcile pending orders.",
        evidence_at=datetime.now(UTC),
        severity="critical",
    )


async def _run(sessions, *, owner=None, decision_id=None):
    manual = decision_id is not None
    async with AsyncExitStack() as stack:
        async with sessions.begin() as session:
            query = select(EventDecision)
            if manual:
                query = query.where(
                    EventDecision.id == decision_id, EventDecision.user_id == owner, EventDecision.status == "proposal"
                )
            else:
                query = query.where(EventDecision.status == "queued").order_by(EventDecision.created_at.desc())
            row = await session.scalar(query.limit(1).with_for_update(skip_locked=True))
            if row is None:
                if manual:
                    raise PolicyDenied("NO_CURRENT_PROPOSAL")
                return None
            try:
                async with asyncio.timeout(15):
                    prepared = await _prepare(session, row, manual, stack)
                user = await locked_user(session, row.user_id)
                broker = await _evaluate(session, row, user, manual, prepared)
            except (PolicyDenied, ValueError, KeyError, TypeError, ArithmeticError, TimeoutError) as exc:
                reason = (
                    exc.code
                    if isinstance(exc, PolicyDenied)
                    else ("GATEWAY_UNAVAILABLE" if isinstance(exc, TimeoutError) else "INVALID_EVIDENCE")
                )
                row.status = "abstain"
                row.reason = reason
                row.decided_at = datetime.now(UTC)
                if reason == "GATEWAY_UNAVAILABLE":
                    await gateway_alert(session, row.user_id)
                return row.status
            if broker is None:
                return row.status
            identity = row.id, row.user_id
        # The durable intent is visible before a socket can carry an order.
        # Hold the user and consent locks again across the synchronous SDK write.
        async with sessions.begin() as session:
            row = await session.get(EventDecision, identity[0], with_for_update=True)
            if row.status != "uncertain":
                return row.status
            try:
                user = await locked_user(session, identity[1])
                now = datetime.now(UTC)
                mandate, spec = await _eligible(session, row, user, now, manual)
                if await pending(session, user.id, excluding=row.id):
                    raise PolicyDenied("RECONCILIATION_REQUIRED")
                _, cash, positions = await ledger(session, mandate)
                await _recheck(session, user.id, mandate, spec, prepared, cash, positions, datetime.now(UTC))
                await broker.send(session, row)
            except PolicyDenied as exc:
                row.reason = exc.code
                row.status = "blocked"
                await broker.block(session, row)
            return row.status


async def confirm(owner, decision_id, *, sessions=async_session):
    return await _run(sessions, owner=owner, decision_id=decision_id)


async def dispatch_pending(*, sessions=async_session):
    results = []
    for _ in range(16):
        status = await _run(sessions)
        if status is None:
            break
        results.append(status)
    return results
