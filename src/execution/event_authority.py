"""Owner mandate, independently supplied broker grants and allocated inventory."""

import re
from typing import Literal
from decimal import Decimal
from pathlib import Path
from datetime import UTC, datetime, timedelta
from contextlib import asynccontextmanager

from pydantic import Field, BaseModel, ConfigDict, StrictBool, AwareDatetime
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src import config as app_config
from src.db.models import User, DailyPnL, NewsArticle, NewsRevision
from src.events.models import Finding, EventWork
from src.news.retention import policy_eligible
from src.execution.models import identifier
from src.execution.policy import PolicyDenied, digest
from src.execution.mandates import immutable_details
from src.execution.accounting import AccountingFill, replay_fills
from src.execution.event_models import EventMandate, EventDecision
from src.execution.event_strategy import VERSION, Fee, Limits
from src.execution.broker_observations import selected_account

PENDING = ("uncertain", "acknowledged", "partial", "cancel_requested", "cancel_pending", "review")


class Forward(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: Literal["guidance-v1", "guidance-v2"]
    sessions: int = Field(ge=0, strict=True)
    net_return: Decimal = Field(allow_inf_nan=False)
    costs: Fee
    drawdown: Fee
    evidence_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


class Grant(BaseModel):
    """Deployment operator records verifiable permission independently of the web account."""

    model_config = ConfigDict(extra="forbid")
    user_id: str
    account_id: str
    environment: Literal["paper", "live"]
    managed_account: str
    client_id: int = Field(gt=0, strict=True)
    host: str
    port: int = Field(ge=1, le=65535, strict=True)
    contract_ids: dict[str, int] = Field(min_length=1, max_length=20)
    write: StrictBool
    cancel: StrictBool
    free_api_smart_stream: StrictBool
    guaranteed_order_fee: Fee | None
    fee_basis: Literal["contractual_all_in_ceiling"]
    guarantee_basis: str = Field(min_length=10, max_length=256)
    expires_at: AwareDatetime
    forward: Forward | None = None


def load_grant(owner, account_id):
    path = app_config.settings.event_broker_grants_file
    if not path:
        raise PolicyDenied("BROKER_GRANT_REQUIRED")
    try:
        with Path(path).open("rb") as handle:
            value = handle.read(16385)
        if len(value) > 16384:
            raise ValueError
        grant = Grant.model_validate_json(value)
    except (OSError, ValueError):
        raise PolicyDenied("BROKER_GRANT_INVALID") from None
    if grant.user_id != owner or grant.account_id != account_id:
        raise PolicyDenied("BROKER_GRANT_MISMATCH")
    return grant


def _verified_forward_symbol(grant):
    """Only the fixed deployment sidecar can corroborate an operator's summary."""
    if not grant or not grant.forward or grant.forward.sessions < 60 or grant.forward.version != VERSION:
        return None
    path = app_config.settings.event_broker_grants_file
    if not isinstance(path, str) or not path:
        return None
    from src.research import forward

    try:
        journal = forward.read(path + ".forward.jsonl", now=datetime.now(UTC))
        plan = journal["plan"]
        if journal["sha256"] != grant.forward.evidence_sha256 or plan["owner_hash"] != digest(grant.user_id):
            return None
        comparison = forward.report(journal)
        if comparison["verdict"] == "REVIEW ONLY" and Forward.model_validate(comparison["forward"]) == grant.forward:
            return plan["symbol"]
    except (OSError, ValueError, TypeError, ArithmeticError, KeyError, IndexError, AttributeError, RecursionError):
        return None
    return None


def forward_summary(grant=None):
    if grant and grant.forward:
        return dict(
            status="observed" if _verified_forward_symbol(grant) else "insufficient",
            **grant.forward.model_dump(mode="json"),
        )
    return dict(status="insufficient", version=VERSION, sessions=0, net_return=None, costs=None, drawdown=None)


def require_forward_acceptance(grant: Grant, spec: Limits):
    """Match the accepted evidence independently of the deployment's live switch."""
    if (
        not spec.accept_forward
        or not grant.forward
        or grant.forward.sessions < 60
        or grant.forward.version != VERSION
        or spec.version != VERSION
        or spec.symbols != [_verified_forward_symbol(grant)]
        or spec.forward_hash != digest(dict(status="observed", **grant.forward.model_dump(mode="json")))
    ):
        raise PolicyDenied("FORWARD_ACCEPTANCE_REQUIRED")


def require_grant(grant: Grant, config, spec: Limits, now, *, purpose="submit"):
    # The port alone proves nothing. Bind to the exact operator-verified managed
    # account as well as environment, approved session and qualified contracts.
    if (
        grant.environment != spec.environment
        or any(config.get(key) != getattr(grant, key) for key in ("host", "port", "client_id", "environment"))
        or config.get("broker_account_id") != grant.managed_account
        or not re.fullmatch(r"DU\d+" if grant.environment == "paper" else r"U\d+", grant.managed_account)
    ):
        raise PolicyDenied("ACCOUNT_OR_ENVIRONMENT_MISMATCH")
    if purpose == "reconcile":
        return
    if now >= grant.expires_at:
        raise PolicyDenied("BROKER_GRANT_EXPIRED")
    if purpose == "cancel":
        if not grant.cancel:
            raise PolicyDenied("CANCEL_PERMISSION_REQUIRED")
        return
    if not grant.write:
        raise PolicyDenied("WRITE_PERMISSION_REQUIRED")
    if not grant.free_api_smart_stream:
        raise PolicyDenied("FREE_API_ENTITLEMENT_REQUIRED")
    if grant.guaranteed_order_fee != 0:
        raise PolicyDenied("UNKNOWN_OR_EXCESS_COST")
    if any(grant.contract_ids.get(symbol, 0) <= 0 for symbol in spec.symbols):
        raise PolicyDenied("UNAPPROVED_CONTRACT")
    if spec.environment == "live":
        if app_config.settings.live_trading_enabled is not True:
            raise PolicyDenied("LIVE_DISABLED")
        require_forward_acceptance(grant, spec)


async def permission(session, owner, spec, now, *, mandate=None, purpose="submit"):
    if app_config.settings.offline:
        raise PolicyDenied("OFFLINE")
    if app_config.settings.ibkr_enabled is not True:
        raise PolicyDenied("IBKR_DISABLED")
    config, binding = await selected_account(session, user_id=owner, account_id=spec.account_id)
    grant = load_grant(owner, spec.account_id)
    require_grant(grant, config, spec, now, purpose=purpose)
    if mandate and (
        mandate.approval.get("binding") != binding
        or mandate.approval.get("configuration") != digest(config)
        or (purpose == "submit" and mandate.approval.get("grant") != digest(grant.model_dump(mode="json")))
    ):
        raise PolicyDenied("AUTHORITY_CHANGED")
    return config, binding, grant


@asynccontextmanager
async def preflight(session):
    """Keep the decision claim while releasing temporary consent locks before SDK reads."""
    # Closing the uncommitted savepoint rolls *only* its locks back in PostgreSQL.
    # Use a separate identity map so revalidation cannot see cached authority.
    async with AsyncSession(bind=await session.connection(), join_transaction_mode="create_savepoint") as check:
        yield check


async def locked_user(session, owner):
    user = await session.scalar(
        select(User)
        .where(User.id == owner, User.is_active.is_(True))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if user is None:
        raise PolicyDenied("PRINCIPAL_INACTIVE")
    return user


async def current(session, owner, *, active=False):
    statement = select(EventMandate).where(EventMandate.user_id == owner)
    if active:
        statement = statement.where(EventMandate.status == "approved")
    return await session.scalar(statement.order_by(EventMandate.created_at.desc()).limit(1))


async def pending(session, owner, *, excluding=None):
    return await session.scalar(
        select(EventDecision.id)
        .where(EventDecision.user_id == owner, EventDecision.status.in_(PENDING), EventDecision.id != excluding)
        .limit(1)
    )


async def approve(session, owner, spec):
    user = await locked_user(session, owner)
    now = datetime.now(UTC)
    if not now < spec.expires_at <= now + timedelta(days=30):
        raise PolicyDenied("MANDATE_REVIEW_WINDOW")
    if await pending(session, owner):
        raise PolicyDenied("RECONCILIATION_REQUIRED")
    if await current(session, owner, active=True):
        raise PolicyDenied("REVOKE_BEFORE_REPLACING")
    global_limits(spec)
    proof = dict(actor="authenticated_browser", at=now.isoformat(), environment=spec.environment)
    if spec.environment != "simulator":
        config, binding, grant = await permission(session, user.id, spec, now)
        proof.update(
            binding=binding,
            configuration=digest(config),
            grant=digest(grant.model_dump(mode="json")),
            forward=forward_summary(grant),
        )
    row = EventMandate(
        id=identifier(),
        user_id=user.id,
        account_id=spec.account_id or identifier(),
        session_id=identifier(),
        specification=spec.model_dump(mode="json"),
        status="approved",
        created_at=now,
    )
    row.details_hash = digest(immutable_details(row))
    row.approval = dict(proof, details_hash=row.details_hash)
    session.add(row)
    await session.flush()
    return row.id


async def revoke(session, owner, mandate_id):
    await locked_user(session, owner)
    row = await current(session, owner, active=True)
    if row is None or row.id != mandate_id:
        raise PolicyDenied("MANDATE_NOT_OWNED")
    row.status = "revoked"
    await session.flush()


def global_limits(spec):
    if spec.version != VERSION:
        raise PolicyDenied("STRATEGY_REVIEW_REQUIRED")
    symbols = app_config.settings.auto_allowed_symbols_set
    if (
        spec.max_order > Decimal(str(app_config.settings.auto_max_trade_usd))
        or spec.daily_loss > Decimal(str(app_config.settings.auto_daily_loss_limit_usd))
        or (symbols and not set(spec.symbols) <= symbols)
    ):
        raise PolicyDenied("GLOBAL_CAP_EXCEEDED")


async def authorize(session, user, mandate, now, *, manual=False):
    if user.trading_mode != ("recommend" if manual else "auto"):
        raise PolicyDenied("RECOMMEND" if not manual else "RECOMMEND_REQUIRED")
    if user.preferences.get("monitoring_enabled") is not True:
        raise PolicyDenied("MONITORING_DISABLED")
    if not mandate or mandate.status != "approved" or mandate.user_id != user.id:
        raise PolicyDenied("APPROVED_MANDATE_REQUIRED")
    if (
        digest(immutable_details(mandate)) != mandate.details_hash
        or mandate.approval.get("details_hash") != mandate.details_hash
    ):
        raise PolicyDenied("MANDATE_CHANGED_AFTER_APPROVAL")
    spec = Limits.model_validate(mandate.specification)
    if now >= spec.expires_at:
        raise PolicyDenied("MANDATE_EXPIRED")
    if mandate.risk.get("halt"):
        raise PolicyDenied(mandate.risk["halt"])
    global_limits(spec)
    daily = await session.scalar(
        select(DailyPnL).where(DailyPnL.user_id == user.id, DailyPnL.date == now.date().isoformat()).with_for_update()
    )
    if daily and (daily.auto_trading_halted or daily.realized_usd + daily.unrealized_usd <= -spec.daily_loss):
        raise PolicyDenied("DAILY_HALT")
    return spec


async def ledger(session, mandate):
    rows = (
        await session.scalars(
            select(EventDecision)
            .where(
                EventDecision.user_id == mandate.user_id,
                EventDecision.mandate_id == mandate.id,
                EventDecision.order.is_not(None),
            )
            .order_by(EventDecision.decided_at, EventDecision.id)
            .limit(10001)
        )
    ).all()
    if len(rows) > 10000:
        raise PolicyDenied("AUDIT_CAPACITY")
    fills = []
    for row in rows:
        for fill in row.fills:
            fills.append(
                AccountingFill(
                    fill["id"],
                    len(fills) + 1,
                    row.symbol,
                    mandate.id,
                    row.order["side"],
                    Decimal(fill["quantity"]),
                    Decimal(fill["quantity"]) * Decimal(fill["price"]),
                    Decimal(fill["fee"]),
                )
            )
    balance = replay_fills(Decimal(mandate.specification["capital"]), fills)
    positions = {symbol: p.quantity for (_, symbol), p in balance.positions.items() if p.quantity}
    return rows, balance.cash, positions


def mark_risk(mandate, spec, now, equity, day_count):
    day = now.date().isoformat()
    last = mandate.risk
    if last.get("halt"):
        raise PolicyDenied(last["halt"])
    if last.get("at") and datetime.fromisoformat(last["at"]) > now:
        raise PolicyDenied("CLOCK_REGRESSION")
    opening = Decimal(last["opening"]) if last.get("day") == day else Decimal(last.get("equity", spec.capital))
    high = max(Decimal(last.get("high", spec.capital)), equity)
    mandate.risk = dict(day=day, opening=str(opening), high=str(high), equity=str(equity), at=now.isoformat())
    if equity <= opening - spec.daily_loss or equity <= high - spec.drawdown:
        mandate.risk = dict(mandate.risk, halt="MARKED_LOSS_LIMIT")
        raise PolicyDenied("MARKED_LOSS_LIMIT")
    if day_count >= spec.max_orders_per_day:
        raise PolicyDenied("DAILY_ORDER_FREQUENCY")


async def verify_source(session, row, received, now):
    """Revalidate the same public revision under its current storage and read permissions."""
    from src.news.policy import source_policy

    result = (
        await session.execute(
            select(NewsRevision.evidence, Finding.assessment)
            .join(NewsArticle, NewsArticle.id == NewsRevision.article_id)
            .join(EventWork, EventWork.revision_id == NewsRevision.id)
            .join(Finding, Finding.revision_id == NewsRevision.id)
            .where(
                NewsRevision.id == row.revision_id,
                NewsRevision.available_at == received,
                NewsArticle.content_hash == NewsRevision.content_hash,
                NewsArticle.available_at == received,
                NewsArticle.visibility == "public",
                NewsArticle.user_id.is_(None),
                policy_eligible(),
                EventWork.owner.is_(None),
                EventWork.manual.is_(False),
                EventWork.official.is_(True),
                EventWork.article_id == NewsArticle.id,
                EventWork.received_at == received,
                Finding.user_id == row.user_id,
                Finding.symbol == row.symbol,
                Finding.verification == "confirmed",
                Finding.kind == "earnings",
                Finding.received_at == received,
                Finding.ready_at >= received,
                Finding.ready_at <= now,
            )
            .with_for_update(read=True)
        )
    ).one_or_none()
    if not result:
        raise PolicyDenied("PUBLIC_SOURCE_UNVERIFIED")
    article, assessment = result
    if (
        digest(article.get("title")) != row.evidence["headline_digest"]
        or article.get("published_at") != row.evidence["published_at"]
        or not assessment
        or assessment.get("outcome") != row.evidence["outcome"]
        or row.revision_id not in assessment.get("evidence_ids", [])
    ):
        raise PolicyDenied("SOURCE_OR_ASSESSMENT_CHANGED")
    declaration = article.get("provenance", {}).get("source_policy", {})
    policy = source_policy(app_config.settings, declaration.get("identity"), now=now).require_collection()
    if policy.transport != "public_https" or policy.fingerprint != declaration.get("sha256"):
        raise PolicyDenied("SOURCE_PERMISSION_CHANGED")
