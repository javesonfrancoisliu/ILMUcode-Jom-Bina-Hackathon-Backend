"""Request and response shapes for contact requests."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel

ContactStatus = Literal["new", "contacted", "closed"]
ContactActionStatus = Literal["contacted", "closed"]


class ContactRequestCreate(BaseModel):
    """Payload for requesting an agent's contact details."""
    share_phone: bool = False


class ContactCard(BaseModel):
    """Revealed contact details returned to the student."""
    request_id: str
    agent_name: str | None = None
    agency: str | None = None
    ren: str | None = None
    phone: str | None = None
    whatsapp: str | None = None
    email: str | None = None
    hours: str | None = None
    created_at: datetime


class ContactRequestOut(BaseModel):
    """Contact inbox item shown to the agent."""
    request_id: str
    status: ContactStatus
    unit_id: str
    unit_title: str | None = None
    rent_sen: int
    share_phone: bool
    student_name: str | None = None
    student_university: str | None = None
    student_phone: str | None = None
    created_at: datetime
    contacted_at: datetime | None = None
    closed_at: datetime | None = None


class ContactStatusUpdate(BaseModel):
    """Payload for moving a contact request through its statuses."""
    status: ContactActionStatus


class ContactStatusOut(BaseModel):
    """Contact request returned after a status update."""
    request_id: str
    status: ContactStatus
    contacted_at: datetime | None = None
    closed_at: datetime | None = None


__all__ = [
    "ContactActionStatus",
    "ContactCard",
    "ContactRequestCreate",
    "ContactRequestOut",
    "ContactStatus",
    "ContactStatusOut",
    "ContactStatusUpdate",
]
