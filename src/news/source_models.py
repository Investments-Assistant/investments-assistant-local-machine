"""Public-source setup and quotas, plus private quote observations."""

import uuid
from datetime import date, datetime

from sqlalchemy import JSON, Date, Index, String, Boolean, Integer, DateTime, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column

from src.db.database import Base


class SourceConsent(Base):
    __tablename__ = "source_consents"
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean)


class SourceBudget(Base):
    __tablename__ = "source_budgets"
    host: Mapped[str] = mapped_column(String(253), primary_key=True)
    day: Mapped[date] = mapped_column(Date)
    used: Mapped[int] = mapped_column(Integer)
    next_request: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class MarketQuote(Base):
    __tablename__ = "market_quotes"
    __table_args__ = (
        Index("ix_quote_history", "user_id", "symbol", "received_at"),
        Index("ix_quote_expiry", "received_at", "id"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    symbol: Mapped[str] = mapped_column(String(10))
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    observation: Mapped[dict] = mapped_column(JSON)
