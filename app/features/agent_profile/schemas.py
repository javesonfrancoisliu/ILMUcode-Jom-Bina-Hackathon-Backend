"""Request and response shapes for the agent profile."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class AgentProfileOut(BaseModel):
    """Agent profile returned by the API."""
    model_config = ConfigDict(from_attributes=True)

    user_id: str
    display_name: str | None = None
    agency_name: str | None = None
    ren_number: str | None = None
    phone: str | None = None
    whatsapp: str | None = None
    office_hours: str | None = None
    phone_enabled: bool
    whatsapp_enabled: bool
    email_enabled: bool
    contact_enabled: bool
    verified_at: datetime | None = None
    response_time_minutes: int
    updated_at: datetime


class AgentProfileUpdate(BaseModel):
    """Partial update payload for the agent profile."""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    display_name: str | None = Field(default=None, max_length=120)
    agency_name: str | None = Field(default=None, max_length=160)
    ren_number: str | None = Field(default=None, max_length=40)
    phone: str | None = Field(default=None, max_length=32)
    whatsapp: str | None = Field(default=None, max_length=32)
    office_hours: str | None = Field(default=None, max_length=120)

    phone_enabled: bool | None = None
    whatsapp_enabled: bool | None = None
    email_enabled: bool | None = None
    contact_enabled: bool | None = None

    response_time_minutes: int | None = Field(default=None, ge=0, le=10_080)


__all__ = ["AgentProfileOut", "AgentProfileUpdate"]
