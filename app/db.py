"""Async database engine and session factory."""

from __future__ import annotations

from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.models import Base
from app.shared.config import get_settings

settings = get_settings()


def _async_url(url: str) -> str:
    """Accept plain postgres URLs by selecting the psycopg (v3) async driver."""
    for prefix in ("postgresql://", "postgres://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix) :]
    return url


engine = create_async_engine(_async_url(settings.database_url), pool_pre_ping=True)
SessionLocal = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)


async def get_session() -> AsyncIterator[AsyncSession]:
    """Yield a request-scoped database session."""
    async with SessionLocal() as session:
        yield session


async def init_models() -> None:
    """Create tables directly (local bootstrap; Alembic owns real migrations)."""
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
