"""Session ownership, message persistence and reply safety for chat."""

from __future__ import annotations

import logging
from typing import Literal, cast

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.features.chat.schemas import (
    ChatHistoryOut,
    ChatMessageOut,
    ChatReplyOut,
    ChatRequest,
)
from app.features.matches.service import get_run_for_student
from app.models import ChatMessage, ChatSession, MatchRun, User
from app.services.matching.chat import (
    chat_with_llm,
    fallback_chat_reply,
    sanitize_chat_reply,
)
from app.shared import AppError, Settings, utcnow

logger = logging.getLogger(__name__)


async def get_session_for_student(
    db: AsyncSession,
    session_id: str,
    student_id: str,
) -> ChatSession | None:
    """Return a chat session only when it belongs to the student."""
    session: ChatSession | None = await db.scalar(
        select(ChatSession).where(
            ChatSession.id == session_id,
            ChatSession.student_id == student_id,
        )
    )
    return session


async def get_or_create_session(
    db: AsyncSession,
    student_id: str,
    run: MatchRun,
) -> ChatSession:
    """Return the student's session for this run, creating it if needed."""
    session = await db.scalar(
        select(ChatSession).where(
            ChatSession.student_id == student_id,
            ChatSession.run_id == run.id,
        )
    )
    if session is not None:
        return session

    context = run.context or {}
    if not context.get("units"):
        raise AppError(
            status_code=409,
            code="CHAT_CONTEXT_MISSING",
            message="This run has no chat context. Refresh the match first.",
        )

    session = ChatSession(
        student_id=student_id,
        run_id=run.id,
        context=context,
    )
    db.add(session)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        session = await db.scalar(
            select(ChatSession).where(
                ChatSession.student_id == student_id,
                ChatSession.run_id == run.id,
            )
        )
        if session is None:
            raise
    else:
        await db.refresh(session)
    return session


async def _history(
    db: AsyncSession,
    session_id: str,
    limit: int,
) -> list[dict[str, str]]:
    rows = (
        await db.scalars(
            select(ChatMessage)
            .where(ChatMessage.session_id == session_id)
            .order_by(ChatMessage.created_at.desc())
            .limit(limit)
        )
    ).all()
    return [
        {"role": row.role, "content": row.content} for row in reversed(rows)
    ]


def _message_out(row: ChatMessage) -> ChatMessageOut:
    return ChatMessageOut(
        message_id=row.id,
        role=cast(Literal["user", "assistant"], row.role),
        content=row.content,
        citations=list(row.citations or []),
        created_at=row.created_at,
    )


async def send_chat_message(
    db: AsyncSession,
    student: User,
    run_id: str,
    payload: ChatRequest,
    settings: Settings,
) -> ChatReplyOut:
    """Run one chat turn, persist both messages and return the reply."""
    run = await get_run_for_student(db, run_id, student.id)
    if run is None:
        raise AppError(
            status_code=404,
            code="NOT_FOUND",
            message="Match run not found.",
        )
    if run.status != "complete":
        raise AppError(
            status_code=409,
            code="CHAT_NOT_READY",
            message="Complete onboarding and finish a match run before chatting.",
        )

    if payload.session_id:
        session = await get_session_for_student(db, payload.session_id, student.id)
        if session is None or session.run_id != run.id:
            raise AppError(
                status_code=404,
                code="NOT_FOUND",
                message="Chat session not found.",
            )
    else:
        session = await get_or_create_session(db, student.id, run)

    count = await db.scalar(
        select(func.count())
        .select_from(ChatMessage)
        .where(ChatMessage.session_id == session.id)
    )
    if int(count or 0) >= settings.chat_max_messages_per_session:
        raise AppError(
            status_code=429,
            code="CHAT_LIMIT_REACHED",
            message="This chat reached its message limit.",
            details={"limit": settings.chat_max_messages_per_session},
        )

    history = await _history(db, session.id, settings.chat_max_history)
    db.add(
        ChatMessage(
            session_id=session.id,
            role="user",
            content=payload.message,
            citations=[],
        )
    )

    output, tokens, failure = await chat_with_llm(
        session.context,
        history,
        payload.message,
        settings,
    )
    if output is None:
        reply = fallback_chat_reply(session.context)
        suggestions: list[str] = []
        citations: list[str] = []
        fallback = True
        logger.warning(
            "chat LLM unavailable: session_id=%s failure=%s tokens=%s",
            session.id,
            failure,
            tokens,
        )
    else:
        reply = sanitize_chat_reply(
            output.reply,
            session.context,
            settings.chat_max_reply_chars,
        )
        fallback = reply != output.reply
        suggestions = [] if fallback else output.suggestions
        citations = [] if fallback else output.citations
        logger.info(
            "chat turn complete: session_id=%s fallback=%s tokens=%s citations=%s",
            session.id,
            fallback,
            tokens,
            len(citations),
        )

    db.add(
        ChatMessage(
            session_id=session.id,
            role="assistant",
            content=reply,
            citations=citations,
            tokens=tokens,
        )
    )
    session.updated_at = utcnow()
    await db.commit()
    return ChatReplyOut(
        session_id=session.id,
        reply=reply,
        suggestions=suggestions,
        citations=citations,
        fallback=fallback,
    )


async def get_chat_history(
    db: AsyncSession,
    student: User,
    session_id: str,
) -> ChatHistoryOut:
    """Return the ordered message history for an owned session."""
    session = await get_session_for_student(db, session_id, student.id)
    if session is None:
        raise AppError(
            status_code=404,
            code="NOT_FOUND",
            message="Chat session not found.",
        )
    rows = (
        await db.scalars(
            select(ChatMessage)
            .where(ChatMessage.session_id == session.id)
            .order_by(ChatMessage.created_at.asc())
            .limit(200)
        )
    ).all()
    return ChatHistoryOut(
        session_id=session.id,
        run_id=session.run_id,
        messages=[_message_out(row) for row in rows],
    )
