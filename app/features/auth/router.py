from typing import Annotated, Literal, cast

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.features.auth.dependencies import get_current_user
from app.shared import AgentProfile, AppError, User, UserRole, UserStatus, get_db

auth_router = APIRouter(tags=["auth"])


class MeOut(BaseModel):
    id: str
    role: UserRole
    email: str
    status: UserStatus
    role_locked: bool = False


class RoleSelectIn(BaseModel):
    role: Literal["student", "agent"]


def _to_me_out(user: User) -> MeOut:
    return MeOut(
        id=user.id,
        role=cast(UserRole, user.role),
        email=user.email,
        status=cast(UserStatus, user.status),
        role_locked=bool(user.role_locked),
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
    db_user = await db.scalar(
        select(User).where(User.id == current_user.id).with_for_update()
    )
    if db_user is None:
        raise AppError(
            status_code=404,
            code="NOT_FOUND",
            message="User not found.",
        )
    if db_user.status != "active":
        raise AppError(
            status_code=403,
            code="FORBIDDEN",
            message="Account is suspended.",
        )
    if db_user.role == "admin":
        raise AppError(
            status_code=403,
            code="FORBIDDEN",
            message="Admin role cannot be changed.",
        )
    if db_user.role_locked and payload.role != db_user.role:
        raise AppError(
            status_code=403,
            code="FORBIDDEN",
            message="Workspace role is locked once selected.",
        )
    db_user.role = payload.role
    db_user.role_locked = True
    if payload.role == "agent":
        await db.execute(
            pg_insert(AgentProfile)
            .values(user_id=db_user.id)
            .on_conflict_do_nothing(index_elements=["user_id"])
        )
    await db.commit()
    await db.refresh(db_user)
    return _to_me_out(db_user)
