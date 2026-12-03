"""Request and response shapes for match follow-up chat."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ChatRequest(BaseModel):
    """Payload for one chat turn."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    message: str = Field(min_length=1, max_length=2000)
    session_id: str | None = Field(default=None, max_length=48)


class ChatReplyOut(BaseModel):
    """Assistant reply for one chat turn."""

    session_id: str
    reply: str
    suggestions: list[str] = Field(default_factory=list)
    citations: list[str] = Field(default_factory=list)
    fallback: bool = False


class ChatMessageOut(BaseModel):
    """One persisted chat message."""

    message_id: str
    role: Literal["user", "assistant"]
    content: str
    citations: list[str] = Field(default_factory=list)
    created_at: datetime


class ChatHistoryOut(BaseModel):
    """Ordered history for one chat session."""

    session_id: str
    run_id: str
    messages: list[ChatMessageOut]


__all__ = [
    "ChatHistoryOut",
    "ChatMessageOut",
    "ChatReplyOut",
    "ChatRequest",
]
