"""Matching runs and their bundles."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, new_id, utcnow


class MatchRun(Base):
    """One matching run, including steps and diagnostics."""
    __tablename__ = "match_runs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued','running','complete','needs_input','no_match','failed')",
            name="ck_match_runs_status",
        ),
    )

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: new_id("mr"))
    student_id: Mapped[str] = mapped_column(
        String(48), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="queued", server_default="queued"
    )
    steps: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, default=list)
    fallback: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    tokens: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    diagnostics: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    # Internal snapshot of the profile, ranked candidates and bundles. Used by
    # the follow-up chat so it remembers the exact units from this run.
    context: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class MatchBundle(Base):
    """One persisted bundle for a matching run."""
    __tablename__ = "match_bundles"
    __table_args__ = (
        CheckConstraint("band IN ('strong','good','stretch')", name="ck_match_bundles_band"),
    )

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: new_id("mb"))
    run_id: Mapped[str] = mapped_column(
        String(48), ForeignKey("match_runs.id", ondelete="CASCADE"), nullable=False
    )
    unit_id: Mapped[str] = mapped_column(
        String(48), ForeignKey("units.id", ondelete="CASCADE"), nullable=False
    )
    roommate_ids: Mapped[list[str]] = mapped_column(ARRAY(String(48)), nullable=False, default=list)
    unit_fit: Mapped[int] = mapped_column(Integer, nullable=False)
    roommate_fit: Mapped[int] = mapped_column(Integer, nullable=False)
    score: Mapped[int] = mapped_column(Integer, nullable=False)
    band: Mapped[str] = mapped_column(String(8), nullable=False)
    why: Mapped[str] = mapped_column(Text, nullable=False)
    tradeoffs: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    verify_next: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    score_breakdown: Mapped[dict[str, int]] = mapped_column(JSONB, nullable=False, default=dict)
    # Safe agent summary only: name, agency, verified, response_time. Never contact fields.
    agent_summary: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
