from typing import Annotated, Literal, cast

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.features.auth.dependencies import get_current_user
from app.shared import AgentProfile, AppError, User, UserRole, UserStatus, get_db

auth_router = APIRouter(tags=["auth"])


class MeOut(BaseModel):
    id: str
    role: UserRole
    email: str
    status: UserStatus


class RoleSelectIn(BaseModel):
    role: Literal["student", "agent"]


def _to_me_out(user: User) -> MeOut:
    return MeOut(
        id=user.id,
        role=cast(UserRole, user.role),
        email=user.email,
        status=cast(UserStatus, user.status),
    )


@auth_router.get("/me", response_model=MeOut)
async def get_me(
    current_user: Annotated[User, Depends(get_current_user)],
) -> MeOut:
    return _to_me_out(current_user)


@auth_router.post("/me/role", response_model=MeOut)
async def select_my_role(
    payload: RoleSelectIn,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> MeOut:
    if current_user.role == "admin":
        raise AppError(
            status_code=403,
            code="FORBIDDEN",
            message="Admin role cannot be changed.",
        )
    db_user = await db.get(User, current_user.id)
    if db_user is None:
        raise AppError(
            status_code=404,
            code="NOT_FOUND",
            message="User not found.",
        )
    db_user.role = payload.role
    if payload.role == "agent":
        existing_profile = await db.get(AgentProfile, db_user.id)
        if existing_profile is None:
            db.add(AgentProfile(user_id=db_user.id))
    await db.commit()
    await db.refresh(db_user)
    return _to_me_out(db_user)
