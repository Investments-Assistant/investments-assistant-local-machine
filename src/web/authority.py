"""Authenticated browser controls. No tool or model dispatch reaches these routes."""

from datetime import UTC, datetime
from contextlib import suppress

from fastapi import Depends, Request, APIRouter, HTTPException
from pydantic import Field, BaseModel, ConfigDict, StrictBool
from sqlalchemy import select

from src.web.auth import require_csrf, require_authenticated
from src.db.database import async_session
from src.execution.policy import PolicyDenied, digest
from src.execution.event_models import EventDecision
from src.web.broker_observations import owner
from src.execution.event_strategy import Limits
from src.execution.event_authority import (
    ledger,
    revoke,
    approve,
    current,
    pending,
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


async def status(session, user_id, account_id=None):
    user = await locked_user(session, user_id)
    mandate = await current(session, user_id)
    now = datetime.now(UTC)
    rows, cash, positions = await ledger(session, mandate) if mandate else ([], 0, {})
    latest = await session.scalar(
        select(EventDecision).where(EventDecision.user_id == user_id).order_by(EventDecision.created_at.desc()).limit(1)
    )
    reason = None
    try:
        spec = await authorize(session, user, mandate, now)
        if await pending(session, user.id):
            raise PolicyDenied("RECONCILIATION_REQUIRED")
        if spec.environment != "simulator":
            await permission(session, user.id, spec, now, mandate=mandate)
            reason = "GATEWAY_AND_QUOTE_CHECK_AT_DISPATCH"
    except PolicyDenied as exc:
        reason = exc.code
    forward = forward_summary()
    if not account_id and mandate and mandate.specification["environment"] != "simulator":
        account_id = mandate.account_id
    if account_id:
        with suppress(PolicyDenied):
            forward = forward_summary(load_grant(user_id, account_id))
    proposal = None
    if (
        latest
        and latest.status == "proposal"
        and mandate
        and mandate.status == "approved"
        and latest.mandate_id == mandate.id
        and user.trading_mode == "recommend"
        and latest.created_at >= user.updated_at
        and latest.evidence_hash == digest(latest.evidence)
    ):
        preview = latest.evidence.get("proposal")
        if preview and now < datetime.fromisoformat(preview["expires_at"]):
            proposal = preview
    return dict(
        mode=user.trading_mode,
        monitoring=user.preferences.get("monitoring_enabled") is True,
        environment=mandate.specification["environment"] if mandate else None,
        account_id=mandate.account_id if mandate else None,
        mandate_id=mandate.id if mandate and mandate.status == "approved" else None,
        reason=reason,
        cash=str(cash),
        positions={key: str(value) for key, value in positions.items()},
        limits=mandate.specification if mandate else None,
        forward=forward,
        forward_hash=digest(forward),
        last_reconciliation=mandate.reconciled_at if mandate else None,
        last_decision=(latest.reason or latest.status) if latest else None,
        proposal_id=latest.id if proposal else None,
        proposal=proposal,
        orders=[dict(id=row.id, status=row.status, **row.order) for row in reversed(rows[-20:])],
    )


@router.get("")
async def effective(request: Request, account_id: str | None = None):
    user_id = await owner(request)
    async with async_session.begin() as session:
        return await status(session, user_id, account_id)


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
