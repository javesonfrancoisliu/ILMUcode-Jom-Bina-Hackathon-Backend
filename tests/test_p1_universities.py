import pytest
from httpx import ASGITransport, AsyncClient

from app.features.student_profile.schemas import StudentProfileUpdate
from app.features.student_profile.service import update_student_profile
from app.main import create_app
from app.services.matching.scoring import commute_km, commute_score
from app.services.universities import (
    UNIVERSITY_CATALOG,
    UniversityDirectory,
    load_directory,
    normalize_name,
    seed_university_catalog,
)
from app.shared import Settings, User, create_engine_and_sessionmaker, new_id
from tests.helpers import make_profile, make_unit

PUBLIC_UNIVERSITY_SHORT_NAMES = {
    "UM",
    "USM",
    "UKM",
    "UPM",
    "UTM",
    "UiTM",
    "IIUM",
    "UNIMAS",
    "UMS",
    "UUM",
    "UPSI",
    "UMT",
    "UMK",
    "UPNM",
    "USIM",
    "UniSZA",
    "UTHM",
    "UTeM",
    "UniMAP",
    "UMPSA",
}
UNIVERSITY_TYPES = {"public", "private", "foreign_branch"}


def test_normalize_name_collapses_case_and_spacing() -> None:
    assert normalize_name("  UNIVERSITI   Malaya ") == "universiti malaya"
    assert normalize_name(None) == ""
    assert normalize_name("   ") == ""


def test_catalog_ids_names_and_aliases_are_unique() -> None:
    ids = [entry.id for entry in UNIVERSITY_CATALOG]
    assert len(ids) == len(set(ids))
    keys: list[str] = []
    for entry in UNIVERSITY_CATALOG:
        keys.append(normalize_name(entry.name))
        keys.extend(normalize_name(alias) for alias in entry.aliases)
        if entry.short_name:
            keys.append(normalize_name(entry.short_name))
    assert len(keys) == len(set(keys))


def test_catalog_lists_every_public_university_and_valid_types() -> None:
    public = {
        entry.short_name for entry in UNIVERSITY_CATALOG if entry.type == "public"
    }
    assert public >= PUBLIC_UNIVERSITY_SHORT_NAMES
    assert {entry.type for entry in UNIVERSITY_CATALOG} <= UNIVERSITY_TYPES
    assert len(UNIVERSITY_CATALOG) >= 60


def test_catalog_coordinates_are_paired_and_inside_malaysia() -> None:
    for entry in UNIVERSITY_CATALOG:
        assert entry.lat is not None
        assert entry.lng is not None
        assert 0.8 <= entry.lat <= 7.5
        assert 99.0 <= entry.lng <= 119.5


def _resolved_name(directory: UniversityDirectory, typed: str | None) -> str | None:
    record = directory.resolve(typed)
    return record.name if record else None


def test_directory_resolves_name_short_name_and_alias() -> None:
    directory = UniversityDirectory(UNIVERSITY_CATALOG)
    assert _resolved_name(directory, "UM") == "Universiti Malaya"
    assert _resolved_name(directory, "  universiti   MALAYA ") == "Universiti Malaya"
    assert _resolved_name(directory, "UKM") == "Universiti Kebangsaan Malaysia"
    assert _resolved_name(directory, "Taylor's") == "Taylor's University"
    assert _resolved_name(directory, "Unknown College") is None
    assert _resolved_name(directory, None) is None
    assert _resolved_name(directory, "") is None


def test_directory_keeps_legacy_campus_coordinates() -> None:
    directory = UniversityDirectory(UNIVERSITY_CATALOG)
    sunway = directory.resolve("Sunway University")
    assert sunway is not None
    assert sunway.lat == pytest.approx(3.0665, abs=1e-4)
    assert sunway.lng == pytest.approx(101.6036, abs=1e-4)
    utm_kl = directory.resolve("utm kl")
    assert utm_kl is not None
    assert utm_kl.lat is not None


def test_commute_uses_campus_coordinates_carried_on_the_profile() -> None:
    near = make_unit("un_near")
    with_campus = make_profile()
    without_campus = make_profile(campus_lat=None, campus_lng=None)

    assert commute_km(with_campus, near) is not None
    assert commute_km(without_campus, near) is None
    assert commute_score(without_campus, near) == 65
    assert commute_score(with_campus, near) > 65


async def test_seed_is_idempotent_and_public_list_endpoint_filters() -> None:
    settings = Settings()
    engine, session_maker = create_engine_and_sessionmaker(settings.database_url)
    try:
        async with session_maker() as session, session.begin():
            await seed_university_catalog(session)
            await seed_university_catalog(session)
    finally:
        await engine.dispose()

    app = create_app(settings=Settings(database_url=settings.database_url))
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        everything = await client.get("/api/v1/universities")
        malaya = await client.get("/api/v1/universities", params={"q": "malaya"})
        by_short_name = await client.get("/api/v1/universities", params={"q": "UKM"})
        foreign = await client.get(
            "/api/v1/universities", params={"type": "foreign_branch"}
        )
        bad_type = await client.get("/api/v1/universities", params={"type": "nope"})

    assert everything.status_code == 200
    items = everything.json()
    assert len(items) == len(UNIVERSITY_CATALOG)
    assert set(items[0].keys()) == {"id", "name", "short_name", "type", "lat", "lng"}
    assert "Universiti Malaya" in [item["name"] for item in malaya.json()]
    assert [item["name"] for item in by_short_name.json()] == [
        "Universiti Kebangsaan Malaysia"
    ]
    assert foreign.status_code == 200
    assert {item["type"] for item in foreign.json()} == {"foreign_branch"}
    assert "Monash University Malaysia" in [item["name"] for item in foreign.json()]
    assert bad_type.status_code == 422


async def test_student_profile_update_stores_canonical_university_name() -> None:
    settings = Settings()
    engine, session_maker = create_engine_and_sessionmaker(settings.database_url)
    user_id = new_id("usr")
    try:
        async with session_maker() as session:
            await seed_university_catalog(session)
            await session.commit()
            user = User(
                id=user_id,
                clerk_user_id=f"clerk_{user_id}",
                role="student",
                email=f"{user_id}@student.demo",
                status="active",
            )
            session.add(user)
            await session.commit()

            known = await update_student_profile(
                session, user, StudentProfileUpdate(university="um")
            )
            assert known.university == "Universiti Malaya"

            custom = await update_student_profile(
                session, user, StudentProfileUpdate(university="Totally Custom College")
            )
            assert custom.university == "Totally Custom College"

            directory = await load_directory(session)
            assert directory.resolve("Universiti Malaya") is not None
            await session.delete(user)
            await session.commit()
    finally:
        await engine.dispose()


async def test_migration_0007_backfills_missing_coordinates_idempotently() -> None:
    import subprocess
    import sys

    from sqlalchemy import update

    from app.models.university import University

    settings = Settings()
    engine, session_maker = create_engine_and_sessionmaker(settings.database_url)
    try:
        async with session_maker() as session, session.begin():
            await seed_university_catalog(session)
            await session.execute(
                update(University)
                .where(University.id == "usm")
                .values(lat=None, lng=None)
            )
            await session.execute(
                update(University)
                .where(University.id == "um")
                .values(lat=3.9999, lng=101.9999)
            )

        subprocess.run(
            [sys.executable, "-m", "alembic", "downgrade", "0006_universities"],
            check=True,
        )
        subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            check=True,
        )
        subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            check=True,
        )

        async with session_maker() as session:
            usm = await session.get(University, "usm")
            assert usm is not None
            assert usm.lat is not None
            assert usm.lng is not None
            um = await session.get(University, "um")
            assert um is not None
            assert float(um.lat or 0) == pytest.approx(3.9999, abs=1e-4)
            assert float(um.lng or 0) == pytest.approx(101.9999, abs=1e-4)

        async with session_maker() as session, session.begin():
            await session.execute(
                update(University)
                .where(University.id == "um")
                .values(lat=3.1209, lng=101.6538)
            )
    finally:
        await engine.dispose()
