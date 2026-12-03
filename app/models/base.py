"""Declarative base and shared helpers."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """Declarative base for all SQLAlchemy models."""
    pass


def new_id(prefix: str) -> str:
    """Prefixed, URL-safe id matching the docs (e.g. ``mr_1f2c...``)."""
    return f"{prefix}_{uuid4().hex}"


def utcnow() -> datetime:
    """Return the current UTC time."""
    return datetime.now(UTC)
