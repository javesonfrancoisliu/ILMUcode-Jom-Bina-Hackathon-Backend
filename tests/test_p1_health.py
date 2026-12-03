import json
from datetime import date
from typing import Annotated, cast

import pytest
import structlog.testing
from fastapi import APIRouter, Depends, HTTPException
from httpx import ASGITransport, AsyncClient
from pydantic import BaseModel, field_validator
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.main import create_app
from app.shared import (
    AgentProfile,
    AppError,
    Property,
    Settings,
    Unit,
    User,
    create_engine_and_sessionmaker,
    get_db,
    get_settings,
    new_id,
)


def _assert_error_envelope(
    body: dict[str, object],
    expected_code: str,
    header_trace_id: str | None,
) -> None:
    assert set(body.keys()) == {"code", "message", "details", "trace_id"}
    assert body["code"] == expected_code
    assert isinstance(body["message"], str) and body["message"]
    trace_id = body["trace_id"]
    assert isinstance(trace_id, str) and len(trace_id) >= 4
    assert header_trace_id == trace_id


async def test_healthz_trace_id_generation_forwarding_and_invalid_fallback() -> None:
    app = create_app()
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        generated = await client.get("/healthz")
        forwarded = await client.get("/healthz", headers={"X-Trace-Id": "req_custom_123"})
        invalid = await client.get("/healthz", headers={"X-Trace-Id": "bad id !!"})

    assert generated.status_code == 200
    assert generated.json() == {"status": "ok"}
    assert generated.headers["x-trace-id"].startswith("req_")
    assert forwarded.status_code == 200
    assert forwarded.headers["x-trace-id"] == "req_custom_123"
    assert invalid.status_code == 200
    assert invalid.headers["x-trace-id"].startswith("req_")
    assert invalid.headers["x-trace-id"] != "bad id !!"


async def test_public_stats_returns_counts() -> None:
    base_settings = Settings()
    engine, session_maker = create_engine_and_sessionmaker(base_settings.database_url)
    try:
        async with session_maker() as session, session.begin():
            await session.execute(text("TRUNCATE TABLE users CASCADE"))
            agent_id = new_id("usr")
            session.add(
                User(
                    id=agent_id,
                    clerk_user_id="stats_agent_01",
                    role="agent",
                    email="stats_agent@agent.demo",
                    status="active",
                )
            )
            await session.flush()
            session.add(AgentProfile(user_id=agent_id, display_name="Stats Agent"))
            await session.flush()
            property_id = new_id("prp")
            session.add(Property(id=property_id, agent_id=agent_id, area="Sunway", verified=True))
            await session.flush()
            session.add_all(
                [
                    Unit(
                        id=new_id("un"),
                        property_id=property_id,
                        title="Published Unit",
                        rent_sen=60000,
                        available_from=date(2026, 7, 1),
                        status="published",
                    ),
                    Unit(
                        id=new_id("un"),
                        property_id=property_id,
                        title="Draft Unit",
                        rent_sen=60000,
                        available_from=date(2026, 7, 1),
                        status="draft",
                    ),
                ]
            )
    finally:
        await engine.dispose()

    app = create_app(settings=Settings(database_url=base_settings.database_url))
    async with (
        app.router.lifespan_context(app),
        AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client,
    ):
        response = await client.get("/api/v1/stats/public")
    assert response.status_code == 200
    assert response.json() == {"units_count": 1, "agents_count": 1}


async def test_http_exception_envelope_and_header_propagation() -> None:
    app = create_app()
    probe_router = APIRouter()

    @probe_router.get("/probe-401")
    async def probe_401() -> None:
        raise HTTPException(
            status_code=401,
            detail="Missing token",
            headers={"WWW-Authenticate": "Bearer"},
        )

    @probe_router.get("/probe-418")
    async def probe_418() -> None:
        raise HTTPException(status_code=418, detail="Teapot")

    app.include_router(probe_router, prefix="/api/v1")
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        not_found = await client.get("/api/v1/does-not-exist")
        unauth = await client.get("/api/v1/probe-401")
        teapot = await client.get("/api/v1/probe-418")

    assert not_found.status_code == 404
    _assert_error_envelope(not_found.json(), "NOT_FOUND", not_found.headers.get("x-trace-id"))

    assert unauth.status_code == 401
    assert unauth.headers.get("www-authenticate") == "Bearer"
    _assert_error_envelope(unauth.json(), "UNAUTHORIZED", unauth.headers.get("x-trace-id"))

    assert teapot.status_code == 418
    _assert_error_envelope(teapot.json(), "HTTP_ERROR", teapot.headers.get("x-trace-id"))


async def test_app_error_and_pydantic_value_error_validation_envelope() -> None:
    app = create_app()
    probe_router = APIRouter()

    class ProbeBody(BaseModel):
        rent_sen: int

        @field_validator("rent_sen")
        @classmethod
        def must_be_positive(cls, value: int) -> int:
            if value <= 0:
                raise ValueError("must be positive")
            return value

    @probe_router.post("/probe-validation")
    async def probe_validation(payload: ProbeBody) -> dict[str, int]:
        return {"rent_sen": payload.rent_sen}

    @probe_router.get("/probe-app-error")
    async def probe_app_error() -> None:
        raise AppError(
            status_code=402,
            code="LISTING_LIMIT_REACHED",
            message="Free plan allows 5 active listings.",
            details={"limit": 5, "used": 5},
        )

    app.include_router(probe_router, prefix="/api/v1")
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        quota_res = await client.get("/api/v1/probe-app-error")
        bad_res = await client.post("/api/v1/probe-validation", json={"rent_sen": -10})

    assert quota_res.status_code == 402
    _assert_error_envelope(
        quota_res.json(),
        "LISTING_LIMIT_REACHED",
        quota_res.headers.get("x-trace-id"),
    )
    assert bad_res.status_code == 422
    bad_body = bad_res.json()
    _assert_error_envelope(bad_body, "VALIDATION_ERROR", bad_res.headers.get("x-trace-id"))
    assert isinstance(bad_body["details"], dict)
    assert isinstance(bad_body["details"]["errors"], list)


async def test_unexpected_error_returns_redacted_500_and_logs_trace_id() -> None:
    app = create_app()
    probe_router = APIRouter()

    @probe_router.get("/probe-boom")
    async def probe_boom() -> None:
        raise RuntimeError("boom_secret_detail")

    app.include_router(probe_router, prefix="/api/v1")
    with structlog.testing.capture_logs() as logs:
        async with AsyncClient(
            transport=ASGITransport(app=app, raise_app_exceptions=False),
            base_url="http://test",
        ) as client:
            response = await client.get("/api/v1/probe-boom")

    assert response.status_code == 500
    body = response.json()
    _assert_error_envelope(body, "INTERNAL_ERROR", response.headers.get("x-trace-id"))
    assert body["details"] is None
    assert "boom_secret_detail" not in response.text
    events = {entry["event"]: entry for entry in logs}
    assert "unhandled_exception" in events
    assert events["unhandled_exception"]["trace_id"] == body["trace_id"]
    assert "request_completed" in events
    assert events["request_completed"]["trace_id"] == body["trace_id"]


async def test_cors_allows_configured_origin_and_returns_403_for_unknown() -> None:
    settings = Settings(cors_origins='["http://localhost:3000", "https://rentaja.vercel.app"]')
    app = create_app(settings=settings)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client,
    ):
        allowed_preflight = await client.options(
            "/api/v1/stats/public",
            headers={
                "Origin": "https://rentaja.vercel.app",
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "Authorization",
            },
        )
        allowed_get = await client.get(
            "/api/v1/stats/public",
            headers={"Origin": "https://rentaja.vercel.app"},
        )
        blocked_preflight = await client.options(
            "/api/v1/stats/public",
            headers={
                "Origin": "https://evil.example.com",
                "Access-Control-Request-Method": "GET",
            },
        )
        blocked_get = await client.get(
            "/api/v1/stats/public",
            headers={"Origin": "https://evil.example.com"},
        )

    assert allowed_preflight.status_code == 200
    assert (
        allowed_preflight.headers.get("access-control-allow-origin")
        == "https://rentaja.vercel.app"
    )
    assert allowed_get.status_code == 200
    assert allowed_get.headers.get("access-control-allow-origin") == "https://rentaja.vercel.app"
    assert "X-Trace-Id" in allowed_get.headers.get("access-control-expose-headers", "")
    assert blocked_preflight.status_code == 403
    _assert_error_envelope(
        blocked_preflight.json(),
        "FORBIDDEN",
        blocked_preflight.headers.get("x-trace-id"),
    )
    assert blocked_get.status_code == 403
    _assert_error_envelope(
        blocked_get.json(),
        "FORBIDDEN",
        blocked_get.headers.get("x-trace-id"),
    )


async def test_lifespan_initializes_and_disposes_db_and_get_db_guards_uninit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = create_app()
    probe_router = APIRouter()

    @probe_router.get("/probe-db")
    async def probe_db(db: Annotated[AsyncSession, Depends(get_db)]) -> dict[str, bool]:
        return {"has_session": isinstance(db, AsyncSession)}

    app.include_router(probe_router, prefix="/api/v1")

    with pytest.raises(RuntimeError, match="not initialized"):
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as uninit_client:
            await uninit_client.get("/api/v1/probe-db")

    original_dispose = AsyncEngine.dispose
    dispose_calls: list[AsyncEngine] = []

    async def tracked_dispose(self: AsyncEngine, close: bool = True) -> None:
        dispose_calls.append(self)
        await original_dispose(self, close=close)

    monkeypatch.setattr(AsyncEngine, "dispose", tracked_dispose)
    async with app.router.lifespan_context(app):
        assert hasattr(app.state, "engine")
        assert hasattr(app.state, "session_maker")
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            response = await client.get("/api/v1/probe-db")
        assert response.status_code == 200
        assert response.json() == {"has_session": True}

    assert dispose_calls == [app.state.engine]


def test_settings_cors_variants_and_validation() -> None:
    assert Settings(cors_origins="http://localhost:3000, https://a.test").cors_origins == [
        "http://localhost:3000",
        "https://a.test",
    ]
    assert Settings(cors_origins='["http://localhost:3000"]').cors_origins == [
        "http://localhost:3000"
    ]
    assert Settings(cors_origins="").cors_origins == []
    assert Settings(cors_origins=["http://localhost:3000"]).cors_origins == [
        "http://localhost:3000"
    ]
    with pytest.raises((ValueError, json.JSONDecodeError)):
        Settings(cors_origins='{"not": "a list"}')
    with pytest.raises(ValueError):
        Settings(cors_origins=cast(list[str], ["http://localhost:3000", 123]))
    with pytest.raises(ValueError):
        Settings(cors_origins="*")
    with pytest.raises(ValueError):
        Settings(free_listing_limit=0)
    with pytest.raises(ValueError):
        Settings(cors_origins=cast(list[str], 123))
    assert isinstance(get_settings(), Settings)


async def test_openapi_exposes_all_p1_endpoints() -> None:
    app = create_app()
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.get("/openapi.json")
    assert response.status_code == 200
    paths = response.json()["paths"]
    expected_methods: dict[str, set[str]] = {
        "/healthz": {"get"},
        "/api/v1/stats/public": {"get"},
        "/api/v1/me": {"get"},
        "/api/v1/units": {"get", "post"},
        "/api/v1/units/{unit_id}": {"get", "patch"},
        "/api/v1/properties": {"post"},
        "/api/v1/units/{unit_id}/photos": {"post"},
        "/api/v1/units/{unit_id}/publish": {"post"},
        "/api/v1/agent/units": {"get"},
        "/api/v1/agent/dashboard": {"get"},
        "/api/v1/admin/verifications": {"get"},
        "/api/v1/admin/verifications/{agent_user_id}": {"patch"},
        "/api/v1/admin/listings": {"get"},
        "/api/v1/admin/listings/{unit_id}": {"patch"},
        "/api/v1/billing/plan": {"get"},
    }
    for path, methods in expected_methods.items():
        assert path in paths
        assert methods.issubset(set(paths[path].keys()))
