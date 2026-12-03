"""Contact requests: a student asks to reveal an agent's contact channels."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, new_id, utcnow


class ContactRequest(Base):
    """A student's request to reveal an agent's contact details."""
    __tablename__ = "contact_requests"
    __table_args__ = (
        CheckConstraint(
            "status IN ('new','contacted','closed')",
            name="ck_contact_requests_status",
        ),
        # Fast lookup for the 30-day student–unit cooldown check.
        Index(
            "ix_contact_requests_student_unit_created",
            "student_id",
            "unit_id",
            "created_at",
        ),
        # Fast lookup for the agent's inbox.
        Index("ix_contact_requests_agent_created", "agent_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(
        String(48), primary_key=True, default=lambda: new_id("cr")
    )
    student_id: Mapped[str] = mapped_column(
        String(48), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    agent_id: Mapped[str] = mapped_column(
        String(48), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    unit_id: Mapped[str] = mapped_column(
        String(48), ForeignKey("units.id", ondelete="CASCADE"), nullable=False
    )
    # Whether the student's phone is attached to the agent-side inbox item.
    share_phone: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="new", server_default="new"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    contacted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    closed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
