import json
from datetime import UTC, date, datetime, timedelta

import jwt
import pytest
import structlog.testing
from cryptography.hazmat.primitives.asymmetric import rsa
from httpx import ASGITransport, AsyncClient
from jwt.algorithms import RSAAlgorithm
from sqlalchemy import select, text, update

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
    utcnow,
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


async def _seed_admin_billing_fixture(database_url: str) -> dict[str, str]:
    engine, session_maker = create_engine_and_sessionmaker(database_url)
    try:
        async with session_maker() as session, session.begin():
            await session.execute(text("TRUNCATE TABLE users CASCADE"))

            admin_id = new_id("usr")
            student_id = new_id("usr")
            agent_ids = [new_id("usr") for _ in range(5)]
            session.add_all(
                [
                    User(
                        id=admin_id,
                        clerk_user_id="seed_admin_01",
                        role="admin",
                        email="admin@rentaja.demo",
                        status="active",
                    ),
                    User(
                        id=student_id,
                        clerk_user_id="seed_student_01",
                        role="student",
                        email="student@student.demo",
                        status="active",
                    ),
                    User(
                        id=agent_ids[0],
                        clerk_user_id="seed_agent_01",
                        role="agent",
                        email="agent1@agent.demo",
                        status="active",
                    ),
                    *[
                        User(
                            id=agent_id,
                            clerk_user_id=f"seed_agent_0{idx + 2}",
                            role="agent",
                            email=f"agent{idx + 2}@agent.demo",
                            status="active",
                        )
                        for idx, agent_id in enumerate(agent_ids[1:])
                    ],
                ]
            )
            await session.flush()

            for idx, agent_id in enumerate(agent_ids):
                session.add(
                    AgentProfile(
                        user_id=agent_id,
                        display_name=f"Agent {idx + 1}",
                        agency_name="Test Realty",
                        ren_number=f"REN {1000 + idx}",
                        verified_at=utcnow() if idx == 0 else None,
                    )
                )
            await session.flush()

            prop1_id = new_id("prp")
            session.add(
                Property(
                    id=prop1_id,
                    agent_id=agent_ids[0],
                    area="Sunway",
                    verified=True,
                )
            )
            prop2_id = new_id("prp")
            session.add(
                Property(
                    id=prop2_id,
                    agent_id=agent_ids[1],
                    area="Subang",
                    verified=False,
                )
            )
            await session.flush()

            published_unit_id = ""
            for idx in range(3):
                unit_id = new_id("un")
                if idx == 0:
                    published_unit_id = unit_id
                session.add(
                    Unit(
                        id=unit_id,
                        property_id=prop1_id,
                        title=f"Pub Unit {idx}",
                        rent_sen=60000 + idx * 1000,
                        available_from=date(2026, 7, 1),
                        status="published",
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

            draft_unit_id = new_id("un")
            no_photo_unit_id = new_id("un")
            session.add_all(
                [
                    Unit(
                        id=draft_unit_id,
                        property_id=prop1_id,
                        title="Draft Unit",
                        rent_sen=65000,
                        available_from=date(2026, 7, 1),
                        status="draft",
                    ),
                    Unit(
                        id=no_photo_unit_id,
                        property_id=prop2_id,
                        title="No Photos Unit",
                        rent_sen=55000,
                        available_from=date(2026, 7, 1),
                        status="draft",
                    ),
                ]
            )

            return {
                "admin_id": admin_id,
                "agent1_id": agent_ids[0],
                "agent2_id": agent_ids[1],
                "prop1_id": prop1_id,
                "published_unit_id": published_unit_id,
                "no_photo_unit_id": no_photo_unit_id,
            }
    finally:
        await engine.dispose()


async def test_admin_verifications_list_approve_reject_and_audit_log(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_jwks_cache()
    base_settings = Settings()
    fixture = await _seed_admin_billing_fixture(base_settings.database_url)

    private_key, jwks_payload = _generate_rsa_jwk_pair()
    monkeypatch.setattr("jwt.jwks_client.PyJWKClient.fetch_data", lambda self: jwks_payload)

    settings = Settings(
        database_url=base_settings.database_url,
        clerk_jwks_url="https://clerk.test/.well-known/jwks.json",
        clerk_issuer="https://clerk.test",
    )
    app = create_app(settings=settings)
    admin_token = _sign_token(private_key, sub="seed_admin_01")
    agent_token = _sign_token(private_key, sub="seed_agent_01")
    student_token = _sign_token(private_key, sub="seed_student_01")

    async with (
        app.router.lifespan_context(app),
        AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client,
    ):
        unauth_res = await client.get("/api/v1/admin/verifications")
        assert unauth_res.status_code == 401

        for token in (agent_token, student_token):
            forbidden_list = await client.get(
                "/api/v1/admin/verifications",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert forbidden_list.status_code == 403
            forbidden_patch = await client.patch(
                f"/api/v1/admin/verifications/{fixture['agent2_id']}",
                headers={"Authorization": f"Bearer {token}"},
                json={"approved": True},
            )
            assert forbidden_patch.status_code == 403

        bad_cursor_res = await client.get(
            "/api/v1/admin/verifications?cursor=not-valid-base64!!!",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert bad_cursor_res.status_code == 422

        collected: list[dict[str, object]] = []
        cursor: str | None = None
        pages = 0
        while True:
            params: dict[str, str | int] = {"limit": 2}
            if cursor is not None:
                params["cursor"] = cursor
            page_res = await client.get(
                "/api/v1/admin/verifications",
                headers={"Authorization": f"Bearer {admin_token}"},
                params=params,
            )
            assert page_res.status_code == 200
            body = page_res.json()
            collected.extend(body["data"])
            pages += 1
            cursor = body["next_cursor"]
            if cursor is None:
                break

        assert pages == 3
        assert len(collected) == 5

        with structlog.testing.capture_logs() as logs:
            approve_res = await client.patch(
                f"/api/v1/admin/verifications/{fixture['agent2_id']}",
                headers={"Authorization": f"Bearer {admin_token}"},
                json={"approved": True, "note": "REN verified"},
            )
        assert approve_res.status_code == 200
        assert approve_res.json()["verified_at"] is not None
        audit_events = [entry for entry in logs if entry.get("event") == "admin_audit"]
        assert len(audit_events) == 1
        assert audit_events[0]["action"] == "approve"
        assert audit_events[0]["entity_id"] == fixture["agent2_id"]

        engine, session_maker = create_engine_and_sessionmaker(base_settings.database_url)
        try:
            async with session_maker() as session:
                approved_verified = await session.scalar(
                    select(Property.verified).where(Property.agent_id == fixture["agent2_id"])
                )
                assert approved_verified is True
        finally:
            await engine.dispose()

        with structlog.testing.capture_logs() as reject_logs:
            reject_res = await client.patch(
                f"/api/v1/admin/verifications/{fixture['agent2_id']}",
                headers={"Authorization": f"Bearer {admin_token}"},
                json={"approved": False, "note": "Expired REN"},
            )
        assert reject_res.status_code == 200
        assert reject_res.json()["verified_at"] is None
        reject_audit = [entry for entry in reject_logs if entry.get("event") == "admin_audit"]
        assert len(reject_audit) == 1
        assert reject_audit[0]["action"] == "reject"

        engine, session_maker = create_engine_and_sessionmaker(base_settings.database_url)
        try:
            async with session_maker() as session:
                rejected_verified = await session.scalar(
                    select(Property.verified).where(Property.agent_id == fixture["agent2_id"])
                )
                assert rejected_verified is False
        finally:
            await engine.dispose()

        missing_res = await client.patch(
            f"/api/v1/admin/verifications/{new_id('usr')}",
            headers={"Authorization": f"Bearer {admin_token}"},
            json={"approved": True},
        )
        assert missing_res.status_code == 404


async def test_admin_listings_filter_moderate_and_404(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_jwks_cache()
    base_settings = Settings()
    fixture = await _seed_admin_billing_fixture(base_settings.database_url)

    private_key, jwks_payload = _generate_rsa_jwk_pair()
    monkeypatch.setattr("jwt.jwks_client.PyJWKClient.fetch_data", lambda self: jwks_payload)

    settings = Settings(
        database_url=base_settings.database_url,
        clerk_jwks_url="https://clerk.test/.well-known/jwks.json",
        clerk_issuer="https://clerk.test",
    )
    app = create_app(settings=settings)
    admin_token = _sign_token(private_key, sub="seed_admin_01")
    agent_token = _sign_token(private_key, sub="seed_agent_01")

    async with (
        app.router.lifespan_context(app),
        AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client,
    ):
        assert (await client.get("/api/v1/admin/listings")).status_code == 401
        assert (
            await client.get(
                "/api/v1/admin/listings",
                headers={"Authorization": f"Bearer {agent_token}"},
            )
        ).status_code == 403

        list_res = await client.get(
            "/api/v1/admin/listings?status=published&limit=2",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert list_res.status_code == 200
        assert len(list_res.json()["data"]) == 2
        listings_cursor = list_res.json()["next_cursor"]
        assert listings_cursor is not None
        page2_res = await client.get(
            "/api/v1/admin/listings",
            params={"status": "published", "limit": 2, "cursor": listings_cursor},
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert page2_res.status_code == 200
        assert len(page2_res.json()["data"]) == 1
        assert page2_res.json()["next_cursor"] is None

        nul_cursor_res = await client.get(
            "/api/v1/admin/listings?cursor=AAAA",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert nul_cursor_res.status_code == 422
        _assert_error_envelope(
            nul_cursor_res.json(),
            "VALIDATION_ERROR",
            nul_cursor_res.headers.get("x-trace-id"),
        )

        pause_res = await client.patch(
            f"/api/v1/admin/listings/{fixture['published_unit_id']}",
            headers={"Authorization": f"Bearer {admin_token}"},
            json={"status": "paused", "note": "Quality review"},
        )
        assert pause_res.status_code == 200
        assert pause_res.json()["status"] == "paused"

        with structlog.testing.capture_logs() as pub_logs:
            republish_res = await client.patch(
                f"/api/v1/admin/listings/{fixture['published_unit_id']}",
                headers={"Authorization": f"Bearer {admin_token}"},
                json={"status": "published", "note": "Approved"},
            )
        assert republish_res.status_code == 200
        assert republish_res.json()["status"] == "published"
        pub_audit = [entry for entry in pub_logs if entry.get("event") == "admin_audit"]
        assert len(pub_audit) == 1
        assert pub_audit[0]["before"] == {"status": "paused"}
        assert pub_audit[0]["after"] == {"status": "published"}

        quota_app = create_app(
            settings=Settings(
                database_url=base_settings.database_url,
                clerk_jwks_url="https://clerk.test/.well-known/jwks.json",
                clerk_issuer="https://clerk.test",
                free_listing_limit=2,
            )
        )
        pause2_res = await client.patch(
            f"/api/v1/admin/listings/{fixture['published_unit_id']}",
            headers={"Authorization": f"Bearer {admin_token}"},
            json={"status": "paused", "note": "Quota cap check"},
        )
        assert pause2_res.status_code == 200
        async with (
            quota_app.router.lifespan_context(quota_app),
            AsyncClient(
                transport=ASGITransport(app=quota_app),
                base_url="http://test",
            ) as quota_client,
        ):
            over_quota_res = await quota_client.patch(
                f"/api/v1/admin/listings/{fixture['published_unit_id']}",
                headers={"Authorization": f"Bearer {admin_token}"},
                json={"status": "published"},
            )
            assert over_quota_res.status_code == 402
            assert over_quota_res.json()["code"] == "LISTING_LIMIT_REACHED"

        republish2_res = await client.patch(
            f"/api/v1/admin/listings/{fixture['published_unit_id']}",
            headers={"Authorization": f"Bearer {admin_token}"},
            json={"status": "published"},
        )
        assert republish2_res.status_code == 200

        archive_res = await client.patch(
            f"/api/v1/admin/listings/{fixture['published_unit_id']}",
            headers={"Authorization": f"Bearer {admin_token}"},
            json={"status": "archived", "note": "Withdrawn"},
        )
        assert archive_res.status_code == 200
        assert archive_res.json()["status"] == "archived"

        archived_to_paused_res = await client.patch(
            f"/api/v1/admin/listings/{fixture['published_unit_id']}",
            headers={"Authorization": f"Bearer {admin_token}"},
            json={"status": "paused"},
        )
        assert archived_to_paused_res.status_code == 409
        _assert_error_envelope(
            archived_to_paused_res.json(),
            "CONFLICT",
            archived_to_paused_res.headers.get("x-trace-id"),
        )

        engine, session_maker = create_engine_and_sessionmaker(base_settings.database_url)
        try:
            async with session_maker() as session, session.begin():
                rented_unit_id = new_id("un")
                session.add(
                    Unit(
                        id=rented_unit_id,
                        property_id=fixture["prop1_id"],
                        title="Rented Unit",
                        rent_sen=70000,
                        available_from=date(2026, 7, 1),
                        status="rented",
                    )
                )
        finally:
            await engine.dispose()

        rented_mod_res = await client.patch(
            f"/api/v1/admin/listings/{rented_unit_id}",
            headers={"Authorization": f"Bearer {admin_token}"},
            json={"status": "paused"},
        )
        assert rented_mod_res.status_code == 409
        _assert_error_envelope(
            rented_mod_res.json(),
            "CONFLICT",
            rented_mod_res.headers.get("x-trace-id"),
        )

        invalid_pub_res = await client.patch(
            f"/api/v1/admin/listings/{fixture['no_photo_unit_id']}",
            headers={"Authorization": f"Bearer {admin_token}"},
            json={"status": "published"},
        )
        assert invalid_pub_res.status_code == 422
        _assert_error_envelope(
            invalid_pub_res.json(),
            "VALIDATION_ERROR",
            invalid_pub_res.headers.get("x-trace-id"),
        )

        missing_res = await client.patch(
            f"/api/v1/admin/listings/{new_id('un')}",
            headers={"Authorization": f"Bearer {admin_token}"},
            json={"status": "paused"},
        )
        assert missing_res.status_code == 404


async def test_billing_plan_counts_published_units_and_enforces_agent_role(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_jwks_cache()
    base_settings = Settings()
    await _seed_admin_billing_fixture(base_settings.database_url)

    private_key, jwks_payload = _generate_rsa_jwk_pair()
    monkeypatch.setattr("jwt.jwks_client.PyJWKClient.fetch_data", lambda self: jwks_payload)

    settings = Settings(
        database_url=base_settings.database_url,
        clerk_jwks_url="https://clerk.test/.well-known/jwks.json",
        clerk_issuer="https://clerk.test",
        free_listing_limit=7,
    )
    app = create_app(settings=settings)
    agent_token = _sign_token(private_key, sub="seed_agent_01")
    student_token = _sign_token(private_key, sub="seed_student_01")
    admin_token = _sign_token(private_key, sub="seed_admin_01")

    async with (
        app.router.lifespan_context(app),
        AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client,
    ):
        unauth_res = await client.get("/api/v1/billing/plan")
        assert unauth_res.status_code == 401
        _assert_error_envelope(
            unauth_res.json(),
            "UNAUTHORIZED",
            unauth_res.headers.get("x-trace-id"),
        )

        for token in (student_token, admin_token):
            forbidden_res = await client.get(
                "/api/v1/billing/plan",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert forbidden_res.status_code == 403

        plan_res = await client.get(
            "/api/v1/billing/plan",
            headers={"Authorization": f"Bearer {agent_token}"},
        )
        assert plan_res.status_code == 200
        assert plan_res.json() == {
            "plan_id": "free",
            "listing_limit": 7,
            "used": 3,
            "quote_allowance": 10,
        }

        engine, session_maker = create_engine_and_sessionmaker(base_settings.database_url)
        try:
            async with session_maker() as session, session.begin():
                agent_user = await session.scalar(
                    select(User).where(User.clerk_user_id == "seed_agent_01")
                )
                assert agent_user is not None
                draft_unit = await session.scalar(
                    select(Unit)
                    .join(Property, Unit.property_id == Property.id)
                    .where(Property.agent_id == agent_user.id, Unit.status == "draft")
                )
                assert draft_unit is not None
                await session.execute(
                    update(Unit).where(Unit.id == draft_unit.id).values(status="published")
                )
        finally:
            await engine.dispose()

        updated_plan_res = await client.get(
            "/api/v1/billing/plan",
            headers={"Authorization": f"Bearer {agent_token}"},
        )
        assert updated_plan_res.status_code == 200
        assert updated_plan_res.json() == {
            "plan_id": "free",
            "listing_limit": 7,
            "used": 4,
            "quote_allowance": 10,
        }


async def test_billing_plan_uses_configured_free_quote_allowance(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_jwks_cache()
    base_settings = Settings()
    await _seed_admin_billing_fixture(base_settings.database_url)

    private_key, jwks_payload = _generate_rsa_jwk_pair()
    monkeypatch.setattr("jwt.jwks_client.PyJWKClient.fetch_data", lambda self: jwks_payload)

    settings = Settings(
        database_url=base_settings.database_url,
        clerk_jwks_url="https://clerk.test/.well-known/jwks.json",
        clerk_issuer="https://clerk.test",
        free_quote_allowance=25,
    )
    app = create_app(settings=settings)
    agent_token = _sign_token(private_key, sub="seed_agent_01")

    async with (
        app.router.lifespan_context(app),
        AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client,
    ):
        plan_res = await client.get(
            "/api/v1/billing/plan",
            headers={"Authorization": f"Bearer {agent_token}"},
        )
        assert plan_res.status_code == 200
        assert plan_res.json()["quote_allowance"] == 25
