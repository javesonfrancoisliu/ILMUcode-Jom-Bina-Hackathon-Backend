"""Central model re-exports and shared type aliases."""

from typing import Literal

from app.models import (
    AgentProfile,
    Base,
    ChatMessage,
    ChatSession,
    ContactRequest,
    CreditEntry,
    Inquiry,
    InquiryMessage,
    MatchBundle,
    MatchRun,
    Plan,
    Property,
    Quote,
    StudentProfile,
    Subscription,
    Unit,
    UnitPhoto,
    University,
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
    "ChatMessage",
    "ChatSession",
    "ContactRequest",
    "CreditEntry",
    "GenderPolicy",
    "Inquiry",
    "InquiryMessage",
    "MatchBundle",
    "MatchRun",
    "Plan",
    "Property",
    "Quote",
    "StudentProfile",
    "Subscription",
    "Unit",
    "UnitPhoto",
    "UnitStatus",
    "University",
    "User",
    "UserRole",
    "UserStatus",
    "new_id",
    "utcnow",
]
