"""Inquiry, quote and credit-ledger operations."""

import base64
import binascii
import json
from datetime import UTC, datetime, timedelta
from typing import cast

from sqlalchemy import and_, func, or_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.features.inquiries.schemas import (
    AgentInquiryOut,
    AgentQuotaOut,
    InquiryCreate,
    InquiryMessageCreate,
    InquiryMessageOut,
    InquiryMessageRole,
    InquiryOut,
    InquiryStatus,
    QuoteCreate,
    QuoteOut,
    QuoteStatus,
    StudentInquiryOut,
    StudentQuoteOut,
)
from app.models import (
    AgentProfile,
    CreditEntry,
    Inquiry,
    InquiryMessage,
    Plan,
    Property,
    Quote,
    StudentProfile,
    Subscription,
    Unit,
    User,
)
from app.shared import (
    AppError,
    CursorPage,
    format_user_display_name,
    get_settings,
    utcnow,
)

FREE_PLAN_ID = "free"
DEFAULT_QUOTE_ALLOWANCE = 10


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


async def _resolve_plan(db: AsyncSession, agent_id: str) -> tuple[str, int]:
    """Resolve the agent's active plan and quote allowance."""
    row = (
        await db.execute(
            select(Plan.id, Plan.quote_allowance)
            .join(Subscription, Subscription.plan_id == Plan.id)
            .where(
                Subscription.agent_id == agent_id,
                Subscription.status == "active",
            )
            .order_by(Subscription.created_at.desc())
            .limit(1)
        )
    ).first()
    if row is not None:
        return str(row[0]), int(row[1])
    allowance = await db.scalar(
        select(Plan.quote_allowance).where(Plan.id == FREE_PLAN_ID)
    )
    default_allowance = int(
        getattr(get_settings(), "free_quote_allowance", DEFAULT_QUOTE_ALLOWANCE)
    )
    return FREE_PLAN_ID, int(allowance if allowance is not None else default_allowance)


async def _credit_balance(db: AsyncSession, agent_id: str, allowance: int) -> int:
    """Compute remaining quote credits from the ledger."""
    total = await db.scalar(
        select(func.coalesce(func.sum(CreditEntry.delta), 0)).where(
            CreditEntry.agent_id == agent_id
        )
    )
    return max(allowance + int(total or 0), 0)


async def get_agent_quota(db: AsyncSession, agent_id: str) -> AgentQuotaOut:
    """Return the agent's plan and credit balance."""
    plan_id, allowance = await _resolve_plan(db, agent_id)
    remaining = await _credit_balance(db, agent_id, allowance)
    return AgentQuotaOut(
        plan_id=plan_id,
        quote_allowance=allowance,
        credits_used=max(allowance - remaining, 0),
        credits_remaining=remaining,
    )


async def create_inquiry(
    db: AsyncSession,
    student: User,
    payload: InquiryCreate,
) -> InquiryOut:
    """Create one active inquiry for a published unit."""
    row = (
        await db.execute(
            select(Unit, Property)
            .join(Property, Property.id == Unit.property_id)
            .where(Unit.id == payload.unit_id, Unit.status == "published")
        )
    ).first()
    if row is None:
        raise AppError(
            status_code=404,
            code="NOT_FOUND",
            message="Published unit not found.",
        )
    unit, property_record = row

    existing = await db.scalar(
        select(Inquiry.id).where(
            Inquiry.student_id == student.id,
            Inquiry.unit_id == unit.id,
            Inquiry.status != "closed",
        )
    )
    if existing is not None:
        raise AppError(
            status_code=409,
            code="INQUIRY_EXISTS",
            message="You already have an active inquiry for this unit.",
            details={"inquiry_id": existing},
        )

    inquiry = Inquiry(
        unit_id=unit.id,
        student_id=student.id,
        intent=payload.intent,
        message=payload.message,
        status="open",
    )
    db.add(inquiry)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise AppError(
            status_code=409,
            code="INQUIRY_EXISTS",
            message="You already have an active inquiry for this unit.",
        ) from exc
    await db.refresh(inquiry)
    return InquiryOut(
        inquiry_id=inquiry.id,
        unit_id=unit.id,
        unit_title=unit.title,
        agent_id=property_record.agent_id,
        intent=inquiry.intent,
        status=cast(InquiryStatus, inquiry.status),
        created_at=inquiry.created_at,
    )


async def _load_latest_quotes(
    db: AsyncSession,
    inquiry_ids: list[str],
) -> dict[str, Quote]:
    latest_quotes: dict[str, Quote] = {}
    if not inquiry_ids:
        return latest_quotes
    quotes = (
        await db.scalars(
            select(Quote)
            .where(Quote.inquiry_id.in_(inquiry_ids))
            .order_by(Quote.created_at.desc(), Quote.id.desc())
        )
    ).all()
    for quote in quotes:
        latest_quotes.setdefault(quote.inquiry_id, quote)
    return latest_quotes


def _to_student_quote(quote: Quote | None) -> StudentQuoteOut | None:
    if quote is None:
        return None
    return StudentQuoteOut(
        quote_id=quote.id,
        status=cast(QuoteStatus, quote.status),
        rent_sen=quote.rent_sen,
        deposit_sen=quote.deposit_sen,
        move_in=quote.move_in,
        includes=quote.includes,
        note=quote.note,
        expires_at=quote.expires_at,
        created_at=quote.created_at,
    )


async def _load_messages(
    db: AsyncSession,
    inquiry_ids: list[str],
) -> dict[str, list[InquiryMessageOut]]:
    grouped: dict[str, list[InquiryMessageOut]] = {}
    if not inquiry_ids:
        return grouped
    stmt = (
        select(InquiryMessage, User, AgentProfile)
        .join(User, User.id == InquiryMessage.sender_id)
        .outerjoin(AgentProfile, AgentProfile.user_id == User.id)
        .where(InquiryMessage.inquiry_id.in_(inquiry_ids))
        .order_by(InquiryMessage.created_at.asc(), InquiryMessage.id.asc())
    )
    rows = (await db.execute(stmt)).all()
    for message, sender, agent_profile in rows:
        if message.sender_role == "agent":
            sender_name = (
                (agent_profile.display_name or agent_profile.agency_name)
                if agent_profile is not None
                else None
            ) or format_user_display_name(sender.full_name, sender.email, "RentAja Agent")
        else:
            sender_name = format_user_display_name(sender.full_name, sender.email)
        grouped.setdefault(message.inquiry_id, []).append(
            InquiryMessageOut(
                message_id=message.id,
                sender_role=cast(InquiryMessageRole, message.sender_role),
                sender_name=sender_name,
                body=message.body,
                created_at=message.created_at,
            )
        )
    return grouped


async def list_student_inquiries(
    db: AsyncSession,
    *,
    student_id: str,
    limit: int = 20,
    cursor: str | None = None,
) -> CursorPage[StudentInquiryOut]:
    stmt = (
        select(Inquiry, Unit, Property, AgentProfile)
        .join(Unit, Unit.id == Inquiry.unit_id)
        .join(Property, Property.id == Unit.property_id)
        .join(AgentProfile, AgentProfile.user_id == Property.agent_id)
        .where(Inquiry.student_id == student_id)
    )
    if cursor:
        created_at, item_id = _decode_cursor(cursor)
        stmt = stmt.where(
            or_(
                Inquiry.created_at < created_at,
                and_(Inquiry.created_at == created_at, Inquiry.id < item_id),
            )
        )
    stmt = stmt.order_by(Inquiry.created_at.desc(), Inquiry.id.desc()).limit(limit + 1)

    rows = (await db.execute(stmt)).all()
    has_more = len(rows) > limit
    page = rows[:limit]
    inquiry_ids = [row[0].id for row in page]
    latest_quotes = await _load_latest_quotes(db, inquiry_ids)
    messages_by_inquiry = await _load_messages(db, inquiry_ids)

    items = [
        StudentInquiryOut(
            inquiry_id=inquiry.id,
            unit_id=unit.id,
            unit_title=unit.title,
            unit_area=property_record.area,
            unit_rent_sen=unit.rent_sen,
            agent_id=property_record.agent_id,
            agent_name=agent_profile.display_name or agent_profile.agency_name,
            intent=inquiry.intent,
            message=inquiry.message,
            status=cast(InquiryStatus, inquiry.status),
            created_at=inquiry.created_at,
            quote=_to_student_quote(latest_quotes.get(inquiry.id)),
            messages=messages_by_inquiry.get(inquiry.id, []),
        )
        for inquiry, unit, property_record, agent_profile in page
    ]
    next_cursor = (
        _encode_cursor(page[-1][0].created_at, page[-1][0].id)
        if has_more and page
        else None
    )
    return CursorPage[StudentInquiryOut](data=items, next_cursor=next_cursor)


async def list_agent_inquiries(
    db: AsyncSession,
    *,
    agent_id: str,
    limit: int,
    cursor: str | None,
) -> CursorPage[AgentInquiryOut]:
    """List the owning agent's inquiries with cursor pagination."""
    stmt = (
        select(Inquiry, Unit, User, StudentProfile)
        .join(Unit, Unit.id == Inquiry.unit_id)
        .join(Property, Property.id == Unit.property_id)
        .join(User, User.id == Inquiry.student_id)
        .outerjoin(StudentProfile, StudentProfile.user_id == User.id)
        .where(Property.agent_id == agent_id)
    )
    if cursor:
        created_at, item_id = _decode_cursor(cursor)
        stmt = stmt.where(
            or_(
                Inquiry.created_at < created_at,
                and_(Inquiry.created_at == created_at, Inquiry.id < item_id),
            )
        )
    stmt = stmt.order_by(Inquiry.created_at.desc(), Inquiry.id.desc()).limit(limit + 1)

    rows = (await db.execute(stmt)).all()
    has_more = len(rows) > limit
    page = rows[:limit]
    inquiry_ids = [row[0].id for row in page]
    latest_quotes = await _load_latest_quotes(db, inquiry_ids)
    messages_by_inquiry = await _load_messages(db, inquiry_ids)

    items = [
        AgentInquiryOut(
            inquiry_id=inquiry.id,
            unit_id=unit.id,
            unit_title=unit.title,
            rent_sen=unit.rent_sen,
            student_id=student.id,
            student_name=format_user_display_name(student.full_name, student.email),
            student_university=profile.university if profile is not None else None,
            intent=inquiry.intent,
            message=inquiry.message,
            status=cast(InquiryStatus, inquiry.status),
            created_at=inquiry.created_at,
            quote_id=latest_quotes[inquiry.id].id if inquiry.id in latest_quotes else None,
            quote_status=(
                cast(QuoteStatus, latest_quotes[inquiry.id].status)
                if inquiry.id in latest_quotes
                else None
            ),
            messages=messages_by_inquiry.get(inquiry.id, []),
        )
        for inquiry, unit, student, profile in page
    ]
    next_cursor = (
        _encode_cursor(page[-1][0].created_at, page[-1][0].id)
        if has_more and page
        else None
    )
    return CursorPage[AgentInquiryOut](data=items, next_cursor=next_cursor)


async def create_quote(
    db: AsyncSession,
    agent: User,
    inquiry_id: str,
    payload: QuoteCreate,
) -> QuoteOut:
    """Create a quote and spend one credit under an advisory lock."""
    now = utcnow()
    expires_at = now + timedelta(hours=payload.expires_in_hours)
    async with db.begin():
        await db.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:agent_id))"),
            {"agent_id": agent.id},
        )
        row = (
            await db.execute(
                select(Inquiry, Unit)
                .join(Unit, Unit.id == Inquiry.unit_id)
                .join(Property, Property.id == Unit.property_id)
                .where(Inquiry.id == inquiry_id, Property.agent_id == agent.id)
            )
        ).first()
        if row is None:
            raise AppError(
                status_code=404,
                code="NOT_FOUND",
                message="Inquiry not found.",
            )
        inquiry, _unit = row
        if inquiry.status == "closed":
            raise AppError(
                status_code=409,
                code="INQUIRY_CLOSED",
                message="This inquiry is closed.",
            )

        plan_id, allowance = await _resolve_plan(db, agent.id)
        remaining = await _credit_balance(db, agent.id, allowance)
        if remaining <= 0:
            raise AppError(
                status_code=402,
                code="QUOTE_LIMIT_REACHED",
                message=f"{plan_id.title()} plan has no quote credits left.",
                details={
                    "plan_id": plan_id,
                    "limit": allowance,
                    "remaining": 0,
                    "upgrade_url": "/agent/billing",
                },
            )

        quote = Quote(
            inquiry_id=inquiry.id,
            agent_id=agent.id,
            rent_sen=payload.rent_sen,
            deposit_sen=payload.deposit_sen,
            move_in=payload.move_in,
            includes=payload.includes,
            note=payload.note,
            expires_at=expires_at,
            status="sent",
        )
        db.add(quote)
        await db.flush()
        db.add(
            CreditEntry(
                agent_id=agent.id,
                delta=-1,
                reason="quote_sent",
                ref_id=quote.id,
            )
        )
        inquiry.status = "quoted"
        inquiry.updated_at = now
        await db.flush()

    return QuoteOut(
        quote_id=quote.id,
        inquiry_id=quote.inquiry_id,
        status=cast(QuoteStatus, quote.status),
        rent_sen=quote.rent_sen,
        deposit_sen=quote.deposit_sen,
        move_in=quote.move_in,
        includes=quote.includes,
        note=quote.note,
        expires_at=quote.expires_at,
        created_at=quote.created_at,
        credits_remaining=remaining - 1,
    )


async def create_inquiry_message(
    db: AsyncSession,
    sender: User,
    inquiry_id: str,
    payload: InquiryMessageCreate,
) -> InquiryMessageOut:
    row = (
        await db.execute(
            select(Inquiry, Property)
            .join(Unit, Unit.id == Inquiry.unit_id)
            .join(Property, Property.id == Unit.property_id)
            .where(Inquiry.id == inquiry_id)
        )
    ).first()
    if row is None:
        raise AppError(
            status_code=404,
            code="NOT_FOUND",
            message="Inquiry not found.",
        )
    inquiry, property_record = row

    is_owning_agent = sender.role == "agent" and property_record.agent_id == sender.id
    is_inquiry_student = sender.role == "student" and inquiry.student_id == sender.id
    if not (is_owning_agent or is_inquiry_student):
        raise AppError(
            status_code=404,
            code="NOT_FOUND",
            message="Inquiry not found.",
        )

    if inquiry.status == "closed":
        raise AppError(
            status_code=409,
            code="CONVERSATION_CLOSED",
            message="This inquiry is closed and can no longer receive replies.",
        )

    sender_role: InquiryMessageRole = "agent" if is_owning_agent else "student"
    reply = InquiryMessage(
        inquiry_id=inquiry.id,
        sender_id=sender.id,
        sender_role=sender_role,
        body=payload.body,
    )
    db.add(reply)
    inquiry.updated_at = utcnow()
    await db.commit()
    await db.refresh(reply)

    if sender_role == "agent":
        agent_profile = await db.get(AgentProfile, sender.id)
        sender_name = (
            (agent_profile.display_name or agent_profile.agency_name)
            if agent_profile is not None
            else None
        ) or format_user_display_name(sender.full_name, sender.email, "RentAja Agent")
    else:
        sender_name = format_user_display_name(sender.full_name, sender.email)

    return InquiryMessageOut(
        message_id=reply.id,
        sender_role=sender_role,
        sender_name=sender_name,
        body=reply.body,
        created_at=reply.created_at,
    )
