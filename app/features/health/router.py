from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel

health_router = APIRouter(tags=["system"])
stats_router = APIRouter(tags=["system"])


class HealthOut(BaseModel):
    status: Literal["ok"]


class PublicStatsOut(BaseModel):
    units_count: int
    agents_count: int


@health_router.get("/healthz", response_model=HealthOut)
async def healthz() -> HealthOut:
    return HealthOut(status="ok")


@stats_router.get("/stats/public", response_model=PublicStatsOut)
async def public_stats() -> PublicStatsOut:
    return PublicStatsOut(units_count=0, agents_count=0)
