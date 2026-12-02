from fastapi import APIRouter
from httpx import ASGITransport, AsyncClient
from pydantic import BaseModel

from app.main import create_app
from app.shared import AppError, Settings


async def test_healthz_returns_ok_and_trace_id() -> None:
    app = create_app()
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert response.headers["x-trace-id"].startswith("req_")


async def test_public_stats_returns_counts() -> None:
    app = create_app()
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.get("/api/v1/stats/public")
    assert response.status_code == 200
    body = response.json()
    assert set(body.keys()) == {"units_count", "agents_count"}
    assert isinstance(body["units_count"], int)
    assert isinstance(body["agents_count"], int)


async def test_unknown_route_uses_shared_error_envelope() -> None:
    app = create_app()
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.get("/api/v1/does-not-exist")
    assert response.status_code == 404
    body = response.json()
    assert body["code"] == "NOT_FOUND"
    assert isinstance(body["message"], str)
    assert body["details"] is None
    assert body["trace_id"].startswith("req_")
    assert response.headers["x-trace-id"] == body["trace_id"]


async def test_app_error_and_validation_error_use_shared_envelope() -> None:
    app = create_app()
    probe_router = APIRouter()

    class ProbeBody(BaseModel):
        rent_sen: int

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
        bad_res = await client.post("/api/v1/probe-validation", json={"rent_sen": "bad"})

    assert quota_res.status_code == 402
    assert quota_res.json()["code"] == "LISTING_LIMIT_REACHED"
    assert quota_res.json()["details"] == {"limit": 5, "used": 5}
    assert quota_res.json()["trace_id"].startswith("req_")

    assert bad_res.status_code == 422
    assert bad_res.json()["code"] == "VALIDATION_ERROR"
    assert "errors" in bad_res.json()["details"]
    assert bad_res.json()["trace_id"].startswith("req_")


async def test_cors_allows_configured_origin_and_blocks_unknown_origin() -> None:
    settings = Settings(cors_origins="http://localhost:3000, https://rentaja.vercel.app")
    assert settings.cors_origins == ["http://localhost:3000", "https://rentaja.vercel.app"]
    app = create_app(settings=settings)
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        allowed = await client.options(
            "/api/v1/stats/public",
            headers={
                "Origin": "https://rentaja.vercel.app",
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "Authorization",
            },
        )
        blocked = await client.options(
            "/api/v1/stats/public",
            headers={
                "Origin": "https://evil.example.com",
                "Access-Control-Request-Method": "GET",
            },
        )
    assert allowed.status_code == 200
    assert allowed.headers.get("access-control-allow-origin") == "https://rentaja.vercel.app"
    assert "access-control-allow-origin" not in blocked.headers
