import subprocess
import sys

from sqlalchemy import func, inspect, select, text

from app.shared import (
    Property,
    Settings,
    Unit,
    UnitPhoto,
    User,
    create_engine_and_sessionmaker,
    new_id,
)

EXPECTED_TABLES = {
    "users",
    "student_profiles",
    "agent_profiles",
    "properties",
    "units",
    "unit_photos",
    "match_runs",
    "match_bundles",
}


def _run_cli(args: list[str]) -> None:
    subprocess.run(args, check=True)


def test_new_id_prefixes() -> None:
    first = new_id("usr")
    second = new_id("usr")
    assert first.startswith("usr_")
    assert second.startswith("usr_")
    assert first != second
    assert new_id("prp").startswith("prp_")
    assert new_id("un").startswith("un_")
    assert new_id("pho").startswith("pho_")


async def test_alembic_schema_and_demo_seed_idempotency() -> None:
    settings = Settings()
    _run_cli([sys.executable, "-m", "alembic", "upgrade", "head"])

    engine, session_maker = create_engine_and_sessionmaker(settings.database_url)
    try:
        async with engine.connect() as conn:
            tables = await conn.run_sync(
                lambda sync_conn: set(inspect(sync_conn).get_table_names())
            )
        assert EXPECTED_TABLES.issubset(tables)

        async with session_maker() as session, session.begin():
            await session.execute(
                text(
                    "TRUNCATE TABLE unit_photos, units, properties, "
                    "agent_profiles, student_profiles, users CASCADE"
                )
            )

        _run_cli([sys.executable, "-m", "scripts.seed_demo"])
        _run_cli([sys.executable, "-m", "scripts.seed_demo"])

        async with session_maker() as session:
            users_count = await session.scalar(select(func.count(User.id)))
            properties_count = await session.scalar(select(func.count(Property.id)))
            units_count = await session.scalar(select(func.count(Unit.id)))
            photos_count = await session.scalar(select(func.count(UnitPhoto.id)))
            assert (users_count or 0) >= 9
            assert (properties_count or 0) >= 2
            assert (units_count or 0) >= 5
            assert (photos_count or 0) >= 5
    finally:
        await engine.dispose()
