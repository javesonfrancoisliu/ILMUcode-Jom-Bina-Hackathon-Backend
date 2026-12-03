from sqlalchemy.ext.asyncio import AsyncSession

from app.features.agent_profile.schemas import AgentProfileUpdate
from app.models import AgentProfile
from app.shared import User, utcnow


async def get_or_create_agent_profile(db: AsyncSession, user: User) -> AgentProfile:
    profile = await db.get(AgentProfile, user.id)
    if profile is None:
        profile = AgentProfile(user_id=user.id)
        db.add(profile)
        await db.commit()
        await db.refresh(profile)
    return profile


async def update_agent_profile(
    db: AsyncSession,
    user: User,
    payload: AgentProfileUpdate,
) -> AgentProfile:
    profile = await get_or_create_agent_profile(db, user)
    changes = payload.model_dump(exclude_unset=True)
    for field, value in changes.items():
        setattr(profile, field, value)
    if changes:
        profile.updated_at = utcnow()
        await db.commit()
        await db.refresh(profile)
    return profile
