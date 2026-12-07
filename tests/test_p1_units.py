import asyncio
import base64
import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from httpx import ASGITransport, AsyncClient
from jwt.algorithms import RSAAlgorithm
from sqlalchemy import select, text

from app.features.auth import clear_jwks_cache
from app.features.units import get_owned_property, get_owned_unit
from app.main import create_app
from app.shared import (
    AgentProfile,
    AppError,
    Property,
    Settings,
    StudentProfile,
    Unit,
    UnitPhoto,
    User,
    create_engine_and_sessionmaker,
    new_id,
    utcnow,
)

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


async def _seed_units_fixture(database_url: str) -> dict[str, str]:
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
                        clerk_user_id="seed_agent_01",
                        role="agent",
                        email="faizal@agent.demo",
                        status="active",
                    ),
                    User(
                        id=agent2_id,
                        clerk_user_id="seed_agent_02",
                        role="agent",
                        email="mei@agent.demo",
                        status="active",
                    ),
                    User(
                        id=student_id,
                        clerk_user_id="seed_student_01",
                        role="student",
                        email="aina@student.demo",
                        status="active",
                    ),
                ]
            )
            await session.flush()

            session.add_all(
                [
                    AgentProfile(
                        user_id=agent1_id,
                        display_name="Faizal Properties",
                        agency_name="Faizal Realty",
                        ren_number="REN 12345",
                        phone="+60123456789",
                        whatsapp="+60123456789",
                        verified_at=utcnow(),
                    ),
                    AgentProfile(
                        user_id=agent2_id,
                        display_name="Mei Lin",
                        agency_name="Urban Nest",
                        ren_number="REN 54321",
                        phone="+60198887777",
                        whatsapp="+60198887777",
                        verified_at=None,
                    ),
                ]
            )
            await session.flush()

            prop1_id = new_id("prp")
            prop2_id = new_id("prp")
            session.add_all(
                [
                    Property(
                        id=prop1_id,
                        agent_id=agent1_id,
                        area="Sunway",
                        public_address="Jalan Lagoon Selatan, Bandar Sunway",
                        address_private="Unit 12-03, Secret Block A, Jalan Private 1",
                        lat=Decimal("3.067200"),
                        lng=Decimal("101.606000"),
                        verified=True,
                    ),
                    Property(
                        id=prop2_id,
                        agent_id=agent2_id,
                        area="Subang",
                        public_address="Jalan SS15/4, Subang Jaya",
                        address_private="Lot 88, Hidden Lane, SS15",
                        lat=Decimal("3.076000"),
                        lng=Decimal("101.588000"),
                        verified=False,
                    ),
                ]
            )
            await session.flush()

            published_sunway_id = ""
            draft_id = ""
            paused_id = ""
            base_time = datetime(2026, 6, 1, 10, 0, tzinfo=UTC)

            for idx in range(6):
                unit_id = new_id("un")
                if idx == 0:
                    published_sunway_id = unit_id
                session.add(
                    Unit(
                        id=unit_id,
                        property_id=prop1_id,
                        title=f"Sunway Room {idx}",
                        rent_sen=55000 + (idx * 3000),
                        deposit_months=2,
                        available_from=date(2026, 7, 1 + idx),
                        min_lease_months=12,
                        gender_policy="female" if idx < 3 else "any",
                        room_type="single",
                        status="published",
                        amenities=["wifi", "aircon"],
                        created_at=base_time + timedelta(minutes=idx),
                    )
                )
                for pos in range(3):
                    session.add(
                        UnitPhoto(
                            id=new_id("pho"),
                            unit_id=unit_id,
                            url=f"https://cdn.example.com/{unit_id}-{pos}.jpg",
                            position=pos,
                        )
                    )

            for idx in range(6):
                unit_id = new_id("un")
                session.add(
                    Unit(
                        id=unit_id,
                        property_id=prop2_id,
                        title=f"Subang Room {idx}",
                        rent_sen=70000 + (idx * 2000),
                        deposit_months=2,
                        available_from=date(2026, 8, 1 + idx),
                        min_lease_months=12,
                        gender_policy="male",
                        room_type="sharing",
                        status="published",
                        amenities=["wifi"],
                        created_at=base_time + timedelta(minutes=10 + idx),
                    )
                )

            draft_id = new_id("un")
            paused_id = new_id("un")
            session.add_all(
                [
                    Unit(
                        id=draft_id,
                        property_id=prop1_id,
                        title="Hidden Draft",
                        rent_sen=50000,
                        available_from=date(2026, 7, 1),
                        gender_policy="any",
                        status="draft",
                        amenities=["wifi"],
                    ),
                    Unit(
                        id=paused_id,
                        property_id=prop1_id,
                        title="Hidden Paused",
                        rent_sen=50000,
                        available_from=date(2026, 7, 1),
                        gender_policy="any",
                        status="paused",
                        amenities=["wifi"],
                    ),
                ]
            )

            return {
                "agent1_id": agent1_id,
                "agent2_id": agent2_id,
                "prop1_id": prop1_id,
                "prop2_id": prop2_id,
                "published_sunway_id": published_sunway_id,
                "draft_id": draft_id,
                "paused_id": paused_id,
            }
    finally:
        await engine.dispose()


async def test_public_units_list_filters_cursor_pagination_and_privacy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_jwks_cache()
    base_settings = Settings()
    await _seed_units_fixture(base_settings.database_url)

    _, jwks_payload = _generate_rsa_jwk_pair()
    monkeypatch.setattr("jwt.jwks_client.PyJWKClient.fetch_data", lambda self: jwks_payload)

    settings = Settings(
        database_url=base_settings.database_url,
        clerk_jwks_url="https://clerk.test/.well-known/jwks.json",
        clerk_issuer="https://clerk.test",
    )
    app = create_app(settings=settings)

    async with (
        app.router.lifespan_context(app),
        AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client,
    ):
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
            assert "Secret Block A" not in raw_text
            items = payload["data"]
            assert isinstance(items, list)
            for item in items:
                assert item["status"] == "published"
                all_ids.append(item["id"])
            pages += 1
            cursor = payload["next_cursor"]
            if cursor is None:
                break

        assert pages == 3
        assert len(all_ids) == 12
        assert len(set(all_ids)) == 12

        filtered_res = await client.get(
            "/api/v1/units",
            params={
                "area": "sunway",
                "max_rent_sen": 59000,
                "gender_policy": "female",
                "available_before": "2026-07-02",
            },
        )
        assert filtered_res.status_code == 200
        filtered_items = filtered_res.json()["data"]
        assert len(filtered_items) == 2
        for item in filtered_items:
            assert item["property"]["area"].lower() == "sunway"
            assert item["rent_sen"] <= 59000
            assert item["gender_policy"] == "female"
            assert item["available_from"] <= "2026-07-02"

        substring_res = await client.get(
            "/api/v1/units",
            params={"area": "Lagoon"},
        )
        assert substring_res.status_code == 200
        assert len(substring_res.json()["data"]) == 6

        uni_alias_res = await client.get(
            "/api/v1/units",
            params={"area": "Sunway University"},
        )
        assert uni_alias_res.status_code == 200
        assert len(uni_alias_res.json()["data"]) >= 6

        wildcard_pct_res = await client.get("/api/v1/units", params={"area": "%"})
        assert wildcard_pct_res.status_code == 200
        assert wildcard_pct_res.json()["data"] == []

        wildcard_under_res = await client.get("/api/v1/units", params={"area": "Lagoon_"})
        assert wildcard_under_res.status_code == 200
        assert wildcard_under_res.json()["data"] == []

        bad_cursor_res = await client.get("/api/v1/units", params={"cursor": "invalid-cursor"})
        assert bad_cursor_res.status_code == 422
        _assert_error_envelope(
            bad_cursor_res.json(),
            "VALIDATION_ERROR",
            bad_cursor_res.headers.get("x-trace-id"),
        )

        nul_cursor = base64.urlsafe_b64encode(
            json.dumps({"created_at": "2026-06-01T10:00:00+00:00", "id": "un_\x00bad"}).encode()
        ).decode("ascii")
        nul_cursor_res = await client.get("/api/v1/units", params={"cursor": nul_cursor})
        assert nul_cursor_res.status_code == 422
        _assert_error_envelope(
            nul_cursor_res.json(),
            "VALIDATION_ERROR",
            nul_cursor_res.headers.get("x-trace-id"),
        )

        for bad_rent in (0, 2_147_483_648):
            bad_rent_res = await client.get("/api/v1/units", params={"max_rent_sen": bad_rent})
            assert bad_rent_res.status_code == 422
            _assert_error_envelope(
                bad_rent_res.json(),
                "VALIDATION_ERROR",
                bad_rent_res.headers.get("x-trace-id"),
            )


async def test_public_unit_detail_privacy_and_status_gating() -> None:
    clear_jwks_cache()
    base_settings = Settings()
    ids = await _seed_units_fixture(base_settings.database_url)
    app = create_app(settings=Settings(database_url=base_settings.database_url))

    async with (
        app.router.lifespan_context(app),
        AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client,
    ):
        ok_res = await client.get(f"/api/v1/units/{ids['published_sunway_id']}")
        assert ok_res.status_code == 200
        detail = ok_res.json()
        _assert_no_forbidden_keys(detail)
        assert detail["id"] == ids["published_sunway_id"]
        assert detail["status"] == "published"
        assert detail["property"]["area"] == "Sunway"
        assert detail["agent"]["name"] == "Faizal Properties"
        assert detail["agent"]["verified"] is True
        assert [p["position"] for p in detail["photos"]] == [0, 1, 2]

        for hidden_id in (ids["draft_id"], ids["paused_id"], new_id("un")):
            not_found_res = await client.get(f"/api/v1/units/{hidden_id}")
            assert not_found_res.status_code == 404
            _assert_error_envelope(
                not_found_res.json(),
                "NOT_FOUND",
                not_found_res.headers.get("x-trace-id"),
            )


async def test_agent_crud_photos_dashboard_ownership_and_guards(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_jwks_cache()
    base_settings = Settings()
    ids = await _seed_units_fixture(base_settings.database_url)

    private_key, jwks_payload = _generate_rsa_jwk_pair()
    monkeypatch.setattr("jwt.jwks_client.PyJWKClient.fetch_data", lambda self: jwks_payload)

    settings = Settings(
        database_url=base_settings.database_url,
        clerk_jwks_url="https://clerk.test/.well-known/jwks.json",
        clerk_issuer="https://clerk.test",
        free_listing_limit=5,
    )
    app = create_app(settings=settings)
    agent1_token = _sign_token(private_key, sub="seed_agent_01")
    agent2_token = _sign_token(private_key, sub="seed_agent_02")
    student_token = _sign_token(private_key, sub="seed_student_01")

    async with (
        app.router.lifespan_context(app),
        AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client,
    ):
        unauth_res = await client.get("/api/v1/agent/dashboard")
        assert unauth_res.status_code == 401

        forbidden_res = await client.post(
            "/api/v1/properties",
            headers={"Authorization": f"Bearer {student_token}"},
            json={
                "area": "Sunway",
                "public_address": "Public Street",
                "address_private": "Private Lot",
                "lat": 3.06,
                "lng": 101.60,
            },
        )
        assert forbidden_res.status_code == 403

        create_prop_res = await client.post(
            "/api/v1/properties",
            headers={"Authorization": f"Bearer {agent1_token}"},
            json={
                "area": "Subang Jaya",
                "public_address": "Residensi Test Public",
                "address_private": "Block C-10-02",
                "lat": 3.071,
                "lng": 101.592,
            },
        )
        assert create_prop_res.status_code == 201
        prop_body = create_prop_res.json()
        assert prop_body["id"].startswith("prp_")
        assert prop_body["area"] == "Subang Jaya"
        assert prop_body["public_address"] == "Residensi Test Public"
        assert prop_body["verified"] is True

        new_agent_token = _sign_token(
            private_key,
            sub="clerk_fresh_agent_01",
            email="fresh_agent@agent.demo",
            public_metadata={"role": "agent"},
        )
        auto_profile_prop_res = await client.post(
            "/api/v1/properties",
            headers={"Authorization": f"Bearer {new_agent_token}"},
            json={
                "area": "Sunway",
                "public_address": "Fresh Agent Tower",
                "address_private": "Unit 1-1",
                "lat": 3.065,
                "lng": 101.605,
            },
        )
        assert auto_profile_prop_res.status_code == 201
        assert auto_profile_prop_res.json()["verified"] is False

        overflow_unit_res = await client.post(
            "/api/v1/units",
            headers={"Authorization": f"Bearer {agent1_token}"},
            json={
                "property_id": prop_body["id"],
                "title": "Overflow Rent",
                "rent_sen": 2_147_483_648,
                "available_from": "2026-09-01",
            },
        )
        assert overflow_unit_res.status_code == 422

        create_unit_res = await client.post(
            "/api/v1/units",
            headers={"Authorization": f"Bearer {agent1_token}"},
            json={
                "property_id": prop_body["id"],
                "title": "  Bright Master Room  ",
                "rent_sen": 82000,
                "deposit_months": 2,
                "available_from": "2026-09-01",
                "min_lease_months": 12,
                "gender_policy": "female",
                "room_type": "master",
                "amenities": ["wifi", "aircon"],
            },
        )
        assert create_unit_res.status_code == 201
        unit_body = create_unit_res.json()
        assert unit_body["id"].startswith("un_")
        assert unit_body["status"] == "draft"
        assert unit_body["title"] == "Bright Master Room"
        assert unit_body["room_type"] == "master"

        foreign_unit_res = await client.post(
            "/api/v1/units",
            headers={"Authorization": f"Bearer {agent2_token}"},
            json={
                "property_id": prop_body["id"],
                "title": "Hijacked Room",
                "rent_sen": 50000,
                "available_from": "2026-09-01",
                "gender_policy": "any",
            },
        )
        assert foreign_unit_res.status_code == 404

        patch_res = await client.patch(
            f"/api/v1/units/{unit_body['id']}",
            headers={"Authorization": f"Bearer {agent1_token}"},
            json={"rent_sen": 79000, "amenities": ["wifi", "aircon", "desk"]},
        )
        assert patch_res.status_code == 200
        assert patch_res.json()["rent_sen"] == 79000
        assert patch_res.json()["amenities"] == ["wifi", "aircon", "desk"]

        null_patch_res = await client.patch(
            f"/api/v1/units/{unit_body['id']}",
            headers={"Authorization": f"Bearer {agent1_token}"},
            json={"rent_sen": None},
        )
        assert null_patch_res.status_code == 422

        photo_res = await client.post(
            f"/api/v1/units/{unit_body['id']}/photos",
            headers={"Authorization": f"Bearer {agent1_token}"},
            json={"url": "https://cdn.example.com/room-0.jpg", "position": 0},
        )
        assert photo_res.status_code == 201
        assert photo_res.json()["id"].startswith("pho_")

        dup_photo_res = await client.post(
            f"/api/v1/units/{unit_body['id']}/photos",
            headers={"Authorization": f"Bearer {agent1_token}"},
            json={"url": "https://cdn.example.com/room-dup.jpg", "position": 0},
        )
        assert dup_photo_res.status_code == 409

        race_a, race_b = await asyncio.gather(
            client.post(
                f"/api/v1/units/{unit_body['id']}/photos",
                headers={"Authorization": f"Bearer {agent1_token}"},
                json={"url": "https://cdn.example.com/race-a.jpg", "position": 5},
            ),
            client.post(
                f"/api/v1/units/{unit_body['id']}/photos",
                headers={"Authorization": f"Bearer {agent1_token}"},
                json={"url": "https://cdn.example.com/race-b.jpg", "position": 5},
            ),
        )
        assert sorted([race_a.status_code, race_b.status_code]) == [201, 409]

        bad_url_res = await client.post(
            f"/api/v1/units/{unit_body['id']}/photos",
            headers={"Authorization": f"Bearer {agent1_token}"},
            json={"url": "javascript:alert(1)", "position": 1},
        )
        assert bad_url_res.status_code == 422

        dash_res = await client.get(
            "/api/v1/agent/dashboard",
            headers={"Authorization": f"Bearer {agent1_token}"},
        )
        assert dash_res.status_code == 200
        assert dash_res.json() == {
            "published_count": 6,
            "draft_count": 2,
            "listing_limit": 5,
        }

        agent_units_res = await client.get(
            "/api/v1/agent/units?limit=5",
            headers={"Authorization": f"Bearer {agent1_token}"},
        )
        assert agent_units_res.status_code == 200
        assert len(agent_units_res.json()["data"]) == 5
        next_cursor = agent_units_res.json()["next_cursor"]
        assert next_cursor is not None
        page2_res = await client.get(
            "/api/v1/agent/units",
            params={"limit": 5, "cursor": next_cursor},
            headers={"Authorization": f"Bearer {agent1_token}"},
        )
        assert page2_res.status_code == 200
        assert len(page2_res.json()["data"]) == 4
        assert page2_res.json()["next_cursor"] is None
        returned_ids = {
            item["id"] for item in [*agent_units_res.json()["data"], *page2_res.json()["data"]]
        }
        assert len(returned_ids) == 9
        assert all(item["area"] != "Subang" for item in page2_res.json()["data"])

        assert (await client.get("/api/v1/agent/units")).status_code == 401
        assert (
            await client.get(
                "/api/v1/agent/units",
                headers={"Authorization": f"Bearer {student_token}"},
            )
        ).status_code == 403
        assert (
            await client.get(
                "/api/v1/agent/units?cursor=bad-cursor",
                headers={"Authorization": f"Bearer {agent1_token}"},
            )
        ).status_code == 422

        assert (
            await client.patch(
                f"/api/v1/units/{unit_body['id']}",
                json={"rent_sen": 70000},
            )
        ).status_code == 401
        assert (
            await client.patch(
                f"/api/v1/units/{unit_body['id']}",
                headers={"Authorization": f"Bearer {student_token}"},
                json={"rent_sen": 70000},
            )
        ).status_code == 403
        assert (
            await client.patch(
                f"/api/v1/units/{unit_body['id']}",
                headers={"Authorization": f"Bearer {agent2_token}"},
                json={"rent_sen": 70000},
            )
        ).status_code == 404
        assert (
            await client.patch(
                f"/api/v1/units/{new_id('un')}",
                headers={"Authorization": f"Bearer {agent1_token}"},
                json={"rent_sen": 70000},
            )
        ).status_code == 404

        assert (
            await client.post(
                f"/api/v1/units/{unit_body['id']}/photos",
                headers={"Authorization": f"Bearer {agent2_token}"},
                json={"url": "https://cdn.example.com/hijack.jpg", "position": 2},
            )
        ).status_code == 404
        assert (
            await client.post(
                f"/api/v1/units/{new_id('un')}/photos",
                headers={"Authorization": f"Bearer {agent1_token}"},
                json={"url": "https://cdn.example.com/missing.jpg", "position": 2},
            )
        ).status_code == 404

    engine, session_maker = create_engine_and_sessionmaker(base_settings.database_url)
    try:
        async with session_maker() as session:
            with pytest.raises(AppError) as prop_exc:
                await get_owned_property(session, ids["prop1_id"], ids["agent2_id"])
            assert prop_exc.value.status_code == 404
            assert prop_exc.value.code == "NOT_FOUND"
            with pytest.raises(AppError) as unit_exc:
                await get_owned_unit(session, ids["published_sunway_id"], ids["agent2_id"])
            assert unit_exc.value.status_code == 404
            assert unit_exc.value.code == "NOT_FOUND"
    finally:
        await engine.dispose()


async def test_unit_roommates_endpoint_filters_scores_and_preserves_privacy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_jwks_cache()
    base_settings = Settings()
    ids = await _seed_units_fixture(base_settings.database_url)
    private_key, jwks_payload = _generate_rsa_jwk_pair()
    monkeypatch.setattr("jwt.jwks_client.PyJWKClient.fetch_data", lambda self: jwks_payload)
    student_viewer_token = _sign_token(private_key, sub="seed_student_01")
    agent_token = _sign_token(private_key, sub="seed_agent_01")

    engine, session_maker = create_engine_and_sessionmaker(base_settings.database_url)
    try:
        async with session_maker() as session, session.begin():
            viewer_user = await session.scalar(
                select(User).where(User.clerk_user_id == "seed_student_01")
            )
            assert viewer_user is not None
            viewer_user_id = viewer_user.id
            viewer_profile = StudentProfile(
                user_id=viewer_user_id,
                university=None,
                matchable=True,
            )
            peer_exact_id = new_id("usr")
            peer_fallback_id = new_id("usr")
            peer_wrong_gender_id = new_id("usr")
            peer_unmatchable_id = new_id("usr")
            session.add_all(
                [
                    viewer_profile,
                    User(
                        id=peer_exact_id,
                        clerk_user_id="rm_exact",
                        role="student",
                        email="nurul.room@student.demo",
                        full_name="Nurul Aisyah",
                        status="active",
                    ),
                    User(
                        id=peer_fallback_id,
                        clerk_user_id="rm_fallback",
                        role="student",
                        email="mei.room@student.demo",
                        full_name="Mei Tan",
                        status="active",
                    ),
                    User(
                        id=peer_wrong_gender_id,
                        clerk_user_id="rm_male",
                        role="student",
                        email="daniel.room@student.demo",
                        full_name="Daniel Lim",
                        status="active",
                    ),
                    User(
                        id=peer_unmatchable_id,
                        clerk_user_id="rm_hidden",
                        role="student",
                        email="hidden.room@student.demo",
                        full_name="Hidden Student",
                        status="active",
                    ),
                ]
            )
            await session.flush()
            session.add_all(
                [
                    StudentProfile(
                        user_id=peer_exact_id,
                        university="Sunway University",
                        budget_min=45000,
                        budget_max=90000,
                        move_in_date=date(2027, 1, 15),
                        lease_months=12,
                        matchable=True,
                        prefs={
                            "gender": "female",
                            "nationality": "Malaysian",
                            "race": "Malay",
                            "languages": ["English", "Bahasa Melayu"],
                            "hobbies": ["Badminton", "Reading"],
                            "sleep": "early",
                            "cleanliness": 4,
                            "smoking": False,
                        },
                    ),
                    StudentProfile(
                        user_id=peer_fallback_id,
                        university="Asia Pacific University",
                        budget_min=50000,
                        budget_max=85000,
                        move_in_date=date(2027, 1, 20),
                        lease_months=12,
                        matchable=True,
                        prefs={
                            "gender": "female",
                            "nationality": "prefer_not_to_say",
                            "race": "Chinese",
                            "languages": ["English", "Mandarin"],
                            "hobbies": ["Badminton"],
                            "sleep": "flexible",
                            "cleanliness": 4,
                            "smoking": False,
                        },
                    ),
                    StudentProfile(
                        user_id=peer_wrong_gender_id,
                        university="Sunway University",
                        budget_min=50000,
                        budget_max=90000,
                        move_in_date=date(2027, 1, 15),
                        lease_months=12,
                        matchable=True,
                        prefs={
                            "gender": "male",
                            "languages": ["English"],
                            "hobbies": ["Badminton"],
                        },
                    ),
                    StudentProfile(
                        user_id=peer_unmatchable_id,
                        university="Sunway University",
                        budget_min=50000,
                        budget_max=90000,
                        move_in_date=date(2027, 1, 15),
                        lease_months=12,
                        matchable=False,
                        prefs={"gender": "female"},
                    ),
                ]
            )
    finally:
        await engine.dispose()

    app = create_app(
        settings=Settings(
            database_url=base_settings.database_url,
            clerk_jwks_url="https://clerk.test/.well-known/jwks.json",
            clerk_issuer="https://clerk.test",
        )
    )

    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        female_unit_id = ids["published_sunway_id"]
        assert (await client.get(f"/api/v1/units/{female_unit_id}/roommates")).status_code == 401
        assert (
            await client.get(
                f"/api/v1/units/{female_unit_id}/roommates",
                headers={"Authorization": f"Bearer {agent_token}"},
            )
        ).status_code == 403
        assert (
            await client.get(
                f"/api/v1/units/{ids['draft_id']}/roommates",
                headers={"Authorization": f"Bearer {student_viewer_token}"},
            )
        ).status_code == 404

        incomplete_res = await client.get(
            f"/api/v1/units/{female_unit_id}/roommates",
            headers={"Authorization": f"Bearer {student_viewer_token}"},
        )
        assert incomplete_res.status_code == 200
        incomplete_body = incomplete_res.json()
        assert incomplete_body["profile_ready"] is False
        assert incomplete_body["roommates"] == []
        assert set(incomplete_body["missing_fields"]) == {
            "university",
            "budget",
            "move_in_date",
            "lease_months",
        }

        engine, session_maker = create_engine_and_sessionmaker(base_settings.database_url)
        try:
            async with session_maker() as session, session.begin():
                viewer = await session.get(StudentProfile, viewer_user_id)
                assert viewer is not None
                viewer.university = "Sunway University"
                viewer.budget_min = 50000
                viewer.budget_max = 95000
                viewer.move_in_date = date(2027, 1, 10)
                viewer.lease_months = 12
                viewer.prefs = {
                    "gender": "female",
                    "roommate_gender": "female",
                    "nationality": "Malaysian",
                    "race": "Malay",
                    "languages": ["English", "Bahasa Melayu"],
                    "hobbies": ["Badminton"],
                    "sleep": "early",
                    "cleanliness": 4,
                    "smoking": False,
                }
        finally:
            await engine.dispose()

        ready_res = await client.get(
            f"/api/v1/units/{female_unit_id}/roommates",
            headers={"Authorization": f"Bearer {student_viewer_token}"},
        )
        assert ready_res.status_code == 200
        body = ready_res.json()
        assert body["profile_ready"] is True
        assert body["unit_id"] == female_unit_id
        assert body["gender_policy"] == "female"
        assert body["total_matches"] == 2
        returned_ids = [item["student_id"] for item in body["roommates"]]
        assert returned_ids[0] == peer_exact_id
        assert peer_fallback_id in returned_ids
        assert peer_wrong_gender_id not in returned_ids
        assert peer_unmatchable_id not in returned_ids
        assert viewer_user_id not in returned_ids

        top_match, fallback_match = body["roommates"]
        assert top_match["first_name"] == "Nurul"
        assert top_match["same_university"] is True
        assert top_match["shared_languages"] == ["English", "Bahasa Melayu"]
        assert top_match["shared_hobbies"] == ["Badminton"]
        assert top_match["nationality"] == "Malaysian"
        assert fallback_match["first_name"] == "Mei"
        assert fallback_match["same_university"] is False
        assert fallback_match["nationality"] is None
        for item in body["roommates"]:
            _assert_no_forbidden_keys(item)
            assert "race" not in item
            assert "full_name" not in item
            assert "email" not in item
            assert "phone" not in item
            assert all(
                "Malay" not in reason and "Chinese" not in reason
                for reason in item["match_reasons"]
            )
