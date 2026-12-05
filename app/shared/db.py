from collections.abc import AsyncIterator

from fastapi import Request
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)


def normalize_database_url(database_url: str) -> str:
    for prefix in ("postgresql://", "postgres://"):
        if database_url.startswith(prefix):
            return f"postgresql+psycopg://{database_url[len(prefix):]}"
    return database_url


def _normalize_async_database_url(database_url: str) -> str:
    return normalize_database_url(database_url)


def format_alembic_database_url(database_url: str) -> str:
    return normalize_database_url(database_url).replace("%", "%%")


def create_engine_and_sessionmaker(
    database_url: str,
) -> tuple[AsyncEngine, async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(normalize_database_url(database_url), pool_pre_ping=True)
    session_maker = async_sessionmaker(engine, expire_on_commit=False)
    return engine, session_maker


async def get_db(request: Request) -> AsyncIterator[AsyncSession]:
    session_maker = getattr(request.app.state, "session_maker", None)
    if not isinstance(session_maker, async_sessionmaker):
        raise RuntimeError("Database session maker is not initialized")
    async with session_maker() as session:
        yield session
