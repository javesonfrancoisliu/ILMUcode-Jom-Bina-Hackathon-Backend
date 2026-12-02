"""Import every model so ``Base.metadata`` is complete."""

from app.models.base import Base
from app.models.match import MatchBundle, MatchRun
from app.models.property import Property, Unit, UnitPhoto
from app.models.user import AgentProfile, StudentProfile, User

__all__ = [
    "Base",
    "User",
    "StudentProfile",
    "AgentProfile",
    "Property",
    "Unit",
    "UnitPhoto",
    "MatchRun",
    "MatchBundle",
]
