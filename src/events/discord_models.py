"""Owner-scoped credentials and a transactional public-alert outbox."""

from datetime import date, datetime

from sqlalchemy import Text, Index, String, DateTime, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from src.db.database import Base


class DiscordDestination(Base):
    __tablename__ = "discord_destinations"

    user_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    generation: Mapped[str] = mapped_column(String(32))
    encrypted_url: Mapped[str | None] = mapped_column(Text)
    state: Mapped[str] = mapped_column(String(16))
    next_due: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    budget_day: Mapped[date]
    attempts_today: Mapped[int]


class DiscordDelivery(Base):
    __tablename__ = "discord_deliveries"
    __table_args__ = (
        UniqueConstraint("user_id", "event_id", "revision_id"),
        Index("ix_discord_pending", "state", "received_at"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(36))
    generation: Mapped[str] = mapped_column(String(32))
    event_id: Mapped[str] = mapped_column(String(128))
    revision_id: Mapped[str] = mapped_column(String(128))
    content: Mapped[str] = mapped_column(Text)
    digest: Mapped[bool] = mapped_column(default=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    state: Mapped[str] = mapped_column(String(16))
    attempts: Mapped[int]
    attempted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    message_id: Mapped[str | None] = mapped_column(String(20))
