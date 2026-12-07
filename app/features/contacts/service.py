"""Contact reveal, cooldown/cap enforcement and inbox queries."""

import base64
import binascii
import json
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from typing import cast

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.features.contacts.notifications import notify_new_contact_request
from app.features.contacts.schemas import (
    ContactCard,
    ContactRequestOut,
    ContactStatus,
    ContactStatusOut,
)
from app.models import (
    AgentProfile,
    ContactRequest,
    Property,
    StudentProfile,
    Unit,
    User,
)
from app.shared import AppError, CursorPage, Settings, format_user_display_name, utcnow

CONTACT_COOLDOWN_DAYS = 30


def _encode_cursor(created_at: datetime, item_id: str) -> str:
    """Encode a created-at/id pagination cursor."""
    payload = json.dumps(
        {"created_at": created_at.astimezone(UTC).isoformat(), "id": item_id},
        separators=(",", ":"),
    ).encode("utf-8")
    return base64.urlsafe_b64encode(payload).decode("ascii")


def _decode_cursor(cursor: str) -> tuple[datetime, str]:
    """Decode and validate a pagination cursor."""
    try:
        raw = base64.b64decode(cursor.encode("ascii"), altchars=b"-_", validate=True)
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("Invalid cursor shape")
        created_raw = data.get("created_at")
        id_raw = data.get("id")
        if (
            not isinstance(created_raw, str)
            or not isinstance(id_raw, str)
            or not id_raw
            or "\x00" in id_raw
        ):
            raise ValueError("Invalid cursor fields")
        parsed_dt = datetime.fromisoformat(created_raw)
        if parsed_dt.tzinfo is None:
            parsed_dt = parsed_dt.replace(tzinfo=UTC)
    except (ValueError, TypeError, UnicodeDecodeError, binascii.Error) as exc:
        raise AppError(
            status_code=422,
            code="VALIDATION_ERROR",
            message="Invalid pagination cursor.",
        ) from exc
    return parsed_dt, id_raw


def _card(agent: AgentProfile, agent_user: User, request: ContactRequest) -> ContactCard:
    """Build the safe contact card from agent and profile data."""
    return ContactCard(
        request_id=request.id,
        agent_name=agent.display_name or agent.agency_name,
        agency=agent.agency_name,
        ren=agent.ren_number,
        phone=agent.phone if agent.phone_enabled else None,
        whatsapp=agent.whatsapp if agent.whatsapp_enabled else None,
        email=agent_user.email if agent.email_enabled else None,
        hours=agent.office_hours,
        created_at=request.created_at,
    )


async def request_contact(
    db: AsyncSession,
    *,
    unit_id: str,
    student: User,
    share_phone: bool,
    enabled: bool,
    settings: Settings | None = None,
) -> ContactCard:
    """Create a contact request and return the reveal card."""
    if not enabled:
        raise AppError(
            status_code=403,
            code="CONTACT_REQUESTS_DISABLED",
            message="Contact requests are currently disabled.",
        )

    row = (
        await db.execute(
            select(Unit, AgentProfile, User)
            .join(Property, Unit.property_id == Property.id)
            .join(AgentProfile, Property.agent_id == AgentProfile.user_id)
            .join(User, User.id == AgentProfile.user_id)
            .where(Unit.id == unit_id, Unit.status == "published")
        )
    ).first()
    if row is None:
        raise AppError(
            status_code=404,
            code="NOT_FOUND",
            message="Published unit not found.",
        )
    unit, agent, agent_user = row
    if not agent.contact_enabled:
        raise AppError(
            status_code=409,
            code="CONTACT_DISABLED",
            message="This agent is not accepting contact requests.",
        )

    now = utcnow()
    cooldown_start = now - timedelta(days=CONTACT_COOLDOWN_DAYS)
    existing = await db.scalar(
        select(ContactRequest.id).where(
            ContactRequest.student_id == student.id,
            ContactRequest.unit_id == unit_id,
            ContactRequest.created_at >= cooldown_start,
        )
    )
    if existing is not None:
        raise AppError(
            status_code=409,
            code="CONTACT_LIMIT_REACHED",
            message="You already requested this agent's contact recently.",
        )

    daily_limit = settings.daily_contact_limit if settings is not None else 10
    day_start = now - timedelta(days=1)
    daily_count = await db.scalar(
        select(func.count())
        .select_from(ContactRequest)
        .where(
            ContactRequest.student_id == student.id,
            ContactRequest.created_at >= day_start,
        )
    )
    if int(daily_count or 0) >= daily_limit:
        raise AppError(
            status_code=429,
            code="DAILY_LIMIT_REACHED",
            message="Daily contact-request limit reached.",
            details={"limit": daily_limit},
        )

    student_profile = await db.get(StudentProfile, student.id)

    request = ContactRequest(
        student_id=student.id,
        agent_id=agent.user_id,
        unit_id=unit.id,
        share_phone=share_phone,
        status="new",
    )
    db.add(request)
    await db.commit()
    await db.refresh(request)
    if settings is not None:
        with suppress(Exception):
            await notify_new_contact_request(
                settings,
                agent_user=agent_user,
                agent=agent,
                student=student,
                student_profile=student_profile,
                unit=unit,
                request=request,
            )
    return _card(agent, agent_user, request)


async def get_contact_card(
    db: AsyncSession,
    *,
    request_id: str,
    student_id: str,
) -> ContactCard:
    """Return a contact card for its owning student."""
    row = (
        await db.execute(
            select(ContactRequest, AgentProfile, User)
            .join(AgentProfile, ContactRequest.agent_id == AgentProfile.user_id)
            .join(User, User.id == AgentProfile.user_id)
            .where(
                ContactRequest.id == request_id,
                ContactRequest.student_id == student_id,
            )
        )
    ).first()
    if row is None:
        raise AppError(
            status_code=404,
            code="NOT_FOUND",
            message="Contact request not found.",
        )
    request, agent, agent_user = row
    return _card(agent, agent_user, request)


async def get_active_unit_contact_card(
    db: AsyncSession,
    *,
    unit_id: str,
    student_id: str,
) -> ContactCard:
    """Return the active contact card for a student-unit pair within cooldown."""
    cooldown_start = utcnow() - timedelta(days=CONTACT_COOLDOWN_DAYS)
    row = (
        await db.execute(
            select(ContactRequest, AgentProfile, User)
            .join(AgentProfile, ContactRequest.agent_id == AgentProfile.user_id)
            .join(User, User.id == AgentProfile.user_id)
            .where(
                ContactRequest.unit_id == unit_id,
                ContactRequest.student_id == student_id,
                ContactRequest.created_at >= cooldown_start,
            )
            .order_by(ContactRequest.created_at.desc(), ContactRequest.id.desc())
            .limit(1)
        )
    ).first()
    if row is None:
        raise AppError(
            status_code=404,
            code="NOT_FOUND",
            message="Active contact request not found.",
        )
    request, agent, agent_user = row
    return _card(agent, agent_user, request)


def _inbox_item(
    request: ContactRequest,
    unit: Unit,
    student: User,
    profile: StudentProfile | None,
) -> ContactRequestOut:
    """Build the agent-side inbox item from a request row."""
    return ContactRequestOut(
        request_id=request.id,
        status=cast(ContactStatus, request.status),
        unit_id=unit.id,
        unit_title=unit.title,
        rent_sen=unit.rent_sen,
        share_phone=request.share_phone,
        student_name=format_user_display_name(student.full_name, student.email),
        student_university=profile.university if profile is not None else None,
        student_phone=(profile.phone if profile is not None and request.share_phone else None),
        created_at=request.created_at,
        contacted_at=request.contacted_at,
        closed_at=request.closed_at,
    )


async def list_agent_contact_requests(
    db: AsyncSession,
    *,
    agent_id: str,
    limit: int,
    cursor: str | None,
) -> CursorPage[ContactRequestOut]:
    """List the agent's contact inbox with cursor pagination."""
    stmt = (
        select(ContactRequest, Unit, User, StudentProfile)
        .join(Unit, ContactRequest.unit_id == Unit.id)
        .join(User, ContactRequest.student_id == User.id)
        .outerjoin(StudentProfile, StudentProfile.user_id == User.id)
        .where(ContactRequest.agent_id == agent_id)
    )
    if cursor:
        created_at, item_id = _decode_cursor(cursor)
        stmt = stmt.where(
            or_(
                ContactRequest.created_at < created_at,
                and_(
                    ContactRequest.created_at == created_at,
                    ContactRequest.id < item_id,
                ),
            )
        )
    stmt = stmt.order_by(
        ContactRequest.created_at.desc(),
        ContactRequest.id.desc(),
    ).limit(limit + 1)

    rows = (await db.execute(stmt)).all()
    has_more = len(rows) > limit
    rows = rows[:limit]
    next_cursor = (
        _encode_cursor(rows[-1][0].created_at, rows[-1][0].id)
        if has_more and rows
        else None
    )
    items = [
        _inbox_item(request, unit, student, profile)
        for request, unit, student, profile in rows
    ]
    return CursorPage[ContactRequestOut](data=items, next_cursor=next_cursor)


async def update_contact_request_status(
    db: AsyncSession,
    *,
    agent_id: str,
    request_id: str,
    status: ContactStatus,
) -> ContactStatusOut:
    """Apply a valid contact-status transition."""
    request = await db.scalar(
        select(ContactRequest).where(
            ContactRequest.id == request_id,
            ContactRequest.agent_id == agent_id,
        )
    )
    if request is None:
        raise AppError(
            status_code=404,
            code="NOT_FOUND",
            message="Contact request not found.",
        )
    if request.status == "closed" and status != "closed":
        raise AppError(
            status_code=409,
            code="INVALID_STATUS_TRANSITION",
            message="A closed contact request cannot be reopened.",
        )

    now = utcnow()
    request.status = status
    if status == "contacted" and request.contacted_at is None:
        request.contacted_at = now
    if status == "closed" and request.closed_at is None:
        request.closed_at = now
    await db.commit()
    await db.refresh(request)
    return ContactStatusOut(
        request_id=request.id,
        status=request.status,
        contacted_at=request.contacted_at,
        closed_at=request.closed_at,
    )
