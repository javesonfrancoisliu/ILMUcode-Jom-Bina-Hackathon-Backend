"""HTTP routes for the authenticated agent's profile."""

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.features.agent_profile.schemas import AgentProfileOut, AgentProfileUpdate
from app.features.agent_profile.service import (
    get_or_create_agent_profile,
    update_agent_profile,
)
from app.features.auth import require_role
from app.shared import User, get_db

agent_profile_router = APIRouter(prefix="/me/agent-profile", tags=["agent-profile"])


@agent_profile_router.get("", response_model=AgentProfileOut)
async def get_my_agent_profile(
    agent: Annotated[User, Depends(require_role("agent"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> AgentProfileOut:
    """Return my agent profile."""
    profile = await get_or_create_agent_profile(db, agent)
    return AgentProfileOut.model_validate(profile)


@agent_profile_router.put("", response_model=AgentProfileOut)
@agent_profile_router.patch("", response_model=AgentProfileOut)
async def update_my_agent_profile(
    payload: AgentProfileUpdate,
    agent: Annotated[User, Depends(require_role("agent"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> AgentProfileOut:
    """Update my agent profile."""
    profile = await update_agent_profile(db, agent, payload)
    return AgentProfileOut.model_validate(profile)
