"""Durable revision inbox and per-owner conclusions, separate from alert acknowledgement."""

from datetime import datetime

from sqlalchemy import JSON, String, Boolean, DateTime, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from src.db.database import Base
from src.execution.models import identifier


class EventWork(Base):
    __tablename__ = "event_work"
    revision_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    article_id: Mapped[str] = mapped_column(String(36), index=True)
    owner: Mapped[str | None] = mapped_column(String(36))
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    issuer: Mapped[str | None] = mapped_column(String(128))
    official: Mapped[bool] = mapped_column(Boolean)
    manual: Mapped[bool] = mapped_column(Boolean)
    notify: Mapped[bool] = mapped_column(Boolean)
    state: Mapped[str] = mapped_column(String(24), index=True, default="queued")
    event_id: Mapped[str | None] = mapped_column(String(64), index=True)
    origin: Mapped[str | None] = mapped_column(String(64))
    verification: Mapped[str | None] = mapped_column(String(24))


class Finding(Base):
    __tablename__ = "event_findings"
    __table_args__ = (UniqueConstraint("user_id", "material_key", name="uq_owner_material"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=identifier)
    user_id: Mapped[str] = mapped_column(String(36), index=True)
    event_id: Mapped[str] = mapped_column(String(64), index=True)
    material_key: Mapped[str] = mapped_column(String(64))
    revision_id: Mapped[str] = mapped_column(String(36), index=True)
    alert_id: Mapped[str | None] = mapped_column(String(36))
    symbol: Mapped[str] = mapped_column(String(16))
    kind: Mapped[str] = mapped_column(String(24))
    verification: Mapped[str] = mapped_column(String(24))
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    alerted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    lease: Mapped[str | None] = mapped_column(String(36))
    leased_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ready_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    assessment: Mapped[dict | None] = mapped_column(JSON)
