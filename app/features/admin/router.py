from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.features.admin.service import (
    AdminListingOut,
    AgentVerificationOut,
    ListingModerationIn,
    VerificationDecisionIn,
    decide_verification,
    list_listings,
    list_verifications,
    moderate_listing,
)
from app.features.auth import require_role
from app.shared import CursorPage, UnitStatus, User, get_app_settings, get_db

admin_router = APIRouter(prefix="/admin", tags=["admin"])


@admin_router.get("/verifications", response_model=CursorPage[AgentVerificationOut])
async def get_verifications(
    _: Annotated[User, Depends(require_role("admin"))],
    db: Annotated[AsyncSession, Depends(get_db)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    cursor: str | None = None,
) -> CursorPage[AgentVerificationOut]:
    return await list_verifications(db, limit=limit, cursor=cursor)


@admin_router.patch("/verifications/{agent_user_id}", response_model=AgentVerificationOut)
async def patch_verification(
    agent_user_id: UUID,
    payload: VerificationDecisionIn,
    admin_user: Annotated[User, Depends(require_role("admin"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> AgentVerificationOut:
    return await decide_verification(
        db,
        actor_id=admin_user.id,
        agent_user_id=agent_user_id,
        approved=payload.approved,
        note=payload.note,
    )


@admin_router.get("/listings", response_model=CursorPage[AdminListingOut])
async def get_listings(
    _: Annotated[User, Depends(require_role("admin"))],
    db: Annotated[AsyncSession, Depends(get_db)],
    status: UnitStatus | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    cursor: str | None = None,
) -> CursorPage[AdminListingOut]:
    return await list_listings(db, status=status, limit=limit, cursor=cursor)


@admin_router.patch("/listings/{unit_id}", response_model=AdminListingOut)
async def patch_listing(
    unit_id: UUID,
    payload: ListingModerationIn,
    request: Request,
    admin_user: Annotated[User, Depends(require_role("admin"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> AdminListingOut:
    settings = get_app_settings(request)
    return await moderate_listing(
        db,
        actor_id=admin_user.id,
        unit_id=unit_id,
        status=payload.status,
        note=payload.note,
        listing_limit=settings.free_listing_limit,
    )
