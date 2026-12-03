"""Listings: properties, units, unit_photos."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, new_id, utcnow


class Property(Base):
    """A property that contains rentable units."""
    __tablename__ = "properties"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: new_id("prp"))
    agent_id: Mapped[str] = mapped_column(
        String(48), ForeignKey("agent_profiles.user_id", ondelete="CASCADE"), nullable=False
    )
    area: Mapped[str] = mapped_column(String(120), nullable=False)
    address_private: Mapped[str | None] = mapped_column(String(255), nullable=True)
    public_address: Mapped[str | None] = mapped_column(String(255), nullable=True)
    lat: Mapped[Decimal | None] = mapped_column(Numeric(9, 6), nullable=True)
    lng: Mapped[Decimal | None] = mapped_column(Numeric(9, 6), nullable=True)
    verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


class Unit(Base):
    """A rentable room within a property."""
    __tablename__ = "units"
    __table_args__ = (
        CheckConstraint(
            "status IN ('draft','published','paused','rented','archived')",
            name="ck_units_status",
        ),
        CheckConstraint(
            "gender_policy IN ('any','female','male')", name="ck_units_gender_policy"
        ),
    )

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: new_id("un"))
    property_id: Mapped[str] = mapped_column(
        String(48), ForeignKey("properties.id", ondelete="CASCADE"), nullable=False
    )
    title: Mapped[str | None] = mapped_column(String(160), nullable=True)
    rent_sen: Mapped[int] = mapped_column(Integer, nullable=False)
    deposit_months: Mapped[int] = mapped_column(Integer, nullable=False, default=2)
    available_from: Mapped[date] = mapped_column(Date, nullable=False)
    min_lease_months: Mapped[int] = mapped_column(Integer, nullable=False, default=12)
    gender_policy: Mapped[str] = mapped_column(
        String(8), nullable=False, default="any", server_default="any"
    )
    room_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="draft", server_default="draft"
    )
    amenities: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


class UnitPhoto(Base):
    """A photo attached to a unit."""
    __tablename__ = "unit_photos"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: new_id("pho"))
    unit_id: Mapped[str] = mapped_column(
        String(48), ForeignKey("units.id", ondelete="CASCADE"), nullable=False
    )
    url: Mapped[str] = mapped_column(String(500), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
