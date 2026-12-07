import base64
import binascii
import json
from collections import defaultdict
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import cast

from sqlalchemy import Select, and_, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.features.units.models import Property, Unit, UnitPhoto
from app.features.units.schemas import (
    AgentDashboardOut,
    AgentUnitOut,
    PhotoCreate,
    PhotoOut,
    PropertyCreate,
    PropertyOut,
    PropertyUpdate,
    PublicAgentSummary,
    PublicPropertyOut,
    PublicUnitDetail,
    PublicUnitSummary,
    UnitCreate,
    UnitOut,
    UnitRoommateOut,
    UnitRoommatesOut,
    UnitUpdate,
)
from app.services.matching.unit_roommates import rank_roommates_for_unit
from app.services.universities import load_directory
from app.shared import AgentProfile, AppError, CursorPage, GenderPolicy, UnitStatus, User, new_id


def _encode_cursor(created_at: datetime, item_id: str) -> str:
    payload = json.dumps(
        {"created_at": created_at.astimezone(UTC).isoformat(), "id": item_id},
        separators=(",", ":"),
    ).encode("utf-8")
    return base64.urlsafe_b64encode(payload).decode("ascii")


def _decode_cursor(cursor: str) -> tuple[datetime, str]:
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


async def _load_photos_by_unit(
    db: AsyncSession,
    unit_ids: list[str],
) -> dict[str, list[UnitPhoto]]:
    if not unit_ids:
        return {}
    stmt = (
        select(UnitPhoto)
        .where(UnitPhoto.unit_id.in_(unit_ids))
        .order_by(UnitPhoto.unit_id.asc(), UnitPhoto.position.asc())
    )
    grouped: dict[str, list[UnitPhoto]] = defaultdict(list)
    for photo in (await db.scalars(stmt)).all():
        grouped[photo.unit_id].append(photo)
    return grouped


def _to_float_or_none(value: Decimal | float | None) -> float | None:
    if value is None:
        return None
    return float(value)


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
        public_address=property_record.public_address,
        area=property_record.area,
        lat=_to_float_or_none(property_record.lat),
        lng=_to_float_or_none(property_record.lng),
        verified=property_record.verified,
    )


def _to_public_agent(agent: AgentProfile) -> PublicAgentSummary:
    return PublicAgentSummary(
        name=agent.display_name,
        verified=agent.verified_at is not None,
    )


def _to_public_unit_summary(
    unit: Unit,
    property_record: Property,
    agent: AgentProfile,
    photos: list[UnitPhoto],
) -> PublicUnitSummary:
    return PublicUnitSummary(
        id=unit.id,
        property_id=unit.property_id,
        title=unit.title,
        rent_sen=unit.rent_sen,
        deposit_months=unit.deposit_months,
        available_from=unit.available_from,
        min_lease_months=unit.min_lease_months,
        gender_policy=cast(GenderPolicy, unit.gender_policy),
        room_type=unit.room_type,
        status=cast(UnitStatus, unit.status),
        amenities=unit.amenities,
        created_at=unit.created_at,
        property=_to_public_property(property_record),
        photos=[_to_photo_out(photo) for photo in photos],
        agent=_to_public_agent(agent),
    )


def _to_property_out(property_record: Property) -> PropertyOut:
    return PropertyOut(
        id=property_record.id,
        agent_id=property_record.agent_id,
        area=property_record.area,
        public_address=property_record.public_address,
        address_private=property_record.address_private,
        lat=_to_float_or_none(property_record.lat),
        lng=_to_float_or_none(property_record.lng),
        verified=property_record.verified,
        created_at=property_record.created_at,
    )


def _to_unit_out(unit: Unit, photos: list[UnitPhoto]) -> UnitOut:
    return UnitOut(
        id=unit.id,
        property_id=unit.property_id,
        title=unit.title,
        rent_sen=unit.rent_sen,
        deposit_months=unit.deposit_months,
        available_from=unit.available_from,
        min_lease_months=unit.min_lease_months,
        gender_policy=cast(GenderPolicy, unit.gender_policy),
        room_type=unit.room_type,
        status=cast(UnitStatus, unit.status),
        amenities=unit.amenities,
        photos=[_to_photo_out(photo) for photo in photos],
        created_at=unit.created_at,
    )


def _to_agent_unit_out(
    unit: Unit,
    property_record: Property,
    photos: list[UnitPhoto],
) -> AgentUnitOut:
    base = _to_unit_out(unit, photos)
    return AgentUnitOut(
        **base.model_dump(),
        public_address=property_record.public_address,
        area=property_record.area,
    )


async def get_owned_property(
    db: AsyncSession,
    property_id: str,
    agent_user_id: str,
) -> Property:
    property_record = await db.scalar(select(Property).where(Property.id == property_id))
    if property_record is None or property_record.agent_id != agent_user_id:
        raise AppError(status_code=404, code="NOT_FOUND", message="Property not found.")
    return property_record


async def get_owned_unit(
    db: AsyncSession,
    unit_id: str,
    agent_user_id: str,
) -> Unit:
    stmt = (
        select(Unit)
        .join(Property, Property.id == Unit.property_id)
        .where(Unit.id == unit_id, Property.agent_id == agent_user_id)
        .execution_options(populate_existing=True)
    )
    unit = await db.scalar(stmt)
    if unit is None:
        raise AppError(status_code=404, code="NOT_FOUND", message="Unit not found.")
    return unit


def _apply_unit_cursor[T: tuple[object, ...]](
    stmt: Select[T],
    limit: int,
    cursor: str | None,
) -> Select[T]:
    if cursor is not None:
        cursor_created_at, cursor_id = _decode_cursor(cursor)
        stmt = stmt.where(
            or_(
                Unit.created_at < cursor_created_at,
                and_(Unit.created_at == cursor_created_at, Unit.id < cursor_id),
            )
        )
    return stmt.order_by(Unit.created_at.desc(), Unit.id.desc()).limit(limit + 1)


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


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
        select(Unit, Property, AgentProfile)
        .join(Property, Property.id == Unit.property_id)
        .join(AgentProfile, AgentProfile.user_id == Property.agent_id)
        .where(Unit.status == "published")
    )
    if area is not None and area.strip():
        cleaned_area = area.strip()
        pattern = f"%{_escape_like(cleaned_area)}%"
        area_predicates = [
            Property.area.ilike(pattern, escape="\\"),
            Property.public_address.ilike(pattern, escape="\\"),
        ]
        resolved = (await load_directory(db)).resolve(cleaned_area)
        if resolved is not None:
            seen_terms = {cleaned_area.lower()}
            for alias in resolved.names():
                alias_cleaned = alias.strip()
                if not alias_cleaned or alias_cleaned.lower() in seen_terms:
                    continue
                seen_terms.add(alias_cleaned.lower())
                uni_pattern = f"%{_escape_like(alias_cleaned)}%"
                area_predicates.append(Property.area.ilike(uni_pattern, escape="\\"))
                area_predicates.append(Property.public_address.ilike(uni_pattern, escape="\\"))
        stmt = stmt.where(or_(*area_predicates))
    if max_rent_sen is not None:
        stmt = stmt.where(Unit.rent_sen <= max_rent_sen)
    if gender_policy is not None:
        stmt = stmt.where(Unit.gender_policy == gender_policy)
    if available_before is not None:
        stmt = stmt.where(Unit.available_from <= available_before)

    rows = list((await db.execute(_apply_unit_cursor(stmt, limit, cursor))).all())
    has_more = len(rows) > limit
    page_rows = rows[:limit]
    photos_by_unit = await _load_photos_by_unit(db, [unit.id for unit, _, _ in page_rows])
    items = [
        _to_public_unit_summary(unit, property_record, agent, photos_by_unit.get(unit.id, []))
        for unit, property_record, agent in page_rows
    ]
    next_cursor = (
        _encode_cursor(page_rows[-1][0].created_at, page_rows[-1][0].id)
        if has_more and page_rows
        else None
    )
    return CursorPage(data=items, next_cursor=next_cursor)


async def get_public_unit(db: AsyncSession, unit_id: str) -> PublicUnitDetail:
    stmt = (
        select(Unit, Property, AgentProfile)
        .join(Property, Property.id == Unit.property_id)
        .join(AgentProfile, AgentProfile.user_id == Property.agent_id)
        .where(Unit.id == unit_id, Unit.status == "published")
    )
    row = (await db.execute(stmt)).first()
    if row is None:
        raise AppError(status_code=404, code="NOT_FOUND", message="Unit not found.")
    unit, property_record, agent = row
    photos_by_unit = await _load_photos_by_unit(db, [unit.id])
    summary = _to_public_unit_summary(
        unit,
        property_record,
        agent,
        photos_by_unit.get(unit.id, []),
    )
    return PublicUnitDetail(**summary.model_dump())


async def list_unit_roommates(
    db: AsyncSession,
    *,
    unit_id: str,
    viewer_user: User,
    limit: int = 6,
) -> UnitRoommatesOut:
    unit = await db.scalar(
        select(Unit)
        .join(Property, Property.id == Unit.property_id)
        .where(Unit.id == unit_id, Unit.status == "published")
    )
    if unit is None:
        raise AppError(status_code=404, code="NOT_FOUND", message="Unit not found.")
    result = await rank_roommates_for_unit(
        db,
        viewer_user=viewer_user,
        unit=unit,
        limit=limit,
    )
    return UnitRoommatesOut(
        unit_id=unit.id,
        unit_title=unit.title,
        gender_policy=cast(GenderPolicy, unit.gender_policy),
        profile_ready=result.profile_ready,
        missing_fields=result.missing_fields,
        total_matches=result.total_matches,
        roommates=[
            UnitRoommateOut(
                student_id=item.student_id,
                first_name=item.first_name,
                university=item.university,
                same_university=item.same_university,
                budget_fits_unit=item.budget_fits_unit,
                passes_strict_filters=item.passes_strict_filters,
                score=item.score,
                band=item.band,
                breakdown=item.breakdown,
                budget_min_sen=item.budget_min_sen,
                budget_max_sen=item.budget_max_sen,
                move_in_date=item.move_in_date,
                lease_months=item.lease_months,
                nationality=item.nationality,
                languages=item.languages,
                hobbies=item.hobbies,
                shared_languages=item.shared_languages,
                shared_hobbies=item.shared_hobbies,
                sleep=item.sleep,
                cleanliness=item.cleanliness,
                smoking=item.smoking,
                match_reasons=item.match_reasons,
            )
            for item in result.roommates
        ],
    )


async def _ensure_agent_profile(db: AsyncSession, agent_user: User) -> AgentProfile:
    existing = await db.scalar(
        select(AgentProfile).where(AgentProfile.user_id == agent_user.id)
    )
    if existing is not None:
        return existing
    display_name = agent_user.email.split("@", 1)[0][:120] or "Agent"
    profile = AgentProfile(
        user_id=agent_user.id,
        display_name=display_name,
        agency_name="Independent",
        ren_number="PENDING",
    )
    try:
        async with db.begin_nested():
            db.add(profile)
            await db.flush()
    except IntegrityError:
        found = await db.scalar(
            select(AgentProfile).where(AgentProfile.user_id == agent_user.id)
        )
        if found is None:
            raise
        return found
    return profile


async def create_property(
    db: AsyncSession,
    agent_user: User,
    payload: PropertyCreate,
) -> PropertyOut:
    agent_profile = await _ensure_agent_profile(db, agent_user)
    property_record = Property(
        id=new_id("prp"),
        agent_id=agent_user.id,
        area=payload.area.strip(),
        public_address=payload.public_address.strip(),
        address_private=payload.address_private.strip(),
        lat=Decimal(str(payload.lat)),
        lng=Decimal(str(payload.lng)),
        verified=agent_profile.verified_at is not None,
    )
    db.add(property_record)
    await db.commit()
    await db.refresh(property_record)
    return _to_property_out(property_record)


async def update_property(
    db: AsyncSession,
    property_id: str,
    agent_user_id: str,
    payload: PropertyUpdate,
) -> PropertyOut:
    property_record = await get_owned_property(db, property_id, agent_user_id)
    updates = payload.model_dump(exclude_unset=True)
    for field_name, value in updates.items():
        if field_name in {"lat", "lng"} and value is not None:
            setattr(property_record, field_name, Decimal(str(value)))
            continue
        if isinstance(value, str):
            setattr(property_record, field_name, value.strip())
            continue
        setattr(property_record, field_name, value)
    await db.commit()
    await db.refresh(property_record)
    return _to_property_out(property_record)


async def create_unit(
    db: AsyncSession,
    agent_user_id: str,
    payload: UnitCreate,
) -> UnitOut:
    await get_owned_property(db, payload.property_id, agent_user_id)
    unit = Unit(
        id=new_id("un"),
        property_id=payload.property_id,
        title=payload.title.strip(),
        rent_sen=payload.rent_sen,
        deposit_months=payload.deposit_months,
        available_from=payload.available_from,
        min_lease_months=payload.min_lease_months,
        gender_policy=payload.gender_policy,
        room_type=payload.room_type.strip() if payload.room_type else None,
        status="draft",
        amenities=payload.amenities,
    )
    db.add(unit)
    await db.commit()
    await db.refresh(unit)
    return _to_unit_out(unit, photos=[])


async def update_unit(
    db: AsyncSession,
    unit_id: str,
    agent_user_id: str,
    payload: UnitUpdate,
) -> UnitOut:
    unit = await get_owned_unit(db, unit_id, agent_user_id)
    updates = payload.model_dump(exclude_unset=True)
    for field_name, value in updates.items():
        if field_name in {"title", "room_type"} and isinstance(value, str):
            value = value.strip() or None if field_name == "room_type" else value.strip()
        setattr(unit, field_name, value)
    await db.commit()
    refreshed = await get_owned_unit(db, unit_id, agent_user_id)
    photos_by_unit = await _load_photos_by_unit(db, [refreshed.id])
    return _to_unit_out(refreshed, photos_by_unit.get(refreshed.id, []))


async def add_unit_photo(
    db: AsyncSession,
    unit_id: str,
    agent_user_id: str,
    payload: PhotoCreate,
) -> PhotoOut:
    async with db.begin():
        unit = await db.scalar(
            select(Unit)
            .join(Property, Property.id == Unit.property_id)
            .where(Unit.id == unit_id, Property.agent_id == agent_user_id)
            .with_for_update()
        )
        if unit is None:
            raise AppError(status_code=404, code="NOT_FOUND", message="Unit not found.")
        existing_photo_id = await db.scalar(
            select(UnitPhoto.id).where(
                UnitPhoto.unit_id == unit.id,
                UnitPhoto.position == payload.position,
            )
        )
        if existing_photo_id is not None:
            raise AppError(
                status_code=409,
                code="CONFLICT",
                message="Photo position already exists for this unit.",
                details={"position": payload.position},
            )
        photo = UnitPhoto(
            id=new_id("pho"),
            unit_id=unit.id,
            url=payload.url.strip(),
            position=payload.position,
        )
        db.add(photo)
        await db.flush()
    return _to_photo_out(photo)


async def list_agent_units(
    db: AsyncSession,
    agent_user_id: str,
    *,
    limit: int = 20,
    cursor: str | None = None,
) -> CursorPage[AgentUnitOut]:
    stmt = (
        select(Unit, Property)
        .join(Property, Property.id == Unit.property_id)
        .where(Property.agent_id == agent_user_id)
    )
    rows = list((await db.execute(_apply_unit_cursor(stmt, limit, cursor))).all())
    has_more = len(rows) > limit
    page_rows = rows[:limit]
    photos_by_unit = await _load_photos_by_unit(db, [unit.id for unit, _ in page_rows])
    items = [
        _to_agent_unit_out(unit, property_record, photos_by_unit.get(unit.id, []))
        for unit, property_record in page_rows
    ]
    next_cursor = (
        _encode_cursor(page_rows[-1][0].created_at, page_rows[-1][0].id)
        if has_more and page_rows
        else None
    )
    return CursorPage(data=items, next_cursor=next_cursor)


async def get_agent_dashboard(
    db: AsyncSession,
    agent_user_id: str,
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
