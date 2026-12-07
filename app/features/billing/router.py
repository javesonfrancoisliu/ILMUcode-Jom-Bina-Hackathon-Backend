from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.features.auth import require_role
from app.shared import Property, Unit, User, get_app_settings, get_db

billing_router = APIRouter(prefix="/billing", tags=["billing"])


class BillingPlanOut(BaseModel):
    plan_id: Literal["free"]
    listing_limit: int
    used: int
    quote_allowance: int


@billing_router.get("/plan", response_model=BillingPlanOut)
async def get_billing_plan(
    request: Request,
    agent_user: Annotated[User, Depends(require_role("agent"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> BillingPlanOut:
    settings = get_app_settings(request)
    used = await db.scalar(
        select(func.count())
        .select_from(Unit)
        .join(Property, Unit.property_id == Property.id)
        .where(Property.agent_id == agent_user.id, Unit.status == "published")
    )
    return BillingPlanOut(
        plan_id="free",
        listing_limit=settings.free_listing_limit,
        used=int(used or 0),
        quote_allowance=settings.free_quote_allowance,
    )
