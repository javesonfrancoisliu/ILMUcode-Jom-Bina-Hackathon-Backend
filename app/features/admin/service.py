import base64
from datetime import UTC, datetime
from typing import Literal, cast

import structlog
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.features.quota import publish_unit_in_tx
from app.shared import AgentProfile, AppError, CursorPage, Property, Unit, UnitStatus, User

AdminModerationStatus = Literal["paused", "published", "archived"]


class AgentVerificationOut(BaseModel):
    user_id: str
    email: str
    display_name: str | None
    agency_name: str | None
    ren_number: str | None
    verified_at: datetime | None


class VerificationDecisionIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    approved: bool
    note: str | None = Field(default=None, max_length=500)


class AdminListingOut(BaseModel):
    id: str
    title: str | None
    area: str
    status: UnitStatus
    rent_sen: int
    agent_id: str


class ListingModerationIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    status: AdminModerationStatus
    note: str | None = Field(default=None, max_length=500)


def _emit_admin_audit(
    *,
    actor_id: str,
    entity: str,
    entity_id: str,
    action: str,
    before: dict[str, object],
    after: dict[str, object],
    note: str | None,
) -> None:
    structlog.get_logger("rentaja.admin").info(
        "admin_audit",
        actor_id=actor_id,
        entity=entity,
        entity_id=entity_id,
        action=action,
        before=before,
        after=after,
        note=note,
    )


def encode_cursor(entity_id: str) -> str:
    return base64.urlsafe_b64encode(entity_id.encode("utf-8")).decode("ascii").rstrip("=")


def decode_cursor(cursor: str) -> str:
    try:
        padding = "=" * (-len(cursor) % 4)
        raw = base64.b64decode(
            f"{cursor}{padding}".encode("ascii"),
            altchars=b"-_",
            validate=True,
        )
        decoded = raw.decode("utf-8")
        if not decoded or len(decoded) > 48 or "\x00" in decoded:
            raise ValueError("Invalid cursor value")
        return decoded
    except (ValueError, UnicodeDecodeError, UnicodeEncodeError) as exc:
        raise AppError(
            status_code=422,
            code="VALIDATION_ERROR",
            message="Invalid pagination cursor.",
        ) from exc


async def list_verifications(
    db: AsyncSession,
    *,
    limit: int,
    cursor: str | None,
) -> CursorPage[AgentVerificationOut]:
    cursor_id = decode_cursor(cursor) if cursor is not None else None
    stmt = (
        select(AgentProfile, User.email)
        .join(User, AgentProfile.user_id == User.id)
        .order_by(AgentProfile.user_id.asc())
        .limit(limit + 1)
    )
    if cursor_id is not None:
        stmt = stmt.where(AgentProfile.user_id > cursor_id)

    rows = (await db.execute(stmt)).all()
    has_more = len(rows) > limit
    page_rows = rows[:limit]
    items = [
        AgentVerificationOut(
            user_id=profile.user_id,
            email=email,
            display_name=profile.display_name,
            agency_name=profile.agency_name,
            ren_number=profile.ren_number,
            verified_at=profile.verified_at,
        )
        for profile, email in page_rows
    ]
    next_cursor = encode_cursor(items[-1].user_id) if has_more and items else None
    return CursorPage(data=items, next_cursor=next_cursor)


async def decide_verification(
    db: AsyncSession,
    *,
    actor_id: str,
    agent_user_id: str,
    approved: bool,
    note: str | None,
) -> AgentVerificationOut:
    async with db.begin():
        row = (
            await db.execute(
                select(AgentProfile, User.email)
                .join(User, AgentProfile.user_id == User.id)
                .where(AgentProfile.user_id == agent_user_id)
                .with_for_update()
            )
        ).first()
        if row is None:
            raise AppError(
                status_code=404,
                code="NOT_FOUND",
                message="Agent profile not found.",
            )
        profile, email = row
        previous_verified_at = profile.verified_at
        next_verified_at = datetime.now(UTC) if approved else None
        profile.verified_at = next_verified_at
        await db.execute(
            update(Property)
            .where(Property.agent_id == agent_user_id)
            .values(verified=approved)
        )
        result = AgentVerificationOut(
            user_id=profile.user_id,
            email=email,
            display_name=profile.display_name,
            agency_name=profile.agency_name,
            ren_number=profile.ren_number,
            verified_at=next_verified_at,
        )

    _emit_admin_audit(
        actor_id=actor_id,
        entity="agent_profile",
        entity_id=agent_user_id,
        action="approve" if approved else "reject",
        before={
            "verified_at": previous_verified_at.isoformat() if previous_verified_at else None,
        },
        after={
            "verified_at": next_verified_at.isoformat() if next_verified_at else None,
        },
        note=note,
    )
    return result


async def list_listings(
    db: AsyncSession,
    *,
    status: UnitStatus | None,
    limit: int,
    cursor: str | None,
) -> CursorPage[AdminListingOut]:
    cursor_id = decode_cursor(cursor) if cursor is not None else None
    stmt = (
        select(Unit, Property.area, Property.agent_id)
        .join(Property, Unit.property_id == Property.id)
        .order_by(Unit.id.asc())
        .limit(limit + 1)
    )
    if status is not None:
        stmt = stmt.where(Unit.status == status)
    if cursor_id is not None:
        stmt = stmt.where(Unit.id > cursor_id)

    rows = (await db.execute(stmt)).all()
    has_more = len(rows) > limit
    page_rows = rows[:limit]
    items = [
        AdminListingOut(
            id=unit.id,
            title=unit.title,
            area=area,
            status=cast(UnitStatus, unit.status),
            rent_sen=unit.rent_sen,
            agent_id=agent_id,
        )
        for unit, area, agent_id in page_rows
    ]
    next_cursor = encode_cursor(items[-1].id) if has_more and items else None
    return CursorPage(data=items, next_cursor=next_cursor)


async def moderate_listing(
    db: AsyncSession,
    *,
    actor_id: str,
    unit_id: str,
    status: AdminModerationStatus,
    note: str | None,
    listing_limit: int = 5,
) -> AdminListingOut:
    async with db.begin():
        if status == "published":
            meta = (
                await db.execute(
                    select(Property.area, Property.agent_id, Unit.title, Unit.rent_sen)
                    .join(Property, Unit.property_id == Property.id)
                    .where(Unit.id == unit_id)
                )
            ).first()
            if meta is None:
                raise AppError(
                    status_code=404,
                    code="NOT_FOUND",
                    message="Unit not found.",
                )
            area, agent_id, unit_title, unit_rent_sen = meta
            _, previous_status = await publish_unit_in_tx(
                db=db,
                unit_id=unit_id,
                agent_user_id=agent_id,
                listing_limit=listing_limit,
                allow_paused=True,
            )
        else:
            row = (
                await db.execute(
                    select(Unit, Property.area, Property.agent_id)
                    .join(Property, Unit.property_id == Property.id)
                    .where(Unit.id == unit_id)
                    .with_for_update()
                )
            ).first()
            if row is None:
                raise AppError(
                    status_code=404,
                    code="NOT_FOUND",
                    message="Unit not found.",
                )
            unit, area, agent_id = row
            previous_status = unit.status
            if previous_status == "rented" or (
                previous_status == "archived" and status == "paused"
            ):
                raise AppError(
                    status_code=409,
                    code="CONFLICT",
                    message=f"Cannot moderate unit from '{previous_status}' to '{status}'.",
                    details={"status": previous_status, "target_status": status},
                )
            unit_title = unit.title
            unit_rent_sen = unit.rent_sen
            unit.status = status

    result = AdminListingOut(
        id=unit_id,
        title=unit_title,
        area=area,
        status=status,
        rent_sen=unit_rent_sen,
        agent_id=agent_id,
    )

    _emit_admin_audit(
        actor_id=actor_id,
        entity="unit",
        entity_id=unit_id,
        action="moderate_status",
        before={"status": previous_status},
        after={"status": status},
        note=note,
    )
    return result
