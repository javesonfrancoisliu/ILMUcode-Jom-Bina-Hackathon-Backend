"""HTTP routes for multi-turn match follow-up chat."""

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.features.auth import require_role
from app.features.chat.schemas import ChatHistoryOut, ChatReplyOut, ChatRequest
from app.features.chat.service import get_chat_history, send_chat_message
from app.shared import Settings, User, get_app_settings, get_db

chat_router = APIRouter(prefix="/matches", tags=["chat"])


@chat_router.post("/runs/{run_id}/chat", response_model=ChatReplyOut)
async def send_chat_message_route(
    run_id: str,
    payload: ChatRequest,
    student: Annotated[User, Depends(require_role("student"))],
    db: Annotated[AsyncSession, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> ChatReplyOut:
    """Run one chat turn for a completed match run."""
    return await send_chat_message(db, student, run_id, payload, settings)


@chat_router.get("/chat/{session_id}", response_model=ChatHistoryOut)
async def get_chat_history_route(
    session_id: str,
    student: Annotated[User, Depends(require_role("student"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ChatHistoryOut:
    """Return the ordered history for an owned chat session."""
    return await get_chat_history(db, student, session_id)
