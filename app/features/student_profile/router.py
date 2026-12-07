"""HTTP routes for the authenticated student's profile."""

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.features.auth import require_role
from app.features.student_profile.schemas import (
    StudentProfileOut,
    StudentProfileUpdate,
    StudentVisibilityUpdate,
)
from app.features.student_profile.service import (
    get_or_create_student_profile,
    update_student_profile,
    update_student_visibility,
)
from app.shared import User, get_db

student_profile_router = APIRouter(prefix="/me/profile", tags=["student-profile"])


@student_profile_router.get("", response_model=StudentProfileOut)
async def get_my_student_profile(
    student: Annotated[User, Depends(require_role("student"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> StudentProfileOut:
    """Return my student profile."""
    profile = await get_or_create_student_profile(db, student)
    return StudentProfileOut.model_validate(profile).model_copy(
        update={"full_name": student.full_name}
    )


@student_profile_router.put("", response_model=StudentProfileOut)
@student_profile_router.patch("", response_model=StudentProfileOut)
async def update_my_student_profile(
    payload: StudentProfileUpdate,
    student: Annotated[User, Depends(require_role("student"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> StudentProfileOut:
    """Update my student profile."""
    profile = await update_student_profile(db, student, payload)
    return StudentProfileOut.model_validate(profile).model_copy(
        update={"full_name": student.full_name}
    )


@student_profile_router.patch("/visibility", response_model=StudentProfileOut)
async def update_my_student_visibility(
    payload: StudentVisibilityUpdate,
    student: Annotated[User, Depends(require_role("student"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> StudentProfileOut:
    """Update my student visibility."""
    profile = await update_student_visibility(db, student, payload.matchable)
    return StudentProfileOut.model_validate(profile).model_copy(
        update={"full_name": student.full_name}
    )
