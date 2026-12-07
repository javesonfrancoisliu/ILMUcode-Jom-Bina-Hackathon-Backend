"""Inquiries: a student asks an agent about a published unit, and quotes."""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, new_id, utcnow


class Inquiry(Base):
    """A student's question about a published unit."""
    __tablename__ = "inquiries"
    __table_args__ = (
        CheckConstraint(
            "status IN ('open','quoted','closed')",
            name="ck_inquiries_status",
        ),
        # A student can hold only one non-closed inquiry per unit.
        Index(
            "uq_inquiries_active_student_unit",
            "student_id",
            "unit_id",
            unique=True,
            postgresql_where=text("status <> 'closed'"),
        ),
        Index("ix_inquiries_unit_created", "unit_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(
        String(48), primary_key=True, default=lambda: new_id("inq")
    )
    unit_id: Mapped[str] = mapped_column(
        String(48), ForeignKey("units.id", ondelete="CASCADE"), nullable=False
    )
    student_id: Mapped[str] = mapped_column(
        String(48), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    intent: Mapped[str] = mapped_column(
        String(24), nullable=False, default="ask", server_default="ask"
    )
    message: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="open", server_default="open"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )


class Quote(Base):
    """An agent's quote answering an inquiry."""
    __tablename__ = "quotes"
    __table_args__ = (
        CheckConstraint(
            "status IN ('sent','accepted','declined','expired')",
            name="ck_quotes_status",
        ),
        Index("ix_quotes_inquiry_created", "inquiry_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(
        String(48), primary_key=True, default=lambda: new_id("qt")
    )
    inquiry_id: Mapped[str] = mapped_column(
        String(48), ForeignKey("inquiries.id", ondelete="CASCADE"), nullable=False
    )
    agent_id: Mapped[str] = mapped_column(
        String(48), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    rent_sen: Mapped[int] = mapped_column(Integer, nullable=False)
    deposit_sen: Mapped[int] = mapped_column(Integer, nullable=False)
    move_in: Mapped[date | None] = mapped_column(Date, nullable=True)
    includes: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="sent", server_default="sent"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


class InquiryMessage(Base):
    __tablename__ = "inquiry_messages"
    __table_args__ = (
        CheckConstraint(
            "sender_role IN ('student','agent')",
            name="ck_inquiry_messages_sender_role",
        ),
        Index("ix_inquiry_messages_inquiry_created", "inquiry_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(
        String(48), primary_key=True, default=lambda: new_id("imsg")
    )
    inquiry_id: Mapped[str] = mapped_column(
        String(48), ForeignKey("inquiries.id", ondelete="CASCADE"), nullable=False
    )
    sender_id: Mapped[str] = mapped_column(
        String(48), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    sender_role: Mapped[str] = mapped_column(String(16), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


__all__ = ["Inquiry", "InquiryMessage", "Quote"]
