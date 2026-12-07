"""Read and update the authenticated student's profile."""

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.features.student_profile.schemas import StudentProfileUpdate
from app.models import StudentProfile
from app.services.universities import load_directory
from app.shared import AppError, User, utcnow


async def get_or_create_student_profile(db: AsyncSession, user: User) -> StudentProfile:
    """Return the student profile, creating a blank one if needed."""
    user_id = user.id
    profile = await db.get(StudentProfile, user_id)
    if profile is None:
        profile = StudentProfile(user_id=user_id)
        db.add(profile)
        try:
            await db.commit()
            await db.refresh(profile)
        except IntegrityError:
            await db.rollback()
            profile = await db.get(StudentProfile, user_id)
            if profile is None:
                raise
    return profile


async def update_student_profile(
    db: AsyncSession,
    user: User,
    payload: StudentProfileUpdate,
) -> StudentProfile:
    """Apply a partial student-profile update and validate budget order."""
    profile = await get_or_create_student_profile(db, user)
    changes = payload.model_dump(exclude_unset=True)
    full_name_update = changes.pop("full_name", None)
    has_full_name_update = "full_name" in payload.model_fields_set
    db_user = await db.get(User, user.id) if has_full_name_update else None
    for field, value in changes.items():
        if field in ("prefs", "matchable") and value is None:
            continue
        if field == "prefs" and isinstance(value, dict):
            existing_prefs = dict(profile.prefs or {})
            if "gender" not in value and existing_prefs.get("gender") is not None:
                value = {**value, "gender": existing_prefs["gender"]}
        if field == "university" and isinstance(value, str) and value:
            resolved = (await load_directory(db)).resolve(value)
            if resolved is not None:
                value = resolved.name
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
    name_changed = False
    if db_user is not None and has_full_name_update:
        normalized_full_name = (
            full_name_update.strip() or None
            if isinstance(full_name_update, str)
            else None
        )
        if db_user.full_name != normalized_full_name:
            db_user.full_name = normalized_full_name
            user.full_name = normalized_full_name
            name_changed = True
    if changes or name_changed:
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
