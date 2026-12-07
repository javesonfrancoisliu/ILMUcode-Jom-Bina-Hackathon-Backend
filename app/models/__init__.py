"""Import every model so ``Base.metadata`` is complete."""

from app.models.base import Base
from app.models.billing import CreditEntry, Plan, Subscription
from app.models.chat import ChatMessage, ChatSession
from app.models.contact import ContactRequest
from app.models.inquiry import Inquiry, InquiryMessage, Quote
from app.models.match import MatchBundle, MatchRun
from app.models.property import Property, Unit, UnitPhoto
from app.models.university import University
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
    "ChatMessage",
    "ChatSession",
    "ContactRequest",
    "Inquiry",
    "InquiryMessage",
    "Quote",
    "University",
    "Plan",
    "Subscription",
    "CreditEntry",
]
