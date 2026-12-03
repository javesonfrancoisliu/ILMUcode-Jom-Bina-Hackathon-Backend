"""Read and update the authenticated student's profile."""

from sqlalchemy.ext.asyncio import AsyncSession

from app.features.student_profile.schemas import StudentProfileUpdate
from app.models import StudentProfile
from app.shared import AppError, User, utcnow


async def get_or_create_student_profile(db: AsyncSession, user: User) -> StudentProfile:
    """Return the student profile, creating a blank one if needed."""
    profile = await db.get(StudentProfile, user.id)
    if profile is None:
        profile = StudentProfile(user_id=user.id)
        db.add(profile)
        await db.commit()
        await db.refresh(profile)
    return profile


async def update_student_profile(
    db: AsyncSession,
    user: User,
    payload: StudentProfileUpdate,
) -> StudentProfile:
    """Apply a partial student-profile update and validate budget order."""
    profile = await get_or_create_student_profile(db, user)
    changes = payload.model_dump(exclude_unset=True)
    for field, value in changes.items():
        if field == "prefs" and value is None:
            continue
        setattr(profile, field, value)
    if (
        profile.budget_min is not None
        and profile.budget_max is not None
        and profile.budget_min > profile.budget_max
    ):
        raise AppError(
            status_code=422,
            code="VALIDATION_ERROR",
            message="budget_min must be less than or equal to budget_max.",
            details={"budget_min": profile.budget_min, "budget_max": profile.budget_max},
        )
    if changes:
        profile.updated_at = utcnow()
        await db.commit()
        await db.refresh(profile)
    return profile


async def update_student_visibility(
    db: AsyncSession,
    user: User,
    matchable: bool,
) -> StudentProfile:
    """Toggle whether the student is matchable."""
    profile = await get_or_create_student_profile(db, user)
    profile.matchable = matchable
    profile.updated_at = utcnow()
    await db.commit()
    await db.refresh(profile)
    return profile
