"""Malaysian universities directory with optional campus coordinates."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from sqlalchemy import CheckConstraint, Numeric, String, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class University(Base):
    """A higher-education institution a student can attend."""
    __tablename__ = "universities"
    __table_args__ = (
        CheckConstraint(
            "type IN ('public','private','foreign_branch')",
            name="ck_universities_type",
        ),
    )

    id: Mapped[str] = mapped_column(String(48), primary_key=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False, unique=True)
    short_name: Mapped[str | None] = mapped_column(String(32), nullable=True)
    aliases: Mapped[list[Any]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    type: Mapped[str] = mapped_column(String(16), nullable=False)
    lat: Mapped[Decimal | None] = mapped_column(Numeric(9, 6), nullable=True)
    lng: Mapped[Decimal | None] = mapped_column(Numeric(9, 6), nullable=True)


__all__ = ["University"]
