import base64
import binascii
import json
from datetime import UTC, date, datetime
from uuid import UUID

from sqlalchemy import Select, and_, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.features.units.models import Property, Unit, UnitPhoto
from app.features.units.schemas import (
    AgentDashboardOut,
    AgentUnitOut,
    PhotoCreate,
    PhotoOut,
    PropertyCreate,
    PropertyOut,
    PublicAgentSummary,
    PublicPropertyOut,
    PublicUnitDetail,
    PublicUnitSummary,
    UnitCreate,
    UnitOut,
    UnitUpdate,
)
from app.shared import AgentProfile, AppError, CursorPage, GenderPolicy, User, uuid7


def _encode_cursor(created_at: datetime, item_id: UUID) -> str:
    payload = json.dumps(
        {"created_at": created_at.astimezone(UTC).isoformat(), "id": str(item_id)},
        separators=(",", ":"),
    ).encode("utf-8")
    return base64.urlsafe_b64encode(payload).decode("ascii")


def _decode_cursor(cursor: str) -> tuple[datetime, UUID]:
    try:
        raw = base64.b64decode(cursor.encode("ascii"), altchars=b"-_", validate=True)
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("Invalid cursor shape")
        created_raw = data.get("created_at")
        id_raw = data.get("id")
        if not isinstance(created_raw, str) or not isinstance(id_raw, str):
            raise ValueError("Invalid cursor fields")
        parsed_dt = datetime.fromisoformat(created_raw)
        if parsed_dt.tzinfo is None:
            parsed_dt = parsed_dt.replace(tzinfo=UTC)
        parsed_id = UUID(id_raw)
    except (ValueError, TypeError, UnicodeDecodeError, binascii.Error) as exc:
        raise AppError(
            status_code=422,
            code="VALIDATION_ERROR",
            message="Invalid pagination cursor.",
        ) from exc
    return parsed_dt, parsed_id


async def _fetch_paginated_units(
    db: AsyncSession,
    stmt: Select[tuple[Unit]],
    limit: int,
    cursor: str | None,
) -> tuple[list[Unit], str | None]:
    if cursor is not None:
        cursor_created_at, cursor_id = _decode_cursor(cursor)
        stmt = stmt.where(
            or_(
                Unit.created_at < cursor_created_at,
                and_(Unit.created_at == cursor_created_at, Unit.id < cursor_id),
            )
        )
    ordered_stmt = stmt.order_by(Unit.created_at.desc(), Unit.id.desc()).limit(limit + 1)
    rows = list((await db.scalars(ordered_stmt)).all())
    if len(rows) > limit:
        items = rows[:limit]
        last_item = items[-1]
        return items, _encode_cursor(last_item.created_at, last_item.id)
    return rows, None


def _to_photo_out(photo: UnitPhoto) -> PhotoOut:
    return PhotoOut(
        id=photo.id,
        unit_id=photo.unit_id,
        url=photo.url,
        position=photo.position,
    )


def _to_public_property(property_record: Property) -> PublicPropertyOut:
    return PublicPropertyOut(
        id=property_record.id,
        name=property_record.name,
        area=property_record.area,
        lat=property_record.lat,
        lng=property_record.lng,
        verified=property_record.verified,
    )


def _to_public_agent(agent: AgentProfile) -> PublicAgentSummary:
    return PublicAgentSummary(
        name=agent.display_name,
        verified=agent.verified_at is not None,
    )


def _to_public_unit_summary(unit: Unit) -> PublicUnitSummary:
    return PublicUnitSummary(
        id=unit.id,
        property_id=unit.property_id,
        title=unit.title,
        rent_sen=unit.rent_sen,
        deposit_months=unit.deposit_months,
        available_from=unit.available_from,
        min_lease_months=unit.min_lease_months,
        gender_policy=unit.gender_policy,
        status=unit.status,
        amenities=unit.amenities,
        created_at=unit.created_at,
        property=_to_public_property(unit.property),
        photos=[_to_photo_out(photo) for photo in unit.photos],
        agent=_to_public_agent(unit.property.agent),
    )


def _to_public_unit_detail(unit: Unit) -> PublicUnitDetail:
    summary = _to_public_unit_summary(unit)
    return PublicUnitDetail(**summary.model_dump())


def _to_property_out(property_record: Property) -> PropertyOut:
    return PropertyOut(
        id=property_record.id,
        agent_id=property_record.agent_id,
        name=property_record.name,
        area=property_record.area,
        address_private=property_record.address_private,
        lat=property_record.lat,
        lng=property_record.lng,
        verified=property_record.verified,
        created_at=property_record.created_at,
    )


def _to_unit_out(unit: Unit, photos: list[UnitPhoto] | None = None) -> UnitOut:
    resolved_photos = unit.photos if photos is None else photos
    return UnitOut(
        id=unit.id,
        property_id=unit.property_id,
        title=unit.title,
        rent_sen=unit.rent_sen,
        deposit_months=unit.deposit_months,
        available_from=unit.available_from,
        min_lease_months=unit.min_lease_months,
        gender_policy=unit.gender_policy,
        status=unit.status,
        amenities=unit.amenities,
        photos=[_to_photo_out(photo) for photo in resolved_photos],
        created_at=unit.created_at,
    )


def _to_agent_unit_out(unit: Unit) -> AgentUnitOut:
    base = _to_unit_out(unit)
    return AgentUnitOut(
        **base.model_dump(),
        property_name=unit.property.name,
        area=unit.property.area,
    )


async def get_owned_property(
    db: AsyncSession,
    property_id: UUID,
    agent_user_id: UUID,
) -> Property:
    property_record = await db.scalar(select(Property).where(Property.id == property_id))
    if property_record is None or property_record.agent_id != agent_user_id:
        raise AppError(status_code=404, code="NOT_FOUND", message="Property not found.")
    return property_record


async def get_owned_unit(
    db: AsyncSession,
    unit_id: UUID,
    agent_user_id: UUID,
) -> Unit:
    stmt = (
        select(Unit)
        .options(selectinload(Unit.property), selectinload(Unit.photos))
        .where(Unit.id == unit_id)
    )
    unit = await db.scalar(stmt)
    if unit is None or unit.property.agent_id != agent_user_id:
        raise AppError(status_code=404, code="NOT_FOUND", message="Unit not found.")
    return unit


async def list_public_units(
    db: AsyncSession,
    *,
    area: str | None = None,
    max_rent_sen: int | None = None,
    gender_policy: GenderPolicy | None = None,
    available_before: date | None = None,
    limit: int = 20,
    cursor: str | None = None,
) -> CursorPage[PublicUnitSummary]:
    stmt = (
        select(Unit)
        .join(Property, Property.id == Unit.property_id)
        .options(
            selectinload(Unit.property).selectinload(Property.agent),
            selectinload(Unit.photos),
        )
        .where(Unit.status == "published")
    )
    if area is not None and area.strip():
        stmt = stmt.where(func.lower(Property.area) == area.strip().lower())
    if max_rent_sen is not None:
        stmt = stmt.where(Unit.rent_sen <= max_rent_sen)
    if gender_policy is not None:
        stmt = stmt.where(Unit.gender_policy == gender_policy)
    if available_before is not None:
        stmt = stmt.where(Unit.available_from <= available_before)

    rows, next_cursor = await _fetch_paginated_units(db, stmt, limit, cursor)
    return CursorPage(
        data=[_to_public_unit_summary(unit) for unit in rows],
        next_cursor=next_cursor,
    )


async def get_public_unit(db: AsyncSession, unit_id: UUID) -> PublicUnitDetail:
    stmt = (
        select(Unit)
        .options(
            selectinload(Unit.property).selectinload(Property.agent),
            selectinload(Unit.photos),
        )
        .where(Unit.id == unit_id, Unit.status == "published")
    )
    unit = await db.scalar(stmt)
    if unit is None:
        raise AppError(status_code=404, code="NOT_FOUND", message="Unit not found.")
    return _to_public_unit_detail(unit)


async def _ensure_agent_profile(db: AsyncSession, agent_user: User) -> None:
    existing = await db.scalar(
        select(AgentProfile).where(AgentProfile.user_id == agent_user.id)
    )
    if existing is not None:
        return
    display_name = agent_user.email.split("@", 1)[0][:120] or "Agent"
    try:
        async with db.begin_nested():
            db.add(
                AgentProfile(
                    user_id=agent_user.id,
                    display_name=display_name,
                    agency_name="Independent",
                    ren_number="PENDING",
                )
            )
            await db.flush()
    except IntegrityError:
        found = await db.scalar(
            select(AgentProfile).where(AgentProfile.user_id == agent_user.id)
        )
        if found is None:
            raise
        return


async def create_property(
    db: AsyncSession,
    agent_user: User,
    payload: PropertyCreate,
) -> PropertyOut:
    await _ensure_agent_profile(db, agent_user)
    property_record = Property(
        id=uuid7(),
        agent_id=agent_user.id,
        name=payload.name.strip(),
        area=payload.area.strip(),
        address_private=payload.address_private.strip(),
        lat=payload.lat,
        lng=payload.lng,
    )
    db.add(property_record)
    await db.commit()
    await db.refresh(property_record)
    return _to_property_out(property_record)


async def create_unit(
    db: AsyncSession,
    agent_user_id: UUID,
    payload: UnitCreate,
) -> UnitOut:
    await get_owned_property(db, payload.property_id, agent_user_id)
    unit = Unit(
        id=uuid7(),
        property_id=payload.property_id,
        title=payload.title.strip(),
        rent_sen=payload.rent_sen,
        deposit_months=payload.deposit_months,
        available_from=payload.available_from,
        min_lease_months=payload.min_lease_months,
        gender_policy=payload.gender_policy,
        status="draft",
        amenities=payload.amenities,
    )
    db.add(unit)
    await db.commit()
    await db.refresh(unit)
    return _to_unit_out(unit, photos=[])


async def update_unit(
    db: AsyncSession,
    unit_id: UUID,
    agent_user_id: UUID,
    payload: UnitUpdate,
) -> UnitOut:
    unit = await get_owned_unit(db, unit_id, agent_user_id)
    updates = payload.model_dump(exclude_unset=True)
    for field_name, value in updates.items():
        if field_name == "title" and isinstance(value, str):
            value = value.strip()
        setattr(unit, field_name, value)
    await db.commit()
    refreshed = await get_owned_unit(db, unit_id, agent_user_id)
    return _to_unit_out(refreshed)


async def add_unit_photo(
    db: AsyncSession,
    unit_id: UUID,
    agent_user_id: UUID,
    payload: PhotoCreate,
) -> PhotoOut:
    unit = await get_owned_unit(db, unit_id, agent_user_id)
    photo = UnitPhoto(
        id=uuid7(),
        unit_id=unit.id,
        url=payload.url.strip(),
        position=payload.position,
    )
    db.add(photo)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        orig = exc.orig
        pgcode = getattr(orig, "pgcode", None)
        sqlstate = getattr(orig, "sqlstate", None)
        if pgcode == "23505" or sqlstate == "23505" or "uq_unit_photos_unit_position" in str(exc):
            raise AppError(
                status_code=409,
                code="CONFLICT",
                message="Photo position already exists for this unit.",
                details={"position": payload.position},
            ) from exc
        raise
    await db.refresh(photo)
    return _to_photo_out(photo)


async def list_agent_units(
    db: AsyncSession,
    agent_user_id: UUID,
    *,
    limit: int = 20,
    cursor: str | None = None,
) -> CursorPage[AgentUnitOut]:
    stmt = (
        select(Unit)
        .join(Property, Property.id == Unit.property_id)
        .options(selectinload(Unit.property), selectinload(Unit.photos))
        .where(Property.agent_id == agent_user_id)
    )
    rows, next_cursor = await _fetch_paginated_units(db, stmt, limit, cursor)
    return CursorPage(
        data=[_to_agent_unit_out(unit) for unit in rows],
        next_cursor=next_cursor,
    )


async def get_agent_dashboard(
    db: AsyncSession,
    agent_user_id: UUID,
    listing_limit: int,
) -> AgentDashboardOut:
    stmt = (
        select(
            func.count().filter(Unit.status == "published"),
            func.count().filter(Unit.status == "draft"),
        )
        .select_from(Unit)
        .join(Property, Property.id == Unit.property_id)
        .where(Property.agent_id == agent_user_id)
    )
    row = (await db.execute(stmt)).one()
    return AgentDashboardOut(
        published_count=int(row[0] or 0),
        draft_count=int(row[1] or 0),
        listing_limit=listing_limit,
    )
