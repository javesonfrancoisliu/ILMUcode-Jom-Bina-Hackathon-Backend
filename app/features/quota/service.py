from typing import Literal

from pydantic import BaseModel
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.features.units import get_owned_unit
from app.shared import AppError, Property, Unit, UnitPhoto


class PublishUnitOut(BaseModel):
    status: Literal["published"]
    used: int
    limit: int


async def publish_unit_in_tx(
    db: AsyncSession,
    unit_id: str,
    agent_user_id: str,
    listing_limit: int,
    *,
    allow_paused: bool = False,
) -> tuple[PublishUnitOut, str]:
    await db.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:agent_id))"),
        {"agent_id": agent_user_id},
    )
    unit = await get_owned_unit(db, unit_id, agent_user_id)
    previous_status = unit.status
    used_raw = await db.scalar(
        select(func.count(Unit.id))
        .join(Property, Property.id == Unit.property_id)
        .where(Property.agent_id == agent_user_id, Unit.status == "published")
    )
    used = int(used_raw or 0)
    if unit.status == "published":
        return PublishUnitOut(status="published", used=used, limit=listing_limit), previous_status
    allowed_sources = {"draft", "paused"} if allow_paused else {"draft"}
    if unit.status not in allowed_sources:
        raise AppError(
            status_code=409,
            code="CONFLICT",
            message=f"Cannot publish a unit with status '{unit.status}'.",
            details={"status": unit.status},
        )
    photos_count_raw = await db.scalar(
        select(func.count(UnitPhoto.id)).where(UnitPhoto.unit_id == unit.id)
    )
    photos_count = int(photos_count_raw or 0)
    if photos_count < 3:
        raise AppError(
            status_code=422,
            code="VALIDATION_ERROR",
            message="Unit requires at least 3 photos to publish.",
            details={"min_photos": 3, "photos_count": photos_count},
        )
    if used >= listing_limit:
        raise AppError(
            status_code=402,
            code="LISTING_LIMIT_REACHED",
            message=f"Free plan allows {listing_limit} active listings.",
            details={
                "limit": listing_limit,
                "used": used,
                "upgrade_url": "/agent/billing",
            },
        )
    unit.status = "published"
    await db.flush()
    return PublishUnitOut(status="published", used=used + 1, limit=listing_limit), previous_status


async def publish_unit(
    db: AsyncSession,
    unit_id: str,
    agent_user_id: str,
    listing_limit: int,
    *,
    allow_paused: bool = False,
) -> PublishUnitOut:
    async with db.begin():
        out, _ = await publish_unit_in_tx(
            db,
            unit_id,
            agent_user_id,
            listing_limit,
            allow_paused=allow_paused,
        )
        return out
