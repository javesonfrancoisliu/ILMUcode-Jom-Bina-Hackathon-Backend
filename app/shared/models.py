import os
import time
from datetime import date, datetime
from typing import Literal
from uuid import UUID

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.ext.asyncio import AsyncAttrs
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

UserRole = Literal["student", "agent", "admin"]
UserStatus = Literal["active", "suspended"]
UnitStatus = Literal["draft", "published", "paused", "rented", "archived"]
GenderPolicy = Literal["mixed", "female", "male"]


def uuid7() -> UUID:
    timestamp_ms = time.time_ns() // 1_000_000
    rand_bytes = os.urandom(10)
    raw = bytearray(16)
    raw[0:6] = timestamp_ms.to_bytes(6, "big")
    raw[6:16] = rand_bytes
    raw[6] = (raw[6] & 0x0F) | 0x70
    raw[8] = (raw[8] & 0x3F) | 0x80
    return UUID(bytes=bytes(raw))


class Base(AsyncAttrs, DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("role IN ('student', 'agent', 'admin')", name="ck_users_role"),
        CheckConstraint("status IN ('active', 'suspended')", name="ck_users_status"),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid7)
    clerk_user_id: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    role: Mapped[UserRole] = mapped_column(String(32), nullable=False)
    email: Mapped[str] = mapped_column(String(320), unique=True, nullable=False)
    status: Mapped[UserStatus] = mapped_column(
        String(32),
        default="active",
        server_default=text("'active'"),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    student_profile: Mapped["StudentProfile | None"] = relationship(
        back_populates="user",
        uselist=False,
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    agent_profile: Mapped["AgentProfile | None"] = relationship(
        back_populates="user",
        uselist=False,
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class StudentProfile(Base):
    __tablename__ = "student_profiles"
    __table_args__ = (
        CheckConstraint(
            "budget_min_sen >= 0 AND budget_max_sen >= budget_min_sen",
            name="ck_student_profiles_budget_nonneg",
        ),
        CheckConstraint("lease_months >= 1", name="ck_student_profiles_lease_pos"),
    )

    user_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    )
    university: Mapped[str] = mapped_column(String(120), nullable=False)
    budget_min_sen: Mapped[int] = mapped_column(Integer, nullable=False)
    budget_max_sen: Mapped[int] = mapped_column(Integer, nullable=False)
    move_in_date: Mapped[date] = mapped_column(Date, nullable=False)
    lease_months: Mapped[int] = mapped_column(Integer, nullable=False)
    matchable: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        server_default=text("true"),
        nullable=False,
    )
    phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    prefs: Mapped[dict[str, object]] = mapped_column(
        JSONB,
        default=dict,
        server_default=text("'{}'::jsonb"),
        nullable=False,
    )

    user: Mapped[User] = relationship(back_populates="student_profile")


class AgentProfile(Base):
    __tablename__ = "agent_profiles"

    user_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    )
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    agency_name: Mapped[str] = mapped_column(String(160), nullable=False)
    ren_number: Mapped[str] = mapped_column(String(64), nullable=False)
    phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    whatsapp: Mapped[str | None] = mapped_column(String(32), nullable=True)
    office_hours: Mapped[str | None] = mapped_column(String(120), nullable=True)
    phone_enabled: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        server_default=text("true"),
        nullable=False,
    )
    whatsapp_enabled: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        server_default=text("true"),
        nullable=False,
    )
    email_enabled: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        server_default=text("true"),
        nullable=False,
    )
    contact_enabled: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        server_default=text("true"),
        nullable=False,
    )
    verified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        index=True,
    )

    user: Mapped[User] = relationship(back_populates="agent_profile")
    properties: Mapped[list["Property"]] = relationship(
        back_populates="agent",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class Property(Base):
    __tablename__ = "properties"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid7)
    agent_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("agent_profiles.user_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    area: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    address_private: Mapped[str] = mapped_column(String(255), nullable=False)
    lat: Mapped[float] = mapped_column(Float, nullable=False)
    lng: Mapped[float] = mapped_column(Float, nullable=False)
    verified: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default=text("false"),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    agent: Mapped[AgentProfile] = relationship(back_populates="properties")
    units: Mapped[list["Unit"]] = relationship(
        back_populates="property",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class Unit(Base):
    __tablename__ = "units"
    __table_args__ = (
        Index("ix_units_status_rent_sen", "status", "rent_sen"),
        CheckConstraint("rent_sen > 0", name="ck_units_rent_pos"),
        CheckConstraint("deposit_months >= 0", name="ck_units_deposit_nonneg"),
        CheckConstraint("min_lease_months >= 1", name="ck_units_lease_pos"),
        CheckConstraint(
            "gender_policy IN ('mixed', 'female', 'male')",
            name="ck_units_gender_policy",
        ),
        CheckConstraint(
            "status IN ('draft', 'published', 'paused', 'rented', 'archived')",
            name="ck_units_status",
        ),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid7)
    property_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("properties.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    rent_sen: Mapped[int] = mapped_column(Integer, nullable=False)
    deposit_months: Mapped[int] = mapped_column(
        Integer,
        default=2,
        server_default=text("2"),
        nullable=False,
    )
    available_from: Mapped[date] = mapped_column(Date, nullable=False)
    min_lease_months: Mapped[int] = mapped_column(
        Integer,
        default=6,
        server_default=text("6"),
        nullable=False,
    )
    gender_policy: Mapped[GenderPolicy] = mapped_column(String(32), nullable=False)
    status: Mapped[UnitStatus] = mapped_column(
        String(32),
        default="draft",
        server_default=text("'draft'"),
        nullable=False,
    )
    amenities: Mapped[dict[str, object]] = mapped_column(
        JSONB,
        default=dict,
        server_default=text("'{}'::jsonb"),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    property: Mapped[Property] = relationship(back_populates="units")
    photos: Mapped[list["UnitPhoto"]] = relationship(
        back_populates="unit",
        order_by="UnitPhoto.position",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class UnitPhoto(Base):
    __tablename__ = "unit_photos"
    __table_args__ = (
        UniqueConstraint("unit_id", "position", name="uq_unit_photos_unit_position"),
        CheckConstraint("position >= 1", name="ck_unit_photos_position_pos"),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid7)
    unit_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("units.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    url: Mapped[str] = mapped_column(String(500), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)

    unit: Mapped[Unit] = relationship(back_populates="photos")
