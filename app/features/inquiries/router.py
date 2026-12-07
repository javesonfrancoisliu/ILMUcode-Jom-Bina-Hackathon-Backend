"""HTTP routes for inquiries, quotes and agent quota."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.features.auth import require_role
from app.features.inquiries.schemas import (
    AgentInquiryOut,
    AgentQuotaOut,
    InquiryCreate,
    InquiryMessageCreate,
    InquiryMessageOut,
    InquiryOut,
    QuoteCreate,
    QuoteOut,
    StudentInquiryOut,
)
from app.features.inquiries.service import (
    create_inquiry,
    create_inquiry_message,
    create_quote,
    get_agent_quota,
    list_agent_inquiries,
    list_student_inquiries,
)
from app.shared import CursorPage, User, get_db

inquiry_router = APIRouter(tags=["inquiries"])


@inquiry_router.get("/inquiries", response_model=CursorPage[StudentInquiryOut])
async def list_student_inquiries_route(
    student: Annotated[User, Depends(require_role("student"))],
    db: Annotated[AsyncSession, Depends(get_db)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    cursor: str | None = None,
) -> CursorPage[StudentInquiryOut]:
    return await list_student_inquiries(
        db,
        student_id=student.id,
        limit=limit,
        cursor=cursor,
    )


@inquiry_router.post("/inquiries", response_model=InquiryOut, status_code=201)
async def create_inquiry_route(
    payload: InquiryCreate,
    student: Annotated[User, Depends(require_role("student"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> InquiryOut:
    """Create an inquiry for a published unit."""
    return await create_inquiry(db, student, payload)


@inquiry_router.get("/agent/inquiries", response_model=CursorPage[AgentInquiryOut])
async def list_agent_inquiries_route(
    agent: Annotated[User, Depends(require_role("agent"))],
    db: Annotated[AsyncSession, Depends(get_db)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    cursor: str | None = None,
) -> CursorPage[AgentInquiryOut]:
    """List the owning agent's inquiry inbox."""
    return await list_agent_inquiries(
        db,
        agent_id=agent.id,
        limit=limit,
        cursor=cursor,
    )


@inquiry_router.get("/agent/quota", response_model=AgentQuotaOut)
async def get_agent_quota_route(
    agent: Annotated[User, Depends(require_role("agent"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> AgentQuotaOut:
    """Return the agent's plan and remaining quote credits."""
    return await get_agent_quota(db, agent.id)


@inquiry_router.post(
    "/inquiries/{inquiry_id}/quotes",
    response_model=QuoteOut,
    status_code=201,
)
async def create_quote_route(
    inquiry_id: str,
    payload: QuoteCreate,
    agent: Annotated[User, Depends(require_role("agent"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> QuoteOut:
    """Send a quote and spend one credit."""
    return await create_quote(db, agent, inquiry_id, payload)


@inquiry_router.post(
    "/inquiries/{inquiry_id}/messages",
    response_model=InquiryMessageOut,
    status_code=201,
)
async def create_inquiry_message_route(
    inquiry_id: str,
    payload: InquiryMessageCreate,
    current_user: Annotated[User, Depends(require_role("student", "agent"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> InquiryMessageOut:
    return await create_inquiry_message(db, current_user, inquiry_id, payload)
