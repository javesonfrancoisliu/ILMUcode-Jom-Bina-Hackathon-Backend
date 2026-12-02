from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.features.auth import require_role
from app.features.quota.service import PublishUnitOut, publish_unit
from app.shared import User, get_app_settings, get_db

quota_router = APIRouter(tags=["quota"])


@quota_router.post("/units/{unit_id}/publish", response_model=PublishUnitOut)
async def publish_unit_endpoint(
    unit_id: UUID,
    request: Request,
    current_user: Annotated[User, Depends(require_role("agent"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> PublishUnitOut:
    settings = get_app_settings(request)
    return await publish_unit(
        db=db,
        unit_id=unit_id,
        agent_user_id=current_user.id,
        listing_limit=settings.free_listing_limit,
    )
