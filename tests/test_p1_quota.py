import asyncio
import json
from datetime import UTC, date, datetime, timedelta

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from httpx import ASGITransport, AsyncClient
from jwt.algorithms import RSAAlgorithm
from sqlalchemy import func, select, text

from app.features.auth import clear_jwks_cache
from app.main import create_app
from app.shared import (
    AgentProfile,
    Property,
    Settings,
    Unit,
    UnitPhoto,
    User,
    create_engine_and_sessionmaker,
    new_id,
)


def _generate_rsa_jwk_pair() -> tuple[rsa.RSAPrivateKey, dict[str, object]]:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_jwk = json.loads(RSAAlgorithm.to_jwk(private_key.public_key()))
    public_jwk["kid"] = "test-kid-1"
    public_jwk["use"] = "sig"
    public_jwk["alg"] = "RS256"
    return private_key, {"keys": [public_jwk]}


def _sign_token(private_key: rsa.RSAPrivateKey, *, sub: str) -> str:
    now = datetime.now(tz=UTC)
    payload = {
        "sub": sub,
        "iss": "https://clerk.test",
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=5)).timestamp()),
    }
    return jwt.encode(payload, private_key, algorithm="RS256", headers={"kid": "test-kid-1"})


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


async def _seed_quota_fixture(database_url: str) -> dict[str, object]:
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
                        email="agent1@agent.demo",
                        status="active",
                    ),
                    User(
                        id=agent2_id,
                        clerk_user_id="seed_agent_02",
                        role="agent",
                        email="agent2@agent.demo",
                        status="active",
                    ),
                    User(
                        id=student_id,
                        clerk_user_id="seed_student_01",
                        role="student",
                        email="student1@student.demo",
                        status="active",
                    ),
                ]
            )
            await session.flush()

            session.add_all(
                [
                    AgentProfile(user_id=agent1_id, display_name="Agent One"),
                    AgentProfile(user_id=agent2_id, display_name="Agent Two"),
                ]
            )
            await session.flush()

            prop1_id = new_id("prp")
            prop2_id = new_id("prp")
            session.add_all(
                [
                    Property(id=prop1_id, agent_id=agent1_id, area="Sunway", verified=True),
                    Property(id=prop2_id, agent_id=agent2_id, area="Subang", verified=True),
                ]
            )
            await session.flush()

            agent1_drafts: list[str] = []
            for idx in range(3):
                pub_id = new_id("un")
                session.add(
                    Unit(
                        id=pub_id,
                        property_id=prop1_id,
                        title=f"Agent1 Pub {idx}",
                        rent_sen=60000,
                        available_from=date(2026, 7, 1),
                        status="published",
                    )
                )
            for idx in range(3):
                draft_id = new_id("un")
                agent1_drafts.append(draft_id)
                session.add(
                    Unit(
                        id=draft_id,
                        property_id=prop1_id,
                        title=f"Agent1 Draft {idx}",
                        rent_sen=62000,
                        available_from=date(2026, 7, 1),
                        status="draft",
                    )
                )
                for pos in range(3):
                    session.add(
                        UnitPhoto(
                            id=new_id("pho"),
                            unit_id=draft_id,
                            url=f"https://cdn.example.com/{draft_id}-{pos}.jpg",
                            position=pos,
                        )
                    )

            no_photos_id = new_id("un")
            session.add(
                Unit(
                    id=no_photos_id,
                    property_id=prop1_id,
                    title="Agent1 Under Photos",
                    rent_sen=61000,
                    available_from=date(2026, 7, 1),
                    status="draft",
                )
            )
            agent2_drafts: list[str] = []
            for idx in range(3):
                pub_id = new_id("un")
                session.add(
                    Unit(
                        id=pub_id,
                        property_id=prop2_id,
                        title=f"Agent2 Pub {idx}",
                        rent_sen=65000,
                        available_from=date(2026, 7, 1),
                        status="published",
                    )
                )
            for idx in range(3):
                draft_id = new_id("un")
                agent2_drafts.append(draft_id)
                session.add(
                    Unit(
                        id=draft_id,
                        property_id=prop2_id,
                        title=f"Agent2 Draft {idx}",
                        rent_sen=66000,
                        available_from=date(2026, 7, 1),
                        status="draft",
                    )
                )
                for pos in range(3):
                    session.add(
                        UnitPhoto(
                            id=new_id("pho"),
                            unit_id=draft_id,
                            url=f"https://cdn.example.com/{draft_id}-{pos}.jpg",
                            position=pos,
                        )
                    )

            return {
                "agent1_id": agent1_id,
                "agent2_id": agent2_id,
                "prop1_id": prop1_id,
                "agent1_drafts": agent1_drafts,
                "no_photos_id": no_photos_id,
                "agent2_drafts": agent2_drafts,
            }
    finally:
        await engine.dispose()


async def _add_unit_with_status(
    database_url: str,
    property_id: str,
    status: str,
) -> str:
    engine, session_maker = create_engine_and_sessionmaker(database_url)
    try:
        async with session_maker() as session, session.begin():
            unit_id = new_id("un")
            session.add(
                Unit(
                    id=unit_id,
                    property_id=property_id,
                    title=f"Status {status}",
                    rent_sen=64000,
                    available_from=date(2026, 7, 1),
                    status=status,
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
            return unit_id
    finally:
        await engine.dispose()


async def _count_published_units(database_url: str, agent_user_id: str) -> int:
    engine, session_maker = create_engine_and_sessionmaker(database_url)
    try:
        async with session_maker() as session:
            count = await session.scalar(
                select(func.count(Unit.id))
                .join(Property, Property.id == Unit.property_id)
                .where(Property.agent_id == agent_user_id, Unit.status == "published")
            )
            return int(count or 0)
    finally:
        await engine.dispose()


async def test_publish_unit_quota_validation_auth_and_ownership(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_jwks_cache()
    base_settings = Settings()
    fixture = await _seed_quota_fixture(base_settings.database_url)
    agent1_drafts = fixture["agent1_drafts"]
    assert isinstance(agent1_drafts, list)
    agent1_id = str(fixture["agent1_id"])
    prop1_id = str(fixture["prop1_id"])
    no_photos_id = str(fixture["no_photos_id"])
    agent2_drafts = fixture["agent2_drafts"]
    assert isinstance(agent2_drafts, list)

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
    student_token = _sign_token(private_key, sub="seed_student_01")

    async with (
        app.router.lifespan_context(app),
        AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client,
    ):
        unauth_res = await client.post(f"/api/v1/units/{agent1_drafts[0]}/publish")
        assert unauth_res.status_code == 401

        forbidden_res = await client.post(
            f"/api/v1/units/{agent1_drafts[0]}/publish",
            headers={"Authorization": f"Bearer {student_token}"},
        )
        assert forbidden_res.status_code == 403

        cross_owner_res = await client.post(
            f"/api/v1/units/{agent2_drafts[0]}/publish",
            headers={"Authorization": f"Bearer {agent1_token}"},
        )
        assert cross_owner_res.status_code == 404

        under_photos_res = await client.post(
            f"/api/v1/units/{no_photos_id}/publish",
            headers={"Authorization": f"Bearer {agent1_token}"},
        )
        assert under_photos_res.status_code == 422
        assert under_photos_res.json()["details"] == {"min_photos": 1, "photos_count": 0}

        add_one_photo_res = await client.post(
            f"/api/v1/units/{no_photos_id}/photos",
            headers={"Authorization": f"Bearer {agent1_token}"},
            json={"url": "https://cdn.example.com/single-photo.jpg", "position": 0},
        )
        assert add_one_photo_res.status_code == 201
        one_photo_publish_res = await client.post(
            f"/api/v1/units/{no_photos_id}/publish",
            headers={"Authorization": f"Bearer {agent1_token}"},
        )
        assert one_photo_publish_res.status_code == 200
        assert one_photo_publish_res.json() == {"status": "published", "used": 4, "limit": 5}

        pub5_res = await client.post(
            f"/api/v1/units/{agent1_drafts[0]}/publish",
            headers={"Authorization": f"Bearer {agent1_token}"},
        )
        assert pub5_res.status_code == 200
        assert pub5_res.json() == {"status": "published", "used": 5, "limit": 5}

        idempotent_res = await client.post(
            f"/api/v1/units/{agent1_drafts[0]}/publish",
            headers={"Authorization": f"Bearer {agent1_token}"},
        )
        assert idempotent_res.status_code == 200
        assert idempotent_res.json() == {"status": "published", "used": 5, "limit": 5}

        pub6_res = await client.post(
            f"/api/v1/units/{agent1_drafts[1]}/publish",
            headers={"Authorization": f"Bearer {agent1_token}"},
        )
        assert pub6_res.status_code == 402
        pub6_body = pub6_res.json()
        _assert_error_envelope(
            pub6_body,
            "LISTING_LIMIT_REACHED",
            pub6_res.headers.get("x-trace-id"),
        )
        assert pub6_body["details"] == {
            "limit": 5,
            "used": 5,
            "upgrade_url": "/agent/billing",
        }

        for locked_status in ("paused", "rented", "archived"):
            locked_id = await _add_unit_with_status(
                base_settings.database_url,
                prop1_id,
                locked_status,
            )
            conflict_res = await client.post(
                f"/api/v1/units/{locked_id}/publish",
                headers={"Authorization": f"Bearer {agent1_token}"},
            )
            assert conflict_res.status_code == 409
            _assert_error_envelope(
                conflict_res.json(),
                "CONFLICT",
                conflict_res.headers.get("x-trace-id"),
            )

    assert await _count_published_units(base_settings.database_url, agent1_id) == 5


async def test_publish_unit_concurrent_race_advisory_lock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_jwks_cache()
    base_settings = Settings()
    fixture = await _seed_quota_fixture(base_settings.database_url)
    agent2_id = str(fixture["agent2_id"])
    agent2_drafts = fixture["agent2_drafts"]
    assert isinstance(agent2_drafts, list)

    private_key, jwks_payload = _generate_rsa_jwk_pair()
    monkeypatch.setattr("jwt.jwks_client.PyJWKClient.fetch_data", lambda self: jwks_payload)

    settings = Settings(
        database_url=base_settings.database_url,
        clerk_jwks_url="https://clerk.test/.well-known/jwks.json",
        clerk_issuer="https://clerk.test",
        free_listing_limit=5,
    )
    app = create_app(settings=settings)
    agent2_token = _sign_token(private_key, sub="seed_agent_02")
    auth_headers = {"Authorization": f"Bearer {agent2_token}"}

    async with (
        app.router.lifespan_context(app),
        AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client,
    ):
        warm_res = await client.post(
            f"/api/v1/units/{agent2_drafts[0]}/publish",
            headers=auth_headers,
        )
        assert warm_res.status_code == 200
        assert warm_res.json() == {"status": "published", "used": 4, "limit": 5}

        res_a, res_b = await asyncio.gather(
            client.post(
                f"/api/v1/units/{agent2_drafts[1]}/publish",
                headers=auth_headers,
            ),
            client.post(
                f"/api/v1/units/{agent2_drafts[2]}/publish",
                headers=auth_headers,
            ),
        )

        responses = sorted([res_a, res_b], key=lambda res: res.status_code)
        assert [res.status_code for res in responses] == [200, 402]
        assert responses[0].json() == {"status": "published", "used": 5, "limit": 5}
        _assert_error_envelope(
            responses[1].json(),
            "LISTING_LIMIT_REACHED",
            responses[1].headers.get("x-trace-id"),
        )
        assert responses[1].json()["details"] == {
            "limit": 5,
            "used": 5,
            "upgrade_url": "/agent/billing",
        }

    assert await _count_published_units(base_settings.database_url, agent2_id) == 5
