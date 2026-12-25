"""Read-only marks between decisions. Never place, cancel or renew an order."""

import asyncio
import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from src.db.models import User
from src.db.database import async_session
from src.news.quotes import latest_quote
from src.execution.policy import PolicyDenied
from src.execution.numeric import execution_precision
from src.operations.alerts import emit
from src.execution.event_models import EventMandate
from src.execution.event_strategy import Limits, quote_check
from src.execution.event_authority import ledger, current, pending, authorize, mark_risk, permission, locked_user

logger = logging.getLogger(__name__)


async def _check_external(session, user, mandate, now):
    spec = await authorize(session, user, mandate, now, manual=user.trading_mode == "recommend")
    return await permission(session, user.id, spec, now, mandate=mandate)


async def _sample(sessions, owner, mandate_id):
    """Only make an external observation when the mandate is still in force."""
    from src.execution.event_ibkr import _regular, open_gateway

    async with sessions.begin() as session:
        user = await locked_user(session, owner)
        mandate = await current(session, owner, active=True)
        if not mandate or mandate.id != mandate_id:
            return None
        _, cash, positions = await ledger(session, mandate)
        if not positions:
            return None
        now = datetime.now(UTC)
        scope = await _check_external(session, user, mandate, now)
    if not _regular(now):
        raise PolicyDenied("MARKET_CLOSED")
    config, _, grant = scope
    async with asyncio.timeout(15), open_gateway(config, grant) as broker:
        (_, _, holdings), open_orders = await broker.snapshot()
        if holdings != positions:
            raise PolicyDenied("BALANCE_DISCREPANCY")
        quotes = {symbol: await broker.quote(symbol) for symbol in positions}
        return scope, cash, positions, quotes, bool(open_orders)


async def _warn(session, mandate, code, now, *, critical=False):
    await emit(
        session,
        user_id=mandate.user_id,
        account_id=mandate.account_id,
        rule="event_" + code.lower(),
        observed_value=code,
        threshold="fresh reconciled holdings and active authority",
        message=f"Event mandate · {code}. Review holdings, pending orders and expiry.",
        evidence_at=now,
        severity="critical" if critical else "warning",
        cooldown_seconds=86400,
    )


@execution_precision
async def _mark(session, user, mandate, sample, failure, now):
    spec = Limits.model_validate(mandate.specification)
    previous_warning = mandate.risk.get("warning")
    _, cash, positions = await ledger(session, mandate)
    warnings = []
    waiting = await pending(session, user.id)
    if spec.expires_at <= now:
        warnings.append("EXPIRED_WITH_HOLDINGS" if positions else "MANDATE_EXPIRED")
    elif spec.expires_at - now <= timedelta(days=1):
        warnings.append("MANDATE_EXPIRING")
    if waiting:
        warnings.append("OPEN_ORDER_REVIEW")
    if mandate.risk.get("halt"):
        warnings.append(mandate.risk["halt"])
    elif positions:
        try:
            if failure:
                raise PolicyDenied(failure)
            if spec.environment == "simulator":
                quotes = {symbol: await latest_quote(session, user.id, symbol) for symbol in positions}
            else:
                scope = await _check_external(session, user, mandate, now)
                if not sample or sample[:3] != (scope, cash, positions):
                    raise PolicyDenied("AUTHORITY_CHANGED")
                quotes = sample[3]
                if sample[4] and not waiting:
                    warnings.append("PENDING_OR_EXTERNAL_ACTIVITY")
            now = datetime.now(UTC)
            equity = cash + sum(
                quote_check(spec, symbol, quotes[symbol], now)[0] * qty for symbol, qty in positions.items()
            )
            mark_risk(mandate, spec, now, equity, 0)
        except PolicyDenied as exc:
            if exc.code not in warnings:
                warnings.append(exc.code)
        except (ValueError, KeyError, TypeError, ArithmeticError):
            warnings.append("INVALID_MARK")
    warning = ", ".join(warnings) or None
    if warning != previous_warning:
        for code in warnings:
            await _warn(
                session,
                mandate,
                code,
                now,
                critical=bool(mandate.risk.get("halt") or waiting or now >= spec.expires_at),
            )
    if positions or warnings or mandate.risk.get("warning"):
        mandate.risk = dict(mandate.risk, warning=warning, checked_at=now.isoformat())


async def monitor_event_positions(*, sessions=async_session):
    async with sessions() as session:
        targets = (
            await session.execute(
                select(EventMandate.user_id, EventMandate.id, EventMandate.specification["environment"].as_string())
                .join(User, User.id == EventMandate.user_id)
                .where(User.is_active.is_(True), EventMandate.status == "approved")
            )
        ).all()
    for owner, mandate_id, environment in targets:
        sample = failure = None
        if environment != "simulator":
            try:
                sample = await _sample(sessions, owner, mandate_id)
            except PolicyDenied as exc:
                failure = exc.code
            except Exception:
                failure = "GATEWAY_UNAVAILABLE"
        try:
            async with sessions.begin() as session:
                user = await locked_user(session, owner)
                mandate = await current(session, owner, active=True)
                if mandate and mandate.id == mandate_id:
                    await _mark(session, user, mandate, sample, failure, datetime.now(UTC))
        except (PolicyDenied, ValueError, KeyError, TypeError, ArithmeticError):
            logger.warning("Event mandate could not be marked. Review ledger and scope.")
