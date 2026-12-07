from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.features.auth import require_role
from app.features.units.schemas import (
    AgentDashboardOut,
    AgentUnitOut,
    PhotoCreate,
    PhotoOut,
    PropertyCreate,
    PropertyOut,
    PropertyUpdate,
    PublicUnitDetail,
    PublicUnitSummary,
    UnitCreate,
    UnitOut,
    UnitRoommatesOut,
    UnitUpdate,
)
from app.features.units.service import (
    add_unit_photo,
    create_property,
    create_unit,
    get_agent_dashboard,
    get_public_unit,
    list_agent_units,
    list_public_units,
    list_unit_roommates,
    update_property,
    update_unit,
)
from app.shared import CursorPage, GenderPolicy, User, get_app_settings, get_db

units_router = APIRouter(tags=["units"])


def _get_listing_limit(request: Request) -> int:
    return get_app_settings(request).free_listing_limit


@units_router.get("/units", response_model=CursorPage[PublicUnitSummary])
async def get_public_units_route(
    db: Annotated[AsyncSession, Depends(get_db)],
    area: str | None = None,
    max_rent_sen: Annotated[int | None, Query(gt=0, le=2_147_483_647)] = None,
    gender_policy: GenderPolicy | None = None,
    available_before: date | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    cursor: str | None = None,
) -> CursorPage[PublicUnitSummary]:
    return await list_public_units(
        db,
        area=area,
        max_rent_sen=max_rent_sen,
        gender_policy=gender_policy,
        available_before=available_before,
        limit=limit,
        cursor=cursor,
    )


@units_router.get("/units/{unit_id}", response_model=PublicUnitDetail)
async def get_public_unit_route(
    unit_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> PublicUnitDetail:
    return await get_public_unit(db, unit_id)


@units_router.get("/units/{unit_id}/roommates", response_model=UnitRoommatesOut)
async def get_unit_roommates_route(
    unit_id: str,
    current_user: Annotated[User, Depends(require_role("student"))],
    db: Annotated[AsyncSession, Depends(get_db)],
    limit: Annotated[int, Query(ge=1, le=20)] = 6,
) -> UnitRoommatesOut:
    return await list_unit_roommates(
        db,
        unit_id=unit_id,
        viewer_user=current_user,
        limit=limit,
    )


@units_router.post("/properties", response_model=PropertyOut, status_code=201)
async def create_property_route(
    payload: PropertyCreate,
    current_user: Annotated[User, Depends(require_role("agent"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> PropertyOut:
    return await create_property(db, current_user, payload)


@units_router.patch("/properties/{property_id}", response_model=PropertyOut)
async def update_property_route(
    property_id: str,
    payload: PropertyUpdate,
    current_user: Annotated[User, Depends(require_role("agent"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> PropertyOut:
    return await update_property(db, property_id, current_user.id, payload)


@units_router.post("/units", response_model=UnitOut, status_code=201)
async def create_unit_route(
    payload: UnitCreate,
    current_user: Annotated[User, Depends(require_role("agent"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> UnitOut:
    return await create_unit(db, current_user.id, payload)


@units_router.patch("/units/{unit_id}", response_model=UnitOut)
async def update_unit_route(
    unit_id: str,
    payload: UnitUpdate,
    current_user: Annotated[User, Depends(require_role("agent"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> UnitOut:
    return await update_unit(db, unit_id, current_user.id, payload)


@units_router.post("/units/{unit_id}/photos", response_model=PhotoOut, status_code=201)
async def add_unit_photo_route(
    unit_id: str,
    payload: PhotoCreate,
    current_user: Annotated[User, Depends(require_role("agent"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> PhotoOut:
    return await add_unit_photo(db, unit_id, current_user.id, payload)


@units_router.get("/agent/units", response_model=CursorPage[AgentUnitOut])
async def list_agent_units_route(
    current_user: Annotated[User, Depends(require_role("agent"))],
    db: Annotated[AsyncSession, Depends(get_db)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    cursor: str | None = None,
) -> CursorPage[AgentUnitOut]:
    return await list_agent_units(db, current_user.id, limit=limit, cursor=cursor)


@units_router.get("/agent/dashboard", response_model=AgentDashboardOut)
async def get_agent_dashboard_route(
    request: Request,
    current_user: Annotated[User, Depends(require_role("agent"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> AgentDashboardOut:
    return await get_agent_dashboard(db, current_user.id, _get_listing_limit(request))
