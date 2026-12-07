"""Public HTTP routes for the universities directory."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.features.universities.schemas import UniversityOut
from app.features.universities.service import list_universities
from app.shared import get_db

universities_router = APIRouter(tags=["universities"])


@universities_router.get("/universities", response_model=list[UniversityOut])
async def list_universities_route(
    db: Annotated[AsyncSession, Depends(get_db)],
    q: Annotated[str | None, Query(max_length=80)] = None,
    university_type: Annotated[
        Literal["public", "private", "foreign_branch"] | None,
        Query(alias="type"),
    ] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 500,
) -> list[UniversityOut]:
    """List universities, optionally filtered by search text or type."""
    rows = await list_universities(
        db, query=q, university_type=university_type, limit=limit
    )
    return [UniversityOut.model_validate(row) for row in rows]
