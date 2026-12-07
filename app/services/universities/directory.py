"""Resolve free-text university names to canonical directory records."""

from __future__ import annotations

from collections.abc import Iterable
from typing import cast

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.university import University
from app.services.universities.catalog import (
    UniversityRecord,
    UniversityType,
    catalog_rows,
)


def normalize_name(value: str | None) -> str:
    """Lower-case, unify apostrophes and collapse whitespace."""
    cleaned = (value or "").replace("\u2019", "'").lower()
    return " ".join(cleaned.split())


class UniversityDirectory:
    """Case-insensitive lookup by name, short name or alias."""

    def __init__(self, records: Iterable[UniversityRecord]) -> None:
        self._by_key: dict[str, UniversityRecord] = {}
        for record in records:
            for known in record.names():
                key = normalize_name(known)
                if key:
                    self._by_key.setdefault(key, record)

    def resolve(self, name: str | None) -> UniversityRecord | None:
        """Return the record a typed name refers to, if any."""
        key = normalize_name(name)
        if not key:
            return None
        return self._by_key.get(key)


def _to_record(row: University) -> UniversityRecord:
    """Convert a database row into an immutable record."""
    return UniversityRecord(
        id=row.id,
        name=row.name,
        type=cast(UniversityType, row.type),
        short_name=row.short_name,
        aliases=tuple(str(alias) for alias in row.aliases),
        lat=float(row.lat) if row.lat is not None else None,
        lng=float(row.lng) if row.lng is not None else None,
    )


async def load_directory(db: AsyncSession) -> UniversityDirectory:
    """Build a directory from the ``universities`` table."""
    rows = (await db.scalars(select(University))).all()
    return UniversityDirectory(_to_record(row) for row in rows)


async def seed_university_catalog(db: AsyncSession) -> None:
    """Insert catalog rows that are missing; never overwrite stored rows."""
    await db.execute(
        pg_insert(University)
        .values(catalog_rows())
        .on_conflict_do_nothing(index_elements=["id"])
    )


__all__ = [
    "UniversityDirectory",
    "load_directory",
    "normalize_name",
    "seed_university_catalog",
]
