import asyncio
import json
from datetime import UTC, date, datetime, timedelta
from uuid import UUID

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from httpx import ASGITransport, AsyncClient
from jwt.algorithms import RSAAlgorithm
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.features.auth import clear_jwks_cache
from app.main import create_app
from app.seed import seed_database
from app.shared import Property, Settings, Unit, UnitPhoto, User, uuid7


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
    iss: str = "https://clerk.test",
    exp_offset_seconds: int = 300,
) -> str:
    now = datetime.now(tz=UTC)
    payload: dict[str, object] = {
        "sub": sub,
        "iss": iss,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(seconds=exp_offset_seconds)).timestamp()),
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


async def _add_draft_unit(
    database_url: str,
    property_id: UUID,
    title: str,
    photo_count: int,
) -> UUID:
    engine = create_async_engine(database_url)
    session_maker = async_sessionmaker(engine, expire_on_commit=False)
    unit_id = uuid7()
    try:
        async with session_maker() as session, session.begin():
            unit = Unit(
                id=unit_id,
                property_id=property_id,
                title=title,
                rent_sen=70000,
                deposit_months=2,
                available_from=date(2027, 2, 1),
                min_lease_months=6,
                gender_policy="mixed",
                status="draft",
                amenities={"wifi": True},
            )
            session.add(unit)
            for pos in range(1, photo_count + 1):
                session.add(
                    UnitPhoto(
                        id=uuid7(),
                        unit_id=unit_id,
                        url=f"https://res.cloudinary.com/demo/image/upload/test_{unit_id}_{pos}.jpg",
                        position=pos,
                    )
                )
    finally:
        await engine.dispose()
    return unit_id


async def _load_agent_units(
    database_url: str,
    clerk_user_id: str,
) -> tuple[UUID, UUID, list[Unit]]:
    engine = create_async_engine(database_url)
    session_maker = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with session_maker() as session:
            user = await session.scalar(
                select(User).where(User.clerk_user_id == clerk_user_id)
            )
            assert user is not None
            property_record = await session.scalar(
                select(Property).where(Property.agent_id == user.id)
            )
            assert property_record is not None
            units = list(
                (
                    await session.scalars(
                        select(Unit)
                        .where(Unit.property_id == property_record.id)
                        .order_by(Unit.title)
                    )
                ).all()
            )
            return user.id, property_record.id, units
    finally:
        await engine.dispose()


async def _count_published_units(database_url: str, agent_id: UUID) -> int:
    engine = create_async_engine(database_url)
    session_maker = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with session_maker() as session:
            count = await session.scalar(
                select(func.count(Unit.id))
                .join(Property, Property.id == Unit.property_id)
                .where(Property.agent_id == agent_id, Unit.status == "published")
            )
            return int(count or 0)
    finally:
        await engine.dispose()


async def test_publish_unit_quota_validation_auth_and_ownership(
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

    agent1_id, agent1_prop_id, agent1_units = await _load_agent_units(
        base_settings.database_url,
        "seed_agent_01",
    )
    agent1_drafts = [u for u in agent1_units if u.status == "draft"]
    assert len(agent1_drafts) == 2

    agent1_low_photo_unit_id = await _add_draft_unit(
        base_settings.database_url,
        agent1_prop_id,
        "Sunset Villa - Low Photos",
        photo_count=2,
    )
    agent1_sixth_unit_id = await _add_draft_unit(
        base_settings.database_url,
        agent1_prop_id,
        "Sunset Villa - Room 6",
        photo_count=3,
    )

    agent1_token = _sign_token(private_key, sub="seed_agent_01")
    agent2_token = _sign_token(private_key, sub="seed_agent_02")
    student_token = _sign_token(private_key, sub="seed_student_01")

    async with app.router.lifespan_context(app), AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        unauth_res = await client.post(f"/api/v1/units/{agent1_drafts[0].id}/publish")
        assert unauth_res.status_code == 401
        _assert_error_envelope(
            unauth_res.json(),
            "UNAUTHORIZED",
            unauth_res.headers.get("x-trace-id"),
        )

        student_res = await client.post(
            f"/api/v1/units/{agent1_drafts[0].id}/publish",
            headers={"Authorization": f"Bearer {student_token}"},
        )
        assert student_res.status_code == 403
        _assert_error_envelope(
            student_res.json(),
            "FORBIDDEN",
            student_res.headers.get("x-trace-id"),
        )

        non_owner_res = await client.post(
            f"/api/v1/units/{agent1_drafts[0].id}/publish",
            headers={"Authorization": f"Bearer {agent2_token}"},
        )
        assert non_owner_res.status_code == 404
        _assert_error_envelope(
            non_owner_res.json(),
            "NOT_FOUND",
            non_owner_res.headers.get("x-trace-id"),
        )

        missing_res = await client.post(
            f"/api/v1/units/{uuid7()}/publish",
            headers={"Authorization": f"Bearer {agent1_token}"},
        )
        assert missing_res.status_code == 404
        _assert_error_envelope(
            missing_res.json(),
            "NOT_FOUND",
            missing_res.headers.get("x-trace-id"),
        )

        low_photo_res = await client.post(
            f"/api/v1/units/{agent1_low_photo_unit_id}/publish",
            headers={"Authorization": f"Bearer {agent1_token}"},
        )
        assert low_photo_res.status_code == 422
        low_photo_body = low_photo_res.json()
        _assert_error_envelope(
            low_photo_body,
            "VALIDATION_ERROR",
            low_photo_res.headers.get("x-trace-id"),
        )
        assert low_photo_body["details"] == {"min_photos": 3, "photos_count": 2}

        pub4_res = await client.post(
            f"/api/v1/units/{agent1_drafts[0].id}/publish",
            headers={"Authorization": f"Bearer {agent1_token}"},
        )
        assert pub4_res.status_code == 200
        assert pub4_res.json() == {"status": "published", "used": 4, "limit": 5}

        pub5_res = await client.post(
            f"/api/v1/units/{agent1_drafts[1].id}/publish",
            headers={"Authorization": f"Bearer {agent1_token}"},
        )
        assert pub5_res.status_code == 200
        assert pub5_res.json() == {"status": "published", "used": 5, "limit": 5}

        idempotent_res = await client.post(
            f"/api/v1/units/{agent1_drafts[1].id}/publish",
            headers={"Authorization": f"Bearer {agent1_token}"},
        )
        assert idempotent_res.status_code == 200
        assert idempotent_res.json() == {"status": "published", "used": 5, "limit": 5}

        pub6_res = await client.post(
            f"/api/v1/units/{agent1_sixth_unit_id}/publish",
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

        engine = create_async_engine(base_settings.database_url)
        session_maker = async_sessionmaker(engine, expire_on_commit=False)
        blocked_ids: list[UUID] = []
        try:
            for locked_status in ("paused", "rented", "archived"):
                uid = await _add_draft_unit(
                    base_settings.database_url,
                    agent1_prop_id,
                    f"Locked {locked_status}",
                    photo_count=3,
                )
                async with session_maker() as session, session.begin():
                    row = await session.scalar(select(Unit).where(Unit.id == uid))
                    assert row is not None
                    row.status = locked_status
                blocked_ids.append(uid)
        finally:
            await engine.dispose()

        for uid in blocked_ids:
            conflict_res = await client.post(
                f"/api/v1/units/{uid}/publish",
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

    agent2_id, agent2_prop_id, agent2_units = await _load_agent_units(
        base_settings.database_url,
        "seed_agent_02",
    )
    agent2_drafts = [u for u in agent2_units if u.status == "draft"]
    assert len(agent2_drafts) == 2

    sixth_draft_id = await _add_draft_unit(
        base_settings.database_url,
        agent2_prop_id,
        "SS15 Courtyard - Room 6",
        photo_count=3,
    )

    agent2_token = _sign_token(private_key, sub="seed_agent_02")
    auth_headers = {"Authorization": f"Bearer {agent2_token}"}

    async with app.router.lifespan_context(app), AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        warm_res = await client.post(
            f"/api/v1/units/{agent2_drafts[0].id}/publish",
            headers=auth_headers,
        )
        assert warm_res.status_code == 200
        assert warm_res.json() == {"status": "published", "used": 4, "limit": 5}

        res_a, res_b = await asyncio.gather(
            client.post(
                f"/api/v1/units/{agent2_drafts[1].id}/publish",
                headers=auth_headers,
            ),
            client.post(
                f"/api/v1/units/{sixth_draft_id}/publish",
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
