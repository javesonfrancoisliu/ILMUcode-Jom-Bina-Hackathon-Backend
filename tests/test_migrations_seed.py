from pathlib import Path

from alembic.config import Config
from sqlalchemy import func, inspect, select
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

from alembic import command
from app.seed import seed_database
from app.shared.config import get_settings
from app.shared.models import (
    AgentProfile,
    Base,
    Property,
    StudentProfile,
    Unit,
    UnitPhoto,
    User,
    uuid7,
)

EXPECTED_TABLES = {
    "users",
    "student_profiles",
    "agent_profiles",
    "properties",
    "units",
    "unit_photos",
}


def _alembic_config() -> Config:
    root = Path(__file__).resolve().parent.parent
    cfg = Config(str(root / "alembic.ini"))
    cfg.set_main_option("script_location", str(root / "alembic"))
    cfg.set_main_option("sqlalchemy.url", get_settings().database_url)
    return cfg


def _run_upgrade(connection: Connection, cfg: Config, revision: str) -> None:
    cfg.attributes["connection"] = connection
    command.upgrade(cfg, revision)


def _run_downgrade(connection: Connection, cfg: Config, revision: str) -> None:
    cfg.attributes["connection"] = connection
    command.downgrade(cfg, revision)


def test_uuid7_produces_version_7_uuids() -> None:
    first = uuid7()
    second = uuid7()
    assert first.version == 7
    assert second.version == 7
    assert first != second


async def test_alembic_upgrade_downgrade_and_seed_reset() -> None:
    cfg = _alembic_config()
    settings = get_settings()
    engine = create_async_engine(settings.database_url)

    try:
        async with engine.begin() as conn:
            await conn.run_sync(_run_upgrade, cfg, "head")
        async with engine.connect() as conn:
            tables_after_up = await conn.run_sync(
                lambda sync_conn: set(inspect(sync_conn).get_table_names())
            )
        assert EXPECTED_TABLES.issubset(tables_after_up)

        async with engine.begin() as conn:
            await conn.run_sync(_run_downgrade, cfg, "base")
        async with engine.connect() as conn:
            tables_after_down = await conn.run_sync(
                lambda sync_conn: set(inspect(sync_conn).get_table_names())
            )
        assert EXPECTED_TABLES.isdisjoint(tables_after_down)

        async with engine.begin() as conn:
            await conn.run_sync(_run_upgrade, cfg, "head")
        await seed_database(settings.database_url, reset=True)
        await seed_database(settings.database_url, reset=False)
        await seed_database(settings.database_url, reset=True)

        async with engine.connect() as conn:
            unit_count = await conn.scalar(select(func.count()).select_from(Unit))
            agent_count = await conn.scalar(select(func.count()).select_from(AgentProfile))
            student_count = await conn.scalar(select(func.count()).select_from(StudentProfile))
            property_count = await conn.scalar(select(func.count()).select_from(Property))
            photo_count = await conn.scalar(select(func.count()).select_from(UnitPhoto))
            admin_user = await conn.scalar(
                select(User).where(User.email == "admin@rentaja.demo")
            )

        assert unit_count == 30
        assert agent_count == 6
        assert student_count == 24
        assert property_count == 6
        assert photo_count == 90
        assert admin_user is not None
        assert Base.metadata.tables.keys() >= EXPECTED_TABLES
    finally:
        await engine.dispose()
