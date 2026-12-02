from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.features.health import health_router, stats_router
from app.shared import (
    Settings,
    configure_logging,
    create_engine_and_sessionmaker,
    get_settings,
    register_exception_handlers,
    register_trace_middleware,
)


def create_app(settings: Settings | None = None) -> FastAPI:
    resolved = settings or get_settings()
    configure_logging()

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        engine, session_maker = create_engine_and_sessionmaker(resolved.database_url)
        application.state.engine = engine
        application.state.session_maker = session_maker
        yield
        await engine.dispose()

    application = FastAPI(title="RentAja API", version="0.1.0", lifespan=lifespan)
    application.add_middleware(
        CORSMiddleware,
        allow_origins=resolved.cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "Idempotency-Key"],
        expose_headers=["X-Trace-Id"],
    )
    register_trace_middleware(application)
    register_exception_handlers(application)
    application.include_router(health_router)
    application.include_router(stats_router, prefix="/api/v1")
    return application


app = create_app()
