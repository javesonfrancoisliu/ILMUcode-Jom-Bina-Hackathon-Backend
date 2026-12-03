from typing import Literal

from app.models import (
    AgentProfile,
    Base,
    MatchBundle,
    MatchRun,
    Property,
    StudentProfile,
    Unit,
    UnitPhoto,
    User,
)
from app.models.base import new_id, utcnow

UserRole = Literal["student", "agent", "admin"]
UserStatus = Literal["active", "suspended", "deleted"]
UnitStatus = Literal["draft", "published", "paused", "rented", "archived"]
GenderPolicy = Literal["any", "female", "male"]

__all__ = [
    "AgentProfile",
    "Base",
    "GenderPolicy",
    "MatchBundle",
    "MatchRun",
    "Property",
    "StudentProfile",
    "Unit",
    "UnitPhoto",
    "UnitStatus",
    "User",
    "UserRole",
    "UserStatus",
    "new_id",
    "utcnow",
]
