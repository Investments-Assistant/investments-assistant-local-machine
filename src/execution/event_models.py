"""Owner-approved standing authority and its one-decision-per-revision ledger."""

from datetime import datetime

from sqlalchemy import JSON, String, DateTime, ForeignKey, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from src.db.database import Base
from src.execution.models import now, identifier


class EventMandate(Base):
    __tablename__ = "event_mandates"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=identifier)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    account_id: Mapped[str] = mapped_column(String(36))
    session_id: Mapped[str] = mapped_column(String(64))
    specification: Mapped[dict] = mapped_column(JSON)
    details_hash: Mapped[str] = mapped_column(String(64))
    approval: Mapped[dict] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(24))
    risk: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    reconciled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class EventDecision(Base):
    __tablename__ = "event_decisions"
    __table_args__ = (UniqueConstraint("user_id", "revision_id", name="uq_owner_event_revision"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=identifier)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    mandate_id: Mapped[str | None] = mapped_column(ForeignKey("event_mandates.id"), index=True)
    revision_id: Mapped[str] = mapped_column(String(128))
    symbol: Mapped[str] = mapped_column(String(32))
    evidence: Mapped[dict] = mapped_column(JSON)
    evidence_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(32), index=True)
    reason: Mapped[str | None] = mapped_column(String(80))
    # Reservation survives process loss. Only terminal reconciliation releases it.
    order: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    fills: Mapped[list] = mapped_column(JSON, default=list)
    intent_id: Mapped[str | None] = mapped_column(ForeignKey("broker_submission_intents.id"), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
