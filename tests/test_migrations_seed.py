import subprocess
import sys
from pathlib import Path

from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy import func, inspect, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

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


def _repo_root() -> Path:
    return Path(__file__).resolve().parent.parent


def _run_cli(args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        cwd=_repo_root(),
        capture_output=True,
        text=True,
        check=True,
    )


async def _collect_counts(
    session_maker: async_sessionmaker[AsyncSession],
) -> dict[str, int]:
    async with session_maker() as session:
        return {
            "users": await session.scalar(select(func.count()).select_from(User)) or 0,
            "admins": await session.scalar(
                select(func.count()).select_from(User).where(User.role == "admin")
            )
            or 0,
            "agents": await session.scalar(select(func.count()).select_from(AgentProfile)) or 0,
            "verified_agents": await session.scalar(
                select(func.count())
                .select_from(AgentProfile)
                .where(AgentProfile.verified_at.is_not(None))
            )
            or 0,
            "students": await session.scalar(select(func.count()).select_from(StudentProfile))
            or 0,
            "properties": await session.scalar(select(func.count()).select_from(Property)) or 0,
            "verified_properties": await session.scalar(
                select(func.count()).select_from(Property).where(Property.verified.is_(True))
            )
            or 0,
            "units": await session.scalar(select(func.count()).select_from(Unit)) or 0,
            "published_units": await session.scalar(
                select(func.count()).select_from(Unit).where(Unit.status == "published")
            )
            or 0,
            "draft_units": await session.scalar(
                select(func.count()).select_from(Unit).where(Unit.status == "draft")
            )
            or 0,
            "photos": await session.scalar(select(func.count()).select_from(UnitPhoto)) or 0,
        }


def test_uuid7_produces_version_7_uuids() -> None:
    first = uuid7()
    second = uuid7()
    assert first.version == 7
    assert second.version == 7
    assert first != second


async def test_alembic_cli_schema_drift_and_seed_idempotency() -> None:
    settings = get_settings()
    engine = create_async_engine(settings.database_url)
    session_maker = async_sessionmaker(engine, expire_on_commit=False)

    try:
        _run_cli([sys.executable, "-m", "alembic", "upgrade", "head"])
        _run_cli([sys.executable, "-m", "alembic", "downgrade", "base"])

        async with engine.connect() as conn:
            tables_after_down = await conn.run_sync(
                lambda sync_conn: set(inspect(sync_conn).get_table_names())
            )
        assert EXPECTED_TABLES.isdisjoint(tables_after_down)

        _run_cli([sys.executable, "-m", "alembic", "upgrade", "head"])

        async with engine.connect() as conn:
            def _inspect_schema(sync_conn: Connection) -> tuple[bool, list[object]]:
                inspector = inspect(sync_conn)
                tables = set(inspector.get_table_names())
                assert EXPECTED_TABLES.issubset(tables)

                unit_cols = {col["name"]: col for col in inspector.get_columns("units")}
                assert isinstance(unit_cols["id"]["type"], PGUUID)
                assert isinstance(unit_cols["amenities"]["type"], JSONB)
                assert getattr(unit_cols["created_at"]["type"], "timezone", False) is True
                assert unit_cols["available_from"]["nullable"] is False

                unit_fks = inspector.get_foreign_keys("units")
                assert unit_fks[0]["options"].get("ondelete") == "CASCADE"

                unit_indexes = {idx["name"] for idx in inspector.get_indexes("units")}
                assert "ix_units_status_rent_sen" in unit_indexes

                photo_uniques = {
                    uq["name"] for uq in inspector.get_unique_constraints("unit_photos")
                }
                assert "uq_unit_photos_unit_position" in photo_uniques

                user_checks = {ck["name"] for ck in inspector.get_check_constraints("users")}
                assert {"ck_users_role", "ck_users_status"}.issubset(user_checks)

                mig_ctx = MigrationContext.configure(sync_conn)
                diff = compare_metadata(mig_ctx, Base.metadata)
                return True, diff

            ok, schema_diff = await conn.run_sync(_inspect_schema)
            assert ok is True
            assert schema_diff == []

        _run_cli([sys.executable, "-m", "app.seed"])
        empty_seeded_counts = await _collect_counts(session_maker)
        assert empty_seeded_counts == {
            "users": 31,
            "admins": 1,
            "agents": 6,
            "verified_agents": 4,
            "students": 24,
            "properties": 6,
            "verified_properties": 4,
            "units": 30,
            "published_units": 18,
            "draft_units": 12,
            "photos": 90,
        }

        async with session_maker() as session, session.begin():
            session.add(
                User(
                    id=uuid7(),
                    clerk_user_id="extra_non_seed_user",
                    role="student",
                    email="extra@student.demo",
                    status="active",
                )
            )

        await seed_database(settings.database_url, reset=False)
        after_noop_counts = await _collect_counts(session_maker)
        assert after_noop_counts["users"] == 32

        _run_cli([sys.executable, "-m", "app.seed", "--reset"])
        after_reset_counts = await _collect_counts(session_maker)
        assert after_reset_counts == empty_seeded_counts

        async with session_maker() as session:
            users = (await session.scalars(select(User))).all()
            assert all(user.id.version == 7 for user in users)
            assert all(user.created_at.tzinfo is not None for user in users)
            photos_per_unit = (
                await session.execute(
                    select(UnitPhoto.unit_id, func.count()).group_by(UnitPhoto.unit_id)
                )
            ).all()
            assert len(photos_per_unit) == 30
            assert all(count == 3 for _, count in photos_per_unit)
    finally:
        await engine.dispose()
