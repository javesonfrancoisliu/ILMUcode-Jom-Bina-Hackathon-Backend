import json
from datetime import UTC, datetime, timedelta
from uuid import UUID

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from httpx import ASGITransport, AsyncClient
from jwt.algorithms import RSAAlgorithm
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.features.auth import clear_jwks_cache
from app.features.units import get_owned_property, get_owned_unit
from app.main import create_app
from app.seed import seed_database
from app.shared import AppError, Property, Settings, Unit, User, uuid7

FORBIDDEN_PUBLIC_KEYS = {"phone", "whatsapp", "email", "ren_number", "address_private"}


def _generate_rsa_jwk_pair() -> tuple[rsa.RSAPrivateKey, dict[str, object]]:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_jwk = json.loads(RSAAlgorithm.to_jwk(private_key.public_key()))
    public_jwk["kid"] = "test-kid-1"
    public_jwk["use"] = "sig"
    public_jwk["alg"] = "RS256"
    return private_key, {"keys": [public_jwk]}


def _sign_token(
    private_key: rsa.RSAPrivateKey,
    *,
    sub: str,
    email: str | None = None,
    public_metadata: dict[str, object] | None = None,
) -> str:
    now = datetime.now(tz=UTC)
    payload: dict[str, object] = {
        "iss": "https://clerk.test",
        "sub": sub,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=10)).timestamp()),
    }
    if email is not None:
        payload["email"] = email
    if public_metadata is not None:
        payload["public_metadata"] = public_metadata
    return jwt.encode(payload, private_key, algorithm="RS256", headers={"kid": "test-kid-1"})


def _assert_no_forbidden_keys(value: object) -> None:
    if isinstance(value, dict):
        for key, nested in value.items():
            assert key not in FORBIDDEN_PUBLIC_KEYS, f"Leaked forbidden key: {key}"
            _assert_no_forbidden_keys(nested)
    elif isinstance(value, list):
        for item in value:
            _assert_no_forbidden_keys(item)


def _assert_error_envelope(
    body: dict[str, object],
    expected_code: str,
    header_trace_id: str | None,
) -> None:
    assert set(body.keys()) == {"code", "message", "details", "trace_id"}
    assert body["code"] == expected_code
    assert isinstance(body["message"], str) and body["message"]
    trace_id = body["trace_id"]
    assert isinstance(trace_id, str) and trace_id.startswith("req_")
    assert header_trace_id == trace_id


async def test_public_units_list_filters_cursor_pagination_and_privacy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_jwks_cache()
    base_settings = Settings()
    await seed_database(base_settings.database_url, reset=True)

    _, jwks_payload = _generate_rsa_jwk_pair()
    monkeypatch.setattr(
        "jwt.jwks_client.PyJWKClient.fetch_data",
        lambda self: jwks_payload,
    )

    settings = Settings(
        database_url=base_settings.database_url,
        clerk_jwks_url="https://clerk.test/.well-known/jwks.json",
        clerk_issuer="https://clerk.test",
    )
    app = create_app(settings=settings)

    async with app.router.lifespan_context(app), AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        all_ids: list[str] = []
        cursor: str | None = None
        pages = 0
        while True:
            params: dict[str, str | int] = {"limit": 5}
            if cursor is not None:
                params["cursor"] = cursor
            page_res = await client.get("/api/v1/units", params=params)
            assert page_res.status_code == 200
            payload = page_res.json()
            _assert_no_forbidden_keys(payload)
            raw_text = json.dumps(payload)
            assert "@agent.demo" not in raw_text
            assert "+601234567" not in raw_text
            assert "REN " not in raw_text
            assert "Jalan " not in raw_text
            items = payload["data"]
            assert isinstance(items, list)
            for item in items:
                assert item["status"] == "published"
                all_ids.append(item["id"])
            pages += 1
            cursor = payload["next_cursor"]
            if cursor is None:
                break

        assert pages == 4
        assert len(all_ids) == 18
        assert len(set(all_ids)) == 18

        filtered_res = await client.get(
            "/api/v1/units",
            params={
                "area": "sunway",
                "max_rent_sen": 61000,
                "gender_policy": "female",
                "available_before": "2027-01-10",
            },
        )
        assert filtered_res.status_code == 200
        filtered_data = filtered_res.json()["data"]
        assert len(filtered_data) == 1
        assert filtered_data[0]["property"]["area"] == "Sunway"
        assert filtered_data[0]["rent_sen"] <= 61000
        assert filtered_data[0]["gender_policy"] == "female"

        before_res = await client.get(
            "/api/v1/units",
            params={"available_before": "2027-01-09"},
        )
        assert before_res.status_code == 200
        assert before_res.json()["data"] == []

        bad_cursor_res = await client.get("/api/v1/units", params={"cursor": "not-valid-b64"})
        assert bad_cursor_res.status_code == 422
        _assert_error_envelope(
            bad_cursor_res.json(),
            "VALIDATION_ERROR",
            bad_cursor_res.headers.get("x-trace-id"),
        )


async def test_public_unit_detail_privacy_and_status_gating() -> None:
    base_settings = Settings()
    await seed_database(base_settings.database_url, reset=True)

    engine = create_async_engine(base_settings.database_url)
    try:
        session_maker = async_sessionmaker(engine, expire_on_commit=False)
        async with session_maker() as session:
            verified_published = await session.scalar(
                select(Unit)
                .join(Property, Property.id == Unit.property_id)
                .where(Unit.status == "published", Property.area == "Sunway")
                .limit(1)
            )
            unverified_published = await session.scalar(
                select(Unit)
                .join(Property, Property.id == Unit.property_id)
                .where(Unit.status == "published", Property.area == "Cyberjaya")
                .limit(1)
            )
            draft_unit = await session.scalar(
                select(Unit).where(Unit.status == "draft").limit(1)
            )
            assert verified_published is not None
            assert unverified_published is not None
            assert draft_unit is not None
    finally:
        await engine.dispose()

    app = create_app(settings=base_settings)

    async with app.router.lifespan_context(app), AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        ok_verified = await client.get(f"/api/v1/units/{verified_published.id}")
        ok_unverified = await client.get(f"/api/v1/units/{unverified_published.id}")
        draft_res = await client.get(f"/api/v1/units/{draft_unit.id}")
        missing_res = await client.get(f"/api/v1/units/{uuid7()}")

    assert ok_verified.status_code == 200
    body = ok_verified.json()
    _assert_no_forbidden_keys(body)
    raw_body = json.dumps(body)
    assert "faizal@agent.demo" not in raw_body
    assert "+60123456700" not in raw_body
    assert "REN 12345" not in raw_body
    assert "Jalan Sunway" not in raw_body
    assert body["id"] == str(verified_published.id)
    assert body["amenities"] == verified_published.amenities
    assert [p["position"] for p in body["photos"]] == [1, 2, 3]
    assert body["property"]["name"] == "Sunset Villa"
    assert body["property"]["area"] == "Sunway"
    assert isinstance(body["property"]["lat"], float)
    assert isinstance(body["property"]["lng"], float)
    assert body["agent"] == {"name": "Faizal Properties", "verified": True}

    assert ok_unverified.status_code == 200
    assert ok_unverified.json()["agent"] == {"name": "Raj Kumar", "verified": False}

    assert draft_res.status_code == 404
    _assert_error_envelope(draft_res.json(), "NOT_FOUND", draft_res.headers.get("x-trace-id"))
    assert missing_res.status_code == 404
    _assert_error_envelope(missing_res.json(), "NOT_FOUND", missing_res.headers.get("x-trace-id"))


async def test_agent_crud_photos_dashboard_ownership_and_guards(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_jwks_cache()
    base_settings = Settings()
    await seed_database(base_settings.database_url, reset=True)

    private_key, jwks_payload = _generate_rsa_jwk_pair()
    monkeypatch.setattr(
        "jwt.jwks_client.PyJWKClient.fetch_data",
        lambda self: jwks_payload,
    )

    settings = Settings(
        database_url=base_settings.database_url,
        clerk_jwks_url="https://clerk.test/.well-known/jwks.json",
        clerk_issuer="https://clerk.test",
    )
    app = create_app(settings=settings)

    agent1_token = _sign_token(private_key, sub="seed_agent_01")
    agent2_token = _sign_token(private_key, sub="seed_agent_02")
    new_agent_token = _sign_token(
        private_key,
        sub="clerk_brand_new_agent",
        email="brandnew@agent.demo",
        public_metadata={"role": "agent"},
    )
    student_token = _sign_token(private_key, sub="seed_student_01")
    admin_token = _sign_token(private_key, sub="seed_admin_01")

    async with app.router.lifespan_context(app), AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        for method, path, kwargs in (
            (
                "POST",
                "/api/v1/properties",
                {
                    "json": {
                        "name": "P",
                        "area": "Sunway",
                        "address_private": "Addr",
                        "lat": 3.1,
                        "lng": 101.6,
                    }
                },
            ),
            (
                "POST",
                "/api/v1/units",
                {
                    "json": {
                        "property_id": str(uuid7()),
                        "title": "T",
                        "rent_sen": 50000,
                        "deposit_months": 2,
                        "available_from": "2027-02-01",
                        "min_lease_months": 6,
                        "gender_policy": "mixed",
                        "amenities": {},
                    }
                },
            ),
            ("PATCH", f"/api/v1/units/{uuid7()}", {"json": {"title": "New"}}),
            (
                "POST",
                f"/api/v1/units/{uuid7()}/photos",
                {"json": {"url": "https://img.test/1.jpg", "position": 1}},
            ),
            ("GET", "/api/v1/agent/units", {}),
            ("GET", "/api/v1/agent/dashboard", {}),
        ):
            unauth = await client.request(method, path, **kwargs)
            assert unauth.status_code == 401
            _assert_error_envelope(unauth.json(), "UNAUTHORIZED", unauth.headers.get("x-trace-id"))

            for bad_token in (student_token, admin_token):
                forbidden = await client.request(
                    method,
                    path,
                    headers={"Authorization": f"Bearer {bad_token}"},
                    **kwargs,
                )
                assert forbidden.status_code == 403
                _assert_error_envelope(
                    forbidden.json(),
                    "FORBIDDEN",
                    forbidden.headers.get("x-trace-id"),
                )

        dash_before = await client.get(
            "/api/v1/agent/dashboard",
            headers={"Authorization": f"Bearer {agent1_token}"},
        )
        assert dash_before.status_code == 200
        assert dash_before.json() == {"published_count": 3, "draft_count": 2, "listing_limit": 5}

        prop_res = await client.post(
            "/api/v1/properties",
            headers={"Authorization": f"Bearer {agent1_token}"},
            json={
                "name": "Sunway Geo Residences",
                "area": "Sunway",
                "address_private": "Block B-12-03, Jalan Lagoon Selatan",
                "lat": 3.065,
                "lng": 101.608,
            },
        )
        assert prop_res.status_code == 201
        prop_body = prop_res.json()
        assert prop_body["name"] == "Sunway Geo Residences"
        assert prop_body["address_private"] == "Block B-12-03, Jalan Lagoon Selatan"
        property_id = prop_body["id"]

        new_agent_prop = await client.post(
            "/api/v1/properties",
            headers={"Authorization": f"Bearer {new_agent_token}"},
            json={
                "name": "Fresh Agent Loft",
                "area": "Bangi",
                "address_private": "Unit 9-1, Ostia",
                "lat": 2.93,
                "lng": 101.76,
            },
        )
        assert new_agent_prop.status_code == 201

        new_agent_dash = await client.get(
            "/api/v1/agent/dashboard",
            headers={"Authorization": f"Bearer {new_agent_token}"},
        )
        assert new_agent_dash.status_code == 200
        assert new_agent_dash.json() == {
            "published_count": 0,
            "draft_count": 0,
            "listing_limit": 5,
        }

        new_agent_units = await client.get(
            "/api/v1/agent/units",
            headers={"Authorization": f"Bearer {new_agent_token}"},
        )
        assert new_agent_units.status_code == 200
        assert new_agent_units.json() == {"data": [], "next_cursor": None}

        bad_blank_photo = await client.post(
            f"/api/v1/units/{uuid7()}/photos",
            headers={"Authorization": f"Bearer {new_agent_token}"},
            json={"url": "   ", "position": 1},
        )
        assert bad_blank_photo.status_code == 422

        unit_res = await client.post(
            "/api/v1/units",
            headers={"Authorization": f"Bearer {agent1_token}"},
            json={
                "property_id": property_id,
                "title": "Sunway Geo - Master Room",
                "rent_sen": 85000,
                "deposit_months": 2,
                "available_from": "2027-02-01",
                "min_lease_months": 12,
                "gender_policy": "mixed",
                "amenities": {"wifi": True, "aircond": True},
            },
        )
        assert unit_res.status_code == 201
        unit_body = unit_res.json()
        assert unit_body["status"] == "draft"
        assert unit_body["photos"] == []
        unit_id = unit_body["id"]

        public_draft = await client.get(f"/api/v1/units/{unit_id}")
        assert public_draft.status_code == 404

        patch_res = await client.patch(
            f"/api/v1/units/{unit_id}",
            headers={"Authorization": f"Bearer {agent1_token}"},
            json={"title": "Sunway Geo - Updated Master", "rent_sen": 82000},
        )
        assert patch_res.status_code == 200
        assert patch_res.json()["title"] == "Sunway Geo - Updated Master"
        assert patch_res.json()["rent_sen"] == 82000

        bad_null_patch = await client.patch(
            f"/api/v1/units/{unit_id}",
            headers={"Authorization": f"Bearer {agent1_token}"},
            json={"title": None},
        )
        assert bad_null_patch.status_code == 422

        photo1 = await client.post(
            f"/api/v1/units/{unit_id}/photos",
            headers={"Authorization": f"Bearer {agent1_token}"},
            json={"url": "https://res.cloudinary.com/demo/image/upload/geo_1.jpg", "position": 1},
        )
        assert photo1.status_code == 201
        assert photo1.json()["position"] == 1

        dup_photo = await client.post(
            f"/api/v1/units/{unit_id}/photos",
            headers={"Authorization": f"Bearer {agent1_token}"},
            json={"url": "https://res.cloudinary.com/demo/image/upload/geo_dup.jpg", "position": 1},
        )
        assert dup_photo.status_code == 409
        _assert_error_envelope(dup_photo.json(), "CONFLICT", dup_photo.headers.get("x-trace-id"))

        non_owner_unit_create = await client.post(
            "/api/v1/units",
            headers={"Authorization": f"Bearer {agent2_token}"},
            json={
                "property_id": property_id,
                "title": "Hijacked Room",
                "rent_sen": 50000,
                "deposit_months": 1,
                "available_from": "2027-02-01",
                "min_lease_months": 6,
                "gender_policy": "mixed",
                "amenities": {},
            },
        )
        assert non_owner_unit_create.status_code == 404
        _assert_error_envelope(
            non_owner_unit_create.json(),
            "NOT_FOUND",
            non_owner_unit_create.headers.get("x-trace-id"),
        )

        non_owner_patch = await client.patch(
            f"/api/v1/units/{unit_id}",
            headers={"Authorization": f"Bearer {agent2_token}"},
            json={"title": "Stolen"},
        )
        assert non_owner_patch.status_code == 404
        _assert_error_envelope(
            non_owner_patch.json(),
            "NOT_FOUND",
            non_owner_patch.headers.get("x-trace-id"),
        )

        non_owner_photo = await client.post(
            f"/api/v1/units/{unit_id}/photos",
            headers={"Authorization": f"Bearer {agent2_token}"},
            json={"url": "https://img.test/evil.jpg", "position": 2},
        )
        assert non_owner_photo.status_code == 404
        _assert_error_envelope(
            non_owner_photo.json(),
            "NOT_FOUND",
            non_owner_photo.headers.get("x-trace-id"),
        )

        agent_units_page1 = await client.get(
            "/api/v1/agent/units",
            headers={"Authorization": f"Bearer {agent1_token}"},
            params={"limit": 4},
        )
        assert agent_units_page1.status_code == 200
        page1_body = agent_units_page1.json()
        assert len(page1_body["data"]) == 4
        assert page1_body["next_cursor"] is not None

        agent_units_page2 = await client.get(
            "/api/v1/agent/units",
            headers={"Authorization": f"Bearer {agent1_token}"},
            params={"limit": 4, "cursor": page1_body["next_cursor"]},
        )
        assert agent_units_page2.status_code == 200
        page2_body = agent_units_page2.json()
        assert len(page2_body["data"]) == 2
        assert page2_body["next_cursor"] is None
        collected_ids = {item["id"] for item in page1_body["data"] + page2_body["data"]}
        assert len(collected_ids) == 6
        assert unit_id in collected_ids
        first_agent_unit = page1_body["data"][0]
        assert {"property_name", "area", "status", "rent_sen", "photos"}.issubset(
            first_agent_unit.keys()
        )

        bad_agent_cursor = await client.get(
            "/api/v1/agent/units",
            headers={"Authorization": f"Bearer {agent1_token}"},
            params={"cursor": "bad-cursor"},
        )
        assert bad_agent_cursor.status_code == 422
        _assert_error_envelope(
            bad_agent_cursor.json(),
            "VALIDATION_ERROR",
            bad_agent_cursor.headers.get("x-trace-id"),
        )

        bad_prop_res = await client.post(
            "/api/v1/properties",
            headers={"Authorization": f"Bearer {agent1_token}"},
            json={
                "name": "   ",
                "area": "Sunway",
                "address_private": "Block A",
                "lat": 95.0,
                "lng": 101.6,
            },
        )
        assert bad_prop_res.status_code == 422

        bad_unit_res = await client.post(
            "/api/v1/units",
            headers={"Authorization": f"Bearer {agent1_token}"},
            json={
                "property_id": property_id,
                "title": "Bad Rent",
                "rent_sen": -100,
                "deposit_months": 2,
                "available_from": "2027-02-01",
                "min_lease_months": 6,
                "gender_policy": "mixed",
            },
        )
        assert bad_unit_res.status_code == 422

        for dangerous_url in ("javascript:alert(1)", "data:text/html,<script>1</script>"):
            bad_photo_res = await client.post(
                f"/api/v1/units/{unit_id}/photos",
                headers={"Authorization": f"Bearer {agent1_token}"},
                json={"url": dangerous_url, "position": 99},
            )
            assert bad_photo_res.status_code == 422

        missing_prop_unit = await client.post(
            "/api/v1/units",
            headers={"Authorization": f"Bearer {agent1_token}"},
            json={
                "property_id": str(uuid7()),
                "title": "Missing Prop",
                "rent_sen": 65000,
                "deposit_months": 2,
                "available_from": "2027-02-01",
                "min_lease_months": 6,
                "gender_policy": "mixed",
            },
        )
        assert missing_prop_unit.status_code == 404

        missing_patch = await client.patch(
            f"/api/v1/units/{uuid7()}",
            headers={"Authorization": f"Bearer {agent1_token}"},
            json={"title": "Ghost"},
        )
        assert missing_patch.status_code == 404

        dash_after = await client.get(
            "/api/v1/agent/dashboard",
            headers={"Authorization": f"Bearer {agent1_token}"},
        )
        assert dash_after.status_code == 200
        assert dash_after.json() == {"published_count": 3, "draft_count": 3, "listing_limit": 5}

    engine = create_async_engine(base_settings.database_url)
    try:
        session_maker = async_sessionmaker(engine, expire_on_commit=False)
        async with session_maker() as session:
            agent1 = await session.scalar(select(User).where(User.clerk_user_id == "seed_agent_01"))
            agent2 = await session.scalar(select(User).where(User.clerk_user_id == "seed_agent_02"))
            assert agent1 is not None and agent2 is not None
            owned_prop = await get_owned_property(session, UUID(property_id), agent1.id)
            assert owned_prop.id == UUID(property_id)
            owned_unit = await get_owned_unit(session, UUID(unit_id), agent1.id)
            assert owned_unit.id == UUID(unit_id)
            assert len(owned_unit.photos) == 1
            with pytest.raises(AppError) as prop_exc:
                await get_owned_property(session, UUID(property_id), agent2.id)
            assert prop_exc.value.status_code == 404
            with pytest.raises(AppError) as unit_exc:
                await get_owned_unit(session, UUID(unit_id), agent2.id)
            assert unit_exc.value.status_code == 404
    finally:
        await engine.dispose()
