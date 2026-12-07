"""Query the universities directory."""

from sqlalchemy import Text, cast, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.shared import University

LIKE_ESCAPE = "\\"


def _like_pattern(term: str) -> str:
    """Return a contains-pattern with LIKE wildcards escaped."""
    escaped = (
        term.replace(LIKE_ESCAPE, LIKE_ESCAPE * 2)
        .replace("%", f"{LIKE_ESCAPE}%")
        .replace("_", f"{LIKE_ESCAPE}_")
    )
    return f"%{escaped}%"


async def list_universities(
    db: AsyncSession,
    *,
    query: str | None,
    university_type: str | None,
    limit: int,
) -> list[University]:
    """Return universities filtered by search text and type, ordered by name."""
    stmt = select(University).order_by(University.name).limit(limit)
    if university_type:
        stmt = stmt.where(University.type == university_type)
    term = (query or "").strip()
    if term:
        pattern = _like_pattern(term)
        stmt = stmt.where(
            or_(
                University.name.ilike(pattern, escape=LIKE_ESCAPE),
                University.short_name.ilike(pattern, escape=LIKE_ESCAPE),
                cast(University.aliases, Text).ilike(pattern, escape=LIKE_ESCAPE),
            )
        )
    return list((await db.scalars(stmt)).all())


__all__ = ["list_universities"]
