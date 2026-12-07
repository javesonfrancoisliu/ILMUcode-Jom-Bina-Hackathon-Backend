"""FastAPI application factory, middleware and router wiring."""

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from app.features.admin import admin_router
from app.features.agent_profile import agent_profile_router
from app.features.auth import auth_router
from app.features.billing import billing_router
from app.features.chat import chat_router
from app.features.contacts import contact_router
from app.features.geocode import geocode_router
from app.features.health import health_router, stats_router
from app.features.inquiries import inquiry_router
from app.features.matches import matches_router
from app.features.quota import quota_router
from app.features.student_profile import student_profile_router
from app.features.units import units_router
from app.features.universities import universities_router
from app.shared import (
    Settings,
    configure_logging,
    create_engine_and_sessionmaker,
    error_response,
    get_settings,
    register_exception_handlers,
    register_trace_middleware,
)


def _register_origin_allowlist_middleware(
    app: FastAPI,
    allowed_origins: set[str],
) -> None:
    """Install the origin allowlist middleware."""
    @app.middleware("http")
    async def origin_allowlist_middleware(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        """Reject browser requests from non-allowlisted origins."""
        origin = request.headers.get("origin")
        if origin is not None and origin not in allowed_origins:
            return error_response(
                request=request,
                status_code=403,
                code="FORBIDDEN",
                message="Origin not in allowlist.",
                details={"origin": origin},
            )
        return await call_next(request)


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build and wire the FastAPI application."""
    resolved = settings or get_settings()
    configure_logging()

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        """Manage the async database engine for the app lifetime."""
        engine, session_maker = create_engine_and_sessionmaker(resolved.database_url)
        application.state.engine = engine
        application.state.session_maker = session_maker
        try:
            yield
        finally:
            await engine.dispose()

    application = FastAPI(title="RentAja API", version="0.1.0", lifespan=lifespan)
    application.state.settings = resolved
    application.add_middleware(
        CORSMiddleware,
        allow_origins=resolved.cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "Idempotency-Key"],
        expose_headers=["X-Trace-Id"],
    )
    _register_origin_allowlist_middleware(application, set(resolved.cors_origins))
    register_trace_middleware(application)
    register_exception_handlers(application)
    application.include_router(health_router)
    application.include_router(stats_router, prefix="/api/v1")

    application.include_router(auth_router, prefix="/api/v1")
    application.include_router(agent_profile_router, prefix="/api/v1")
    application.include_router(student_profile_router, prefix="/api/v1")
    application.include_router(universities_router, prefix="/api/v1")
    application.include_router(geocode_router, prefix="/api/v1")

    application.include_router(units_router, prefix="/api/v1")
    application.include_router(quota_router, prefix="/api/v1")
    application.include_router(admin_router, prefix="/api/v1")
    application.include_router(billing_router, prefix="/api/v1")

    application.include_router(contact_router, prefix="/api/v1")
    application.include_router(inquiry_router, prefix="/api/v1")

    application.include_router(matches_router, prefix="/api/v1")
    application.include_router(chat_router, prefix="/api/v1")
    return application


app = create_app()
