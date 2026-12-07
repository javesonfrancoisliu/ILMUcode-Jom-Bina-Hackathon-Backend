"""HTTP routes for contact reveal, student cards and the agent inbox."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.features.auth import require_role
from app.features.contacts.schemas import (
    ContactCard,
    ContactRequestCreate,
    ContactRequestOut,
    ContactStatusOut,
    ContactStatusUpdate,
)
from app.features.contacts.service import (
    get_active_unit_contact_card,
    get_contact_card,
    list_agent_contact_requests,
    request_contact,
    update_contact_request_status,
)
from app.shared import CursorPage, User, get_app_settings, get_db

contact_router = APIRouter(tags=["contact"])


@contact_router.post(
    "/units/{unit_id}/contact-request",
    response_model=ContactCard,
    status_code=201,
)
async def request_unit_contact(
    unit_id: str,
    payload: ContactRequestCreate,
    request: Request,
    response: Response,
    student: Annotated[User, Depends(require_role("student"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ContactCard:
    """Reveal an agent's opted-in contact details for a published unit."""
    settings = get_app_settings(request)
    card = await request_contact(
        db,
        unit_id=unit_id,
        student=student,
        share_phone=payload.share_phone,
        enabled=settings.contact_requests_enabled,
        settings=settings,
    )
    response.headers["Cache-Control"] = "no-store"
    return card


@contact_router.get("/units/{unit_id}/contact-request", response_model=ContactCard)
async def get_my_active_unit_contact_request(
    unit_id: str,
    response: Response,
    student: Annotated[User, Depends(require_role("student"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ContactCard:
    """Return my active contact card for a unit if within cooldown."""
    card = await get_active_unit_contact_card(
        db,
        unit_id=unit_id,
        student_id=student.id,
    )
    response.headers["Cache-Control"] = "no-store"
    return card


@contact_router.get("/contact-requests/{request_id}", response_model=ContactCard)
async def get_my_contact_request(
    request_id: str,
    response: Response,
    student: Annotated[User, Depends(require_role("student"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ContactCard:
    """Return my contact request."""
    card = await get_contact_card(db, request_id=request_id, student_id=student.id)
    response.headers["Cache-Control"] = "no-store"
    return card


@contact_router.get(
    "/agent/contact-requests",
    response_model=CursorPage[ContactRequestOut],
)
async def list_my_contact_requests(
    agent: Annotated[User, Depends(require_role("agent"))],
    db: Annotated[AsyncSession, Depends(get_db)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    cursor: str | None = None,
) -> CursorPage[ContactRequestOut]:
    """List my contact requests."""
    return await list_agent_contact_requests(
        db,
        agent_id=agent.id,
        limit=limit,
        cursor=cursor,
    )


@contact_router.post(
    "/agent/contact-requests/{request_id}/status",
    response_model=ContactStatusOut,
)
async def update_my_contact_request(
    request_id: str,
    payload: ContactStatusUpdate,
    agent: Annotated[User, Depends(require_role("agent"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ContactStatusOut:
    """Update my contact request."""
    return await update_contact_request_status(
        db,
        agent_id=agent.id,
        request_id=request_id,
        status=payload.status,
    )
