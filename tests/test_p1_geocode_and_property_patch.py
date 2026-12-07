import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from app.features.auth import clear_jwks_cache
from app.main import create_app
from app.shared import Settings, User, create_engine_and_sessionmaker, new_id
from tests.test_p1_units import (
    _assert_error_envelope,
    _generate_rsa_jwk_pair,
    _sign_token,
)


async def _seed_users(database_url: str) -> dict[str, str]:
    engine, session_maker = create_engine_and_sessionmaker(database_url)
    try:
        async with session_maker() as session, session.begin():
            await session.execute(text("TRUNCATE TABLE users CASCADE"))
            agent1_id = new_id("usr")
            agent2_id = new_id("usr")
            student_id = new_id("usr")
            session.add_all(
                [
                    User(
                        id=agent1_id,
                        clerk_user_id="clerk_geo_agent1",
                        email="geo.agent1@example.com",
                        role="agent",
                        status="active",
                    ),
                    User(
                        id=agent2_id,
                        clerk_user_id="clerk_geo_agent2",
                        email="geo.agent2@example.com",
                        role="agent",
                        status="active",
                    ),
                    User(
                        id=student_id,
                        clerk_user_id="clerk_geo_student",
                        email="geo.student@example.com",
                        role="student",
                        status="active",
                    ),
                ]
            )
            await session.flush()
            return {
                "agent1_id": agent1_id,
                "agent2_id": agent2_id,
                "student_id": student_id,
            }
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_patch_property_rbac_validation_and_persistence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    base_settings = Settings()
    await _seed_users(base_settings.database_url)

    private_key, jwks = _generate_rsa_jwk_pair()
    clear_jwks_cache()
    monkeypatch.setattr("jwt.jwks_client.PyJWKClient.fetch_data", lambda self: jwks)

    settings = base_settings.model_copy(
        update={
            "clerk_jwks_url": "https://clerk.test/.well-known/jwks.json",
            "clerk_issuer": "https://clerk.test",
            "clerk_audience": "",
        }
    )
    app = create_app(settings)

    agent1_token = _sign_token(private_key, sub="clerk_geo_agent1")
    agent2_token = _sign_token(private_key, sub="clerk_geo_agent2")
    student_token = _sign_token(private_key, sub="clerk_geo_student")

    transport = ASGITransport(app=app)
    async with app.router.lifespan_context(app), AsyncClient(
        transport=transport, base_url="http://testserver"
    ) as client:
        create_res = await client.post(
            "/api/v1/properties",
            headers={"Authorization": f"Bearer {agent1_token}"},
            json={
                "area": "Cyberjaya",
                "public_address": "Tamarind Suites, Cyberjaya",
                "address_private": "Block A-08-02",
                "lat": 2.9225,
                "lng": 101.6368,
            },
        )
        assert create_res.status_code == 201
        prop_id = create_res.json()["id"]

        unauth_res = await client.patch(
            f"/api/v1/properties/{prop_id}",
            json={"area": "Putrajaya"},
        )
        assert unauth_res.status_code == 401

        student_res = await client.patch(
            f"/api/v1/properties/{prop_id}",
            headers={"Authorization": f"Bearer {student_token}"},
            json={"area": "Putrajaya"},
        )
        assert student_res.status_code == 403

        other_agent_res = await client.patch(
            f"/api/v1/properties/{prop_id}",
            headers={"Authorization": f"Bearer {agent2_token}"},
            json={"area": "Putrajaya"},
        )
        assert other_agent_res.status_code == 404

        null_area_res = await client.patch(
            f"/api/v1/properties/{prop_id}",
            headers={"Authorization": f"Bearer {agent1_token}"},
            json={"area": None},
        )
        assert null_area_res.status_code == 422

        bad_coords_res = await client.patch(
            f"/api/v1/properties/{prop_id}",
            headers={"Authorization": f"Bearer {agent1_token}"},
            json={"lat": 95.0},
        )
        assert bad_coords_res.status_code == 422

        patch_res = await client.patch(
            f"/api/v1/properties/{prop_id}",
            headers={"Authorization": f"Bearer {agent1_token}"},
            json={
                "area": "Bangi",
                "public_address": "Ostia Bangi Business Avenue",
                "lat": 2.9592,
                "lng": 101.7538,
            },
        )
        assert patch_res.status_code == 200
        patched = patch_res.json()
        assert patched["id"] == prop_id
        assert patched["area"] == "Bangi"
        assert patched["public_address"] == "Ostia Bangi Business Avenue"
        assert patched["address_private"] == "Block A-08-02"
        assert patched["lat"] == pytest.approx(2.9592, abs=1e-4)
        assert patched["lng"] == pytest.approx(101.7538, abs=1e-4)


@pytest.mark.asyncio
async def test_geocode_search_rbac_caching_and_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    base_settings = Settings()
    await _seed_users(base_settings.database_url)

    private_key, jwks = _generate_rsa_jwk_pair()
    clear_jwks_cache()
    monkeypatch.setattr("jwt.jwks_client.PyJWKClient.fetch_data", lambda self: jwks)

    from app.features.geocode import service as geocode_service

    geocode_service.clear_geocode_cache()

    calls = 0

    def mock_handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        assert request.headers.get("User-Agent")
        if "photon" in request.url.host:
            return httpx.Response(503, text="fallback down")
        calls += 1
        assert request.url.params.get("countrycodes") == "my"
        if request.url.params.get("q") == "failcase":
            return httpx.Response(503, text="upstream down")
        return httpx.Response(
            200,
            json=[
                {
                    "display_name": (
                        "Nadayu 28, Jalan Lagoon Selatan, Bandar Sunway, "
                        "Subang Jaya, Selangor, Malaysia"
                    ),
                    "lat": "3.0669123",
                    "lon": "101.6012345",
                    "address": {
                        "building": "Nadayu 28",
                        "road": "Jalan Lagoon Selatan",
                        "suburb": "Bandar Sunway",
                        "city": "Subang Jaya",
                        "state": "Selangor",
                    },
                }
            ],
        )

    mock_transport = httpx.MockTransport(mock_handler)
    monkeypatch.setattr(
        geocode_service,
        "_build_async_client",
        lambda timeout_seconds: httpx.AsyncClient(
            transport=mock_transport, timeout=timeout_seconds
        ),
    )

    settings = base_settings.model_copy(
        update={
            "clerk_jwks_url": "https://clerk.test/.well-known/jwks.json",
            "clerk_issuer": "https://clerk.test",
            "clerk_audience": "",
            "nominatim_min_interval_seconds": 0.0,
        }
    )
    app = create_app(settings)

    agent_token = _sign_token(private_key, sub="clerk_geo_agent1")
    student_token = _sign_token(private_key, sub="clerk_geo_student")

    transport = ASGITransport(app=app)
    async with app.router.lifespan_context(app), AsyncClient(
        transport=transport, base_url="http://testserver"
    ) as client:
        assert (await client.get("/api/v1/geocode/search?q=Nadayu")).status_code == 401
        assert (
            await client.get(
                "/api/v1/geocode/search?q=Nadayu",
                headers={"Authorization": f"Bearer {student_token}"},
            )
        ).status_code == 403
        assert (
            await client.get(
                "/api/v1/geocode/search?q=ab",
                headers={"Authorization": f"Bearer {agent_token}"},
            )
        ).status_code == 422

        ok_res = await client.get(
            "/api/v1/geocode/search",
            params={"q": "Nadayu 28", "limit": 3},
            headers={"Authorization": f"Bearer {agent_token}"},
        )
        assert ok_res.status_code == 200
        body = ok_res.json()
        assert len(body) == 1
        assert body[0]["area"] == "Bandar Sunway"
        assert body[0]["public_address"] == "Nadayu 28, Jalan Lagoon Selatan"
        assert body[0]["lat"] == pytest.approx(3.0669123, abs=1e-5)
        assert body[0]["lng"] == pytest.approx(101.6012345, abs=1e-5)
        assert calls == 1

        cached_res = await client.get(
            "/api/v1/geocode/search",
            params={"q": "  nadayu 28 ", "limit": 3},
            headers={"Authorization": f"Bearer {agent_token}"},
        )
        assert cached_res.status_code == 200
        assert calls == 1

        fail_res = await client.get(
            "/api/v1/geocode/search",
            params={"q": "failcase"},
            headers={"Authorization": f"Bearer {agent_token}"},
        )
        assert fail_res.status_code == 503
        _assert_error_envelope(
            fail_res.json(),
            "GEOCODING_UNAVAILABLE",
            fail_res.headers.get("X-Trace-Id"),
        )


@pytest.mark.asyncio
async def test_geocode_reverse_returns_location_and_photon_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    base_settings = Settings()
    await _seed_users(base_settings.database_url)

    private_key, jwks = _generate_rsa_jwk_pair()
    clear_jwks_cache()
    monkeypatch.setattr("jwt.jwks_client.PyJWKClient.fetch_data", lambda self: jwks)

    from app.features.geocode import service as geo_service

    geo_service.clear_geocode_cache()

    def _mock_handler(request: httpx.Request) -> httpx.Response:
        lat_param = request.url.params.get("lat", "")
        if "nominatim" in str(request.url) and lat_param.startswith("3.108"):
            return httpx.Response(
                200,
                json={
                    "display_name": "Pinnacle Ara Damansara, PJU 1A, Petaling Jaya, Selangor",
                    "lat": "3.1083",
                    "lon": "101.5907",
                    "address": {
                        "building": "Pinnacle Ara Damansara",
                        "road": "Jalan PJU 1A/41B",
                        "suburb": "Ara Damansara",
                    },
                },
            )
        if "nominatim" in str(request.url) and lat_param.startswith("2.922"):
            return httpx.Response(429, text="rate limited")
        if "photon" in str(request.url) and lat_param.startswith("2.922"):
            return httpx.Response(
                200,
                json={
                    "features": [
                        {
                            "geometry": {"coordinates": [101.6368, 2.9225]},
                            "properties": {
                                "countrycode": "MY",
                                "name": "Tamarind Suites",
                                "street": "Persiaran Multimedia",
                                "city": "Cyberjaya",
                            },
                        }
                    ]
                },
            )
        return httpx.Response(503, text="unavailable")

    monkeypatch.setattr(
        geo_service,
        "_build_async_client",
        lambda timeout_seconds: httpx.AsyncClient(
            transport=httpx.MockTransport(_mock_handler),
            timeout=timeout_seconds,
        ),
    )

    settings = base_settings.model_copy(
        update={
            "clerk_jwks_url": "https://clerk.test/.well-known/jwks.json",
            "clerk_issuer": "https://clerk.test",
            "clerk_audience": "",
            "nominatim_min_interval_seconds": 0.0,
        }
    )
    app = create_app(settings)
    agent_token = _sign_token(private_key, sub="clerk_geo_agent1")
    student_token = _sign_token(private_key, sub="clerk_geo_student")

    transport = ASGITransport(app=app)
    async with app.router.lifespan_context(app), AsyncClient(
        transport=transport, base_url="http://testserver"
    ) as client:
        assert (
            await client.get("/api/v1/geocode/reverse?lat=3.1083&lng=101.5907")
        ).status_code == 401
        assert (
            await client.get(
                "/api/v1/geocode/reverse?lat=3.1083&lng=101.5907",
                headers={"Authorization": f"Bearer {student_token}"},
            )
        ).status_code == 403

        nom_res = await client.get(
            "/api/v1/geocode/reverse",
            params={"lat": 3.1083, "lng": 101.5907},
            headers={"Authorization": f"Bearer {agent_token}"},
        )
        assert nom_res.status_code == 200
        assert nom_res.json()["area"] == "Ara Damansara"
        assert nom_res.json()["public_address"] == "Pinnacle Ara Damansara, Jalan PJU 1A/41B"

        photon_res = await client.get(
            "/api/v1/geocode/reverse",
            params={"lat": 2.9225, "lng": 101.6368},
            headers={"Authorization": f"Bearer {agent_token}"},
        )
        assert photon_res.status_code == 200
        assert photon_res.json()["area"] == "Cyberjaya"
        assert "Tamarind Suites" in photon_res.json()["public_address"]
