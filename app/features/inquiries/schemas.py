"""Request and response shapes for inquiries and quotes."""

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

InquiryStatus = Literal["open", "quoted", "closed"]
InquiryMessageRole = Literal["student", "agent"]
QuoteStatus = Literal["sent", "accepted", "declined", "expired"]


class InquiryMessageCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    body: str = Field(min_length=1, max_length=1000)


class InquiryMessageOut(BaseModel):
    message_id: str
    sender_role: InquiryMessageRole
    sender_name: str
    body: str
    created_at: datetime


class InquiryCreate(BaseModel):
    """Payload for creating an inquiry."""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    unit_id: str = Field(min_length=1, max_length=48)
    intent: str = Field(default="ask", min_length=1, max_length=24)
    message: str | None = Field(default=None, max_length=1000)


class InquiryOut(BaseModel):
    """Student-facing inquiry response."""
    inquiry_id: str
    unit_id: str
    unit_title: str | None = None
    agent_id: str
    intent: str
    status: InquiryStatus
    created_at: datetime


class AgentInquiryOut(BaseModel):
    """Agent-side inquiry inbox item."""
    inquiry_id: str
    unit_id: str
    unit_title: str | None = None
    rent_sen: int
    student_id: str
    student_name: str | None = None
    student_university: str | None = None
    intent: str
    message: str | None = None
    status: InquiryStatus
    created_at: datetime
    quote_id: str | None = None
    quote_status: QuoteStatus | None = None
    messages: list[InquiryMessageOut] = Field(default_factory=list)


class QuoteCreate(BaseModel):
    """Payload for sending a quote."""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    rent_sen: int = Field(gt=0, le=2_147_483_647)
    deposit_sen: int = Field(ge=0, le=2_147_483_647)
    move_in: date | None = None
    includes: list[str] = Field(default_factory=list, max_length=20)
    expires_in_hours: int = Field(default=72, ge=1, le=168)
    note: str | None = Field(default=None, max_length=1000)


class QuoteOut(BaseModel):
    """Agent-facing quote response with remaining credits."""
    quote_id: str
    inquiry_id: str
    status: QuoteStatus
    rent_sen: int
    deposit_sen: int
    move_in: date | None = None
    includes: list[str]
    note: str | None = None
    expires_at: datetime
    created_at: datetime
    credits_remaining: int


class StudentQuoteOut(BaseModel):
    quote_id: str
    status: QuoteStatus
    rent_sen: int
    deposit_sen: int
    move_in: date | None = None
    includes: list[str]
    note: str | None = None
    expires_at: datetime
    created_at: datetime


class StudentInquiryOut(BaseModel):
    inquiry_id: str
    unit_id: str
    unit_title: str | None = None
    unit_area: str
    unit_rent_sen: int
    agent_id: str
    agent_name: str | None = None
    intent: str
    message: str | None = None
    status: InquiryStatus
    created_at: datetime
    quote: StudentQuoteOut | None = None
    messages: list[InquiryMessageOut] = Field(default_factory=list)


class AgentQuotaOut(BaseModel):
    """Agent plan and quote-credit balance."""
    plan_id: str
    quote_allowance: int
    credits_used: int
    credits_remaining: int


__all__ = [
    "AgentInquiryOut",
    "AgentQuotaOut",
    "InquiryCreate",
    "InquiryMessageCreate",
    "InquiryMessageOut",
    "InquiryMessageRole",
    "InquiryOut",
    "InquiryStatus",
    "QuoteCreate",
    "QuoteOut",
    "QuoteStatus",
    "StudentInquiryOut",
    "StudentQuoteOut",
]
