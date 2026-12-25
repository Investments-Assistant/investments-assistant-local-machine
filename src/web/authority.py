"""Authenticated browser controls. No tool or model dispatch reaches these routes."""

from datetime import UTC, datetime, timedelta
from contextlib import suppress

from fastapi import Depends, Request, APIRouter, HTTPException
from pydantic import Field, BaseModel, ConfigDict, StrictBool
from sqlalchemy import JSON, Numeric, case, cast, func, column, select

from src.web.auth import require_csrf, require_authenticated
from src.db.database import async_session
from src.news.quotes import latest_quote
from src.execution.policy import PolicyDenied, digest
from src.execution.event_models import EventMandate, EventDecision
from src.web.broker_observations import owner
from src.execution.event_strategy import Limits, Symbol, quote_check
from src.execution.event_authority import (
    PENDING,
    ledger,
    revoke,
    approve,
    current,
    authorize,
    load_grant,
    permission,
    locked_user,
    forward_summary,
)

router = APIRouter(prefix="/api/authority", dependencies=[Depends(require_authenticated)])
write = [Depends(require_csrf)]


class Revoke(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mandate_id: str = Field(min_length=1, max_length=36)


class Confirm(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision_id: str = Field(min_length=1, max_length=36)
    confirmed: StrictBool


class Cancel(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order_id: str = Field(min_length=1, max_length=36)


async def _unresolved(session, user_id):
    """Include earlier allocations even after a replacement without replaying every ledger."""
    fills = func.json_array_elements(EventDecision.fills).table_valued(column("value", JSON), joins_implicitly=True)
    quantity = cast(fills.c.value["quantity"].as_string(), Numeric)
    balance = func.sum(case((EventDecision.order["side"].as_string() == "buy", quantity), else_=-quantity))
    result = await session.execute(
        select(
            EventMandate.id,
            EventMandate.specification["environment"].as_string(),
            EventMandate.status,
            EventDecision.symbol,
            balance,
        )
        .join_from(EventMandate, EventDecision, EventDecision.mandate_id == EventMandate.id)
        .where(EventMandate.user_id == user_id, EventDecision.user_id == user_id, EventMandate.status != "approved")
        .group_by(EventMandate.id, EventDecision.symbol)
        .having(balance != 0)
    )
    grouped = {}
    for key, environment, state, symbol, held in result:
        group = grouped.setdefault(key, dict(mandate_id=key, environment=environment, status=state, positions={}))
        group["positions"][symbol] = str(held)
    return list(grouped.values())


async def _symbol_status(session, mandate, now, reason):
    if not mandate:
        return {}
    spec = Limits.model_validate(mandate.specification)
    result = {}
    for symbol in spec.symbols:
        state = reason or "FRESH_SIGNAL_REQUIRED"
        if not reason:
            try:
                quote_check(spec, symbol, await latest_quote(session, mandate.user_id, symbol), now)
            except PolicyDenied as exc:
                state = exc.code
        result[symbol] = state
    return result


async def status(session, user_id, account_id=None):
    user = await locked_user(session, user_id)
    mandate = await current(session, user_id)
    now = datetime.now(UTC)
    rows, cash, positions = await ledger(session, mandate) if mandate else ([], 0, {})
    latest = await session.scalar(
        select(EventDecision).where(EventDecision.user_id == user_id).order_by(EventDecision.created_at.desc()).limit(1)
    )
    waiting = (
        await session.scalars(
            select(EventDecision)
            .where(EventDecision.user_id == user_id, EventDecision.status.in_(PENDING))
            .order_by(EventDecision.created_at.desc())
        )
    ).all()
    monitoring = user.preferences.get("monitoring_enabled") is True
    manual = user.trading_mode == "recommend"
    effective_mode = "alerts_only" if monitoring else "off"
    active = mandate and mandate.status == "approved"
    expires_at = mandate.specification["expires_at"] if active else None
    grant = None
    reason = None
    try:
        spec = await authorize(session, user, mandate, now, manual=manual)
        if waiting:
            raise PolicyDenied("RECONCILIATION_REQUIRED")
        if spec.environment != "simulator":
            _, _, grant = await permission(session, user.id, spec, now, mandate=mandate)
            reason = "GATEWAY_AND_QUOTE_CHECK_AT_DISPATCH"
        effective_mode = "autonomous_practice" if spec.environment == "simulator" else spec.environment
        if manual:
            effective_mode = "manual_confirmation"
    except PolicyDenied as exc:
        reason = exc.code
    if active and mandate.specification["environment"] != "simulator":
        if grant is None:
            with suppress(PolicyDenied):
                grant = load_grant(user_id, mandate.account_id)
        if grant and grant.expires_at < datetime.fromisoformat(expires_at):
            expires_at = grant.expires_at.isoformat()
    # Previewing another account must not change the active authority's expiry.
    if account_id and (not grant or grant.account_id != account_id):
        grant = None
        with suppress(PolicyDenied):
            grant = load_grant(user_id, account_id)
    forward = forward_summary(grant)
    proposal = None
    if (
        latest
        and latest.status == "proposal"
        and effective_mode == "manual_confirmation"
        and latest.mandate_id == mandate.id
        and latest.created_at >= user.updated_at
        and latest.evidence_hash == digest(latest.evidence)
    ):
        preview = latest.evidence.get("proposal")
        if preview and now < datetime.fromisoformat(preview["expires_at"]):
            proposal = preview
    return dict(
        mode=user.trading_mode,
        effective_mode=effective_mode,
        monitoring=monitoring,
        environment=mandate.specification["environment"] if mandate else None,
        account_id=mandate.account_id if mandate else None,
        mandate_id=mandate.id if active else None,
        reason=reason,
        cash=str(cash),
        positions={key: str(value) for key, value in positions.items()},
        risk=mandate.risk if mandate else {},
        expires_at=expires_at,
        symbol_status=await _symbol_status(session, mandate, now, reason),
        pending_orders=[dict(id=row.id, status=row.status, **(row.order or {})) for row in waiting],
        unresolved_holdings=await _unresolved(session, user_id),
        limits=mandate.specification if mandate else None,
        forward=forward,
        forward_hash=digest(forward),
        last_reconciliation=mandate.reconciled_at if mandate else None,
        last_decision=(latest.reason or latest.status) if latest else None,
        proposal_id=latest.id if proposal else None,
        proposal_revision=latest.revision_id if proposal else None,
        proposal=proposal,
        orders=[dict(id=row.id, status=row.status, **row.order) for row in reversed(rows[-20:])],
    )


@router.get("")
async def effective(request: Request, account_id: str | None = None):
    user_id = await owner(request)
    async with async_session.begin() as session:
        return await status(session, user_id, account_id)


@router.get("/shadow")
async def shadow(request: Request, symbol: Symbol):
    """Replay the last day of visible history under fixed hypothetical limits."""
    from src.research.shadow import compare, owner_inputs, practice_limits
    from src.operations.workloads import WorkloadBusy, simulation_work

    user_id = await owner(request)
    now = datetime.now(UTC)
    async with async_session() as session:
        inputs = await owner_inputs(session, user_id, symbol, now - timedelta(days=1), now)
    try:
        result = await simulation_work.arun(compare, limits=practice_limits(symbol, now), timeout=10, **inputs)
    except (TimeoutError, WorkloadBusy):
        raise HTTPException(503, "SHADOW_BUSY") from None
    except (KeyError, ValueError, TypeError, ArithmeticError, PolicyDenied):
        raise HTTPException(409, "SHADOW_DATA_UNAVAILABLE") from None
    return {key: value for key, value in result.items() if key not in {"carry", "input_sha256"}}


@router.post("/approve", dependencies=write)
async def grant(request: Request, body: Limits):
    user_id = await owner(request)
    try:
        async with async_session.begin() as session:
            await approve(session, user_id, body)
            return await status(session, user_id)
    except PolicyDenied as exc:
        raise HTTPException(409, exc.code) from None


@router.post("/revoke", dependencies=write)
async def disable(request: Request, body: Revoke):
    user_id = await owner(request)
    try:
        async with async_session.begin() as session:
            await revoke(session, user_id, body.mandate_id)
            return await status(session, user_id)
    except PolicyDenied as exc:
        raise HTTPException(409, exc.code) from None


@router.post("/confirm", dependencies=write)
async def confirm_proposal(request: Request, body: Confirm):
    from src.execution.event_dispatch import confirm

    if not body.confirmed:
        raise HTTPException(409, "EXPLICIT_CONFIRMATION_REQUIRED")
    try:
        return {"status": await confirm(await owner(request), body.decision_id)}
    except PolicyDenied as exc:
        raise HTTPException(409, exc.code) from None


@router.post("/cancel", dependencies=write)
async def cancel_order(request: Request, body: Cancel):
    from src.execution.event_ibkr import request_cancel

    try:
        async with async_session.begin() as session:
            return {"status": await request_cancel(session, await owner(request), body.order_id)}
    except PolicyDenied as exc:
        raise HTTPException(409, exc.code) from None
