import logging
from datetime import UTC, date, datetime

import httpx
import pytest
import structlog.testing
from httpx import ASGITransport, AsyncClient

from app.features.auth.jwks import _get_jwk_client, clear_jwks_cache
from app.features.contacts.notifications import notify_new_contact_request
from app.features.geocode.schemas import GeocodeResultOut
from app.features.geocode.service import clear_geocode_cache, search_malaysia_locations
from app.main import create_app
from app.shared import (
    AgentProfile,
    ContactRequest,
    Settings,
    StudentProfile,
    Unit,
    User,
    configure_logging,
)
from scripts.seed_demo import build_seed_photo_urls


async def test_root_and_healthz_probes_return_ok_and_suppress_healthy_logs() -> None:
    app = create_app()
    with structlog.testing.capture_logs() as cap_logs:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            root_get = await client.get("/")
            root_head = await client.head("/")
            hz_get = await client.get("/healthz")
            hz_head = await client.head("/healthz")

    assert root_get.status_code == 200
    assert root_get.json() == {"status": "ok"}
    assert root_head.status_code == 200
    assert hz_get.status_code == 200
    assert hz_head.status_code == 200

    completed = [entry for entry in cap_logs if entry.get("event") == "request_completed"]
    assert completed == []

    configure_logging()
    uvicorn_access = logging.getLogger("uvicorn.access")
    health_record = logging.LogRecord(
        name="uvicorn.access",
        level=logging.INFO,
        pathname="",
        lineno=0,
        msg='%s - "%s %s HTTP/%s" %d',
        args=("10.0.0.1:1234", "GET", "/healthz", "1.1", 200),
        exc_info=None,
    )
    api_record = logging.LogRecord(
        name="uvicorn.access",
        level=logging.INFO,
        pathname="",
        lineno=0,
        msg='%s - "%s %s HTTP/%s" %d',
        args=("10.0.0.1:1234", "GET", "/api/v1/units", "1.1", 200),
        exc_info=None,
    )
    assert uvicorn_access.filter(health_record) is False
    assert bool(uvicorn_access.filter(api_record)) is True


def test_jwks_client_uses_hourly_cache_and_ttl() -> None:
    clear_jwks_cache()
    client = _get_jwk_client("https://clerk.example/.well-known/jwks.json")
    assert client.jwk_set_cache is not None
    assert client.jwk_set_cache.lifespan >= 3600
    assert client.timeout <= 10


async def test_geocode_falls_back_to_photon_and_stale_cache(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_geocode_cache()
    calls: list[str] = []

    class FakeAsyncClient:
        def __init__(self, timeout: float) -> None:
            self.timeout = timeout

        async def __aenter__(self) -> "FakeAsyncClient":
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

        async def get(
            self,
            url: str,
            *,
            params: dict[str, str],
            headers: dict[str, str],
        ) -> httpx.Response:
            calls.append(url)
            request = httpx.Request("GET", url, params=params, headers=headers)
            if "nominatim" in url:
                return httpx.Response(
                    status_code=429,
                    json={"error": "rate_limited"},
                    request=request,
                )
            return httpx.Response(
                status_code=200,
                json={
                    "features": [
                        {
                            "geometry": {"coordinates": [101.6012, 3.0689]},
                            "properties": {
                                "name": "Sunway Pyramid",
                                "street": "Jalan PJS 11/15",
                                "city": "Subang Jaya",
                                "state": "Selangor",
                                "countrycode": "MY",
                            },
                        }
                    ]
                },
                request=request,
            )

    monkeypatch.setattr("app.features.geocode.service._build_async_client", FakeAsyncClient)
    settings = Settings(nominatim_min_interval_seconds=0.0)

    with structlog.testing.capture_logs() as cap_logs:
        results = await search_malaysia_locations(settings, query="Sunway Pyramid", limit=5)

    assert len(results) == 1
    assert isinstance(results[0], GeocodeResultOut)
    assert results[0].lat == pytest.approx(3.0689)
    assert results[0].lng == pytest.approx(101.6012)
    assert "Subang Jaya" in results[0].area
    assert any("photon" in url for url in calls)
    warn_events = [entry for entry in cap_logs if entry.get("event") == "geocode_lookup_failed"]
    assert warn_events and warn_events[0].get("status_code") == 429

    class FailingAsyncClient(FakeAsyncClient):
        async def get(
            self,
            url: str,
            *,
            params: dict[str, str],
            headers: dict[str, str],
        ) -> httpx.Response:
            request = httpx.Request("GET", url, params=params, headers=headers)
            return httpx.Response(status_code=503, json={}, request=request)

    monkeypatch.setattr("app.features.geocode.service._build_async_client", FailingAsyncClient)
    from app.features.geocode import service as geocode_service

    now = 1_000_000.0
    monkeypatch.setattr("app.features.geocode.service.time.monotonic", lambda: now)
    geocode_service._geocode_cache[("search", "sunway pyramid:5")] = (now - 1200.0, results)

    stale_results = await search_malaysia_locations(settings, query="Sunway Pyramid", limit=5)
    assert stale_results == results


async def test_resend_4xx_logs_structured_warning_without_traceback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeResendClient:
        def __init__(self, timeout: float) -> None:
            self.timeout = timeout

        async def __aenter__(self) -> "FakeResendClient":
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

        async def post(
            self,
            url: str,
            *,
            headers: dict[str, str],
            json: dict[str, object],
        ) -> httpx.Response:
            request = httpx.Request("POST", url, headers=headers, json=json)
            return httpx.Response(
                status_code=403,
                json={"statusCode": 403, "message": "domain not verified"},
                request=request,
            )

    monkeypatch.setattr("app.features.contacts.notifications.httpx.AsyncClient", FakeResendClient)
    settings = Settings(resend_api_key="re_test_123")
    agent_user = User(id="usr_agent", role="agent", email="agent@example.com")
    agent_profile = AgentProfile(
        user_id="usr_agent",
        display_name="Faizal",
        agency_name="Faizal Properties",
    )
    student_user = User(
        id="usr_student",
        role="student",
        email="student@example.com",
        full_name="Aina",
    )
    student_profile = StudentProfile(
        user_id="usr_student",
        university="UM",
        phone="0123456789",
    )
    unit = Unit(
        id="un_1",
        property_id="prp_1",
        title="Studio Room",
        rent_sen=80000,
        available_from=date(2027, 1, 1),
    )
    contact_request = ContactRequest(
        id="cr_1",
        unit_id="un_1",
        student_id="usr_student",
        agent_id="usr_agent",
        share_phone=False,
        created_at=datetime.now(UTC),
    )

    with structlog.testing.capture_logs() as cap_logs:
        await notify_new_contact_request(
            settings,
            agent_user=agent_user,
            agent=agent_profile,
            student=student_user,
            student_profile=student_profile,
            unit=unit,
            request=contact_request,
        )

    rejected = [
        entry for entry in cap_logs if entry.get("event") == "contact_notification_rejected"
    ]
    assert len(rejected) == 1
    assert rejected[0]["status_code"] == 403
    assert "exc_info" not in rejected[0]
    assert "exception" not in rejected[0]


def test_seed_demo_builds_real_non_placeholder_photo_urls() -> None:
    urls = build_seed_photo_urls(unit_index=0, count=3, base_url="https://rentaja-web.vercel.app/seed")
    assert len(urls) == 3
    assert all(url.startswith("https://rentaja-web.vercel.app/seed/room-") for url in urls)
    assert all("rentaja.demo" not in url for url in urls)
    assert len(set(urls)) == 3
