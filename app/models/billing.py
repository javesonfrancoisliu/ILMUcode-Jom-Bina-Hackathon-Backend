"""Plans, agent subscriptions and the append-only quote-credit ledger."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, new_id, utcnow


class Plan(Base):
    """Subscription plan and its listing and quote limits."""
    __tablename__ = "plans"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    listing_limit: Mapped[int] = mapped_column(Integer, nullable=False)
    quote_allowance: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


class Subscription(Base):
    """An agent's subscription to a plan."""
    __tablename__ = "subscriptions"
    __table_args__ = (
        CheckConstraint(
            "status IN ('active','cancelled','expired')",
            name="ck_subscriptions_status",
        ),
        Index("ix_subscriptions_agent_status", "agent_id", "status"),
    )

    id: Mapped[str] = mapped_column(
        String(48), primary_key=True, default=lambda: new_id("sub")
    )
    agent_id: Mapped[str] = mapped_column(
        String(48), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    plan_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("plans.id"), nullable=False
    )
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="active", server_default="active"
    )
    period_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


class CreditEntry(Base):
    """One append-only quote-credit movement."""
    __tablename__ = "credit_entries"
    __table_args__ = (
        Index("ix_credit_entries_agent_created", "agent_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(
        String(48), primary_key=True, default=lambda: new_id("cred")
    )
    agent_id: Mapped[str] = mapped_column(
        String(48), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    delta: Mapped[int] = mapped_column(Integer, nullable=False)
    reason: Mapped[str] = mapped_column(String(32), nullable=False)
    ref_id: Mapped[str | None] = mapped_column(String(48), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


__all__ = ["CreditEntry", "Plan", "Subscription"]
