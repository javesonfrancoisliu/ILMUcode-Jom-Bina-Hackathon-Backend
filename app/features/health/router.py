from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.shared import AgentProfile, Unit, get_db

health_router = APIRouter(tags=["system"])
stats_router = APIRouter(tags=["system"])


class HealthOut(BaseModel):
    status: Literal["ok"]


class PublicStatsOut(BaseModel):
    units_count: int
    agents_count: int


@health_router.get("/", response_model=HealthOut, include_in_schema=False)
@health_router.head("/", include_in_schema=False)
async def root_health() -> HealthOut:
    return HealthOut(status="ok")


@health_router.get("/healthz", response_model=HealthOut)
@health_router.head("/healthz", include_in_schema=False)
async def healthz() -> HealthOut:
    return HealthOut(status="ok")


@stats_router.get("/stats/public", response_model=PublicStatsOut)
async def public_stats(
    db: Annotated[AsyncSession, Depends(get_db)],
) -> PublicStatsOut:
    units_count = await db.scalar(
        select(func.count(Unit.id)).where(Unit.status == "published")
    )
    agents_count = await db.scalar(select(func.count(AgentProfile.user_id)))
    return PublicStatsOut(
        units_count=int(units_count or 0),
        agents_count=int(agents_count or 0),
    )
