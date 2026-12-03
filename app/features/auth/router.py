from typing import Annotated, cast

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.features.auth.dependencies import get_current_user
from app.shared import User, UserRole, UserStatus

auth_router = APIRouter(tags=["auth"])


class MeOut(BaseModel):
    id: str
    role: UserRole
    email: str
    status: UserStatus


@auth_router.get("/me", response_model=MeOut)
async def get_me(
    current_user: Annotated[User, Depends(get_current_user)],
) -> MeOut:
    return MeOut(
        id=current_user.id,
        role=cast(UserRole, current_user.role),
        email=current_user.email,
        status=cast(UserStatus, current_user.status),
    )
