"""Student profile feature re-exports."""

from app.features.student_profile.router import student_profile_router
from app.features.student_profile.schemas import (
    StudentProfileOut,
    StudentProfileUpdate,
    StudentVisibilityUpdate,
)

__all__ = [
    "StudentProfileOut",
    "StudentProfileUpdate",
    "StudentVisibilityUpdate",
    "student_profile_router",
]
