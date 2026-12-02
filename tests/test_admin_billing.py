import json
from datetime import UTC, datetime, timedelta

import jwt
import pytest
import structlog.testing
from cryptography.hazmat.primitives.asymmetric import rsa
from httpx import ASGITransport, AsyncClient
from jwt.algorithms import RSAAlgorithm
from sqlalchemy import select, update

from app.features.auth import clear_jwks_cache
from app.main import create_app
from app.seed import seed_database
from app.shared import (
    AgentProfile,
    Property,
    Settings,
    Unit,
    User,
    create_engine_and_sessionmaker,
    uuid7,
)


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
) -> str:
    now = datetime.now(tz=UTC)
    payload = {
        "sub": sub,
        "iss": iss,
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


async def test_admin_verifications_list_approve_reject_and_audit_log(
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

    admin_token = _sign_token(private_key, sub="seed_admin_01")
    agent_token = _sign_token(private_key, sub="seed_agent_01")
    student_token = _sign_token(private_key, sub="seed_student_01")

    async with app.router.lifespan_context(app), AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        unauth_res = await client.get("/api/v1/admin/verifications")
        assert unauth_res.status_code == 401
        _assert_error_envelope(
            unauth_res.json(),
            "UNAUTHORIZED",
            unauth_res.headers.get("x-trace-id"),
        )

        for token in (agent_token, student_token):
            forbidden_list = await client.get(
                "/api/v1/admin/verifications",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert forbidden_list.status_code == 403
            _assert_error_envelope(
                forbidden_list.json(),
                "FORBIDDEN",
                forbidden_list.headers.get("x-trace-id"),
            )
            forbidden_patch = await client.patch(
                f"/api/v1/admin/verifications/{uuid7()}",
                headers={"Authorization": f"Bearer {token}"},
                json={"approved": True},
            )
            assert forbidden_patch.status_code == 403
            _assert_error_envelope(
                forbidden_patch.json(),
                "FORBIDDEN",
                forbidden_patch.headers.get("x-trace-id"),
            )

        bad_cursor_res = await client.get(
            "/api/v1/admin/verifications?cursor=not-a-valid-cursor",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert bad_cursor_res.status_code == 422
        _assert_error_envelope(
            bad_cursor_res.json(),
            "VALIDATION_ERROR",
            bad_cursor_res.headers.get("x-trace-id"),
        )

        collected: list[dict[str, object]] = []
        cursor: str | None = None
        pages = 0
        while True:
            params: dict[str, str | int] = {"limit": 2}
            if cursor is not None:
                params["cursor"] = cursor
            page_res = await client.get(
                "/api/v1/admin/verifications",
                params=params,
                headers={"Authorization": f"Bearer {admin_token}"},
            )
            assert page_res.status_code == 200
            body = page_res.json()
            assert set(body.keys()) == {"data", "next_cursor"}
            collected.extend(body["data"])
            pages += 1
            cursor = body["next_cursor"]
            if cursor is None:
                break

        assert pages == 3
        assert len(collected) == 6
        for item in collected:
            assert set(item.keys()) == {
                "user_id",
                "email",
                "display_name",
                "agency_name",
                "ren_number",
                "verified_at",
            }

        unauth_patch_verif = await client.patch(
            f"/api/v1/admin/verifications/{uuid7()}",
            json={"approved": True},
        )
        assert unauth_patch_verif.status_code == 401

        missing_res = await client.patch(
            f"/api/v1/admin/verifications/{uuid7()}",
            headers={"Authorization": f"Bearer {admin_token}"},
            json={"approved": True},
        )
        assert missing_res.status_code == 404
        _assert_error_envelope(
            missing_res.json(),
            "NOT_FOUND",
            missing_res.headers.get("x-trace-id"),
        )

        unverified = next(item for item in collected if item["verified_at"] is None)
        target_agent_id = str(unverified["user_id"])

        with structlog.testing.capture_logs() as approve_logs:
            approve_res = await client.patch(
                f"/api/v1/admin/verifications/{target_agent_id}",
                headers={"Authorization": f"Bearer {admin_token}"},
                json={"approved": True, "note": "REN verified"},
            )

        assert approve_res.status_code == 200
        approved_body = approve_res.json()
        assert approved_body["user_id"] == target_agent_id
        assert approved_body["verified_at"] is not None

        approve_audits = [
            entry for entry in approve_logs if entry.get("event") == "admin_audit"
        ]
        assert len(approve_audits) == 1
        approve_audit = approve_audits[0]
        assert approve_audit["entity"] == "agent_profile"
        assert approve_audit["entity_id"] == target_agent_id
        assert approve_audit["before"] == {"verified_at": None}
        assert isinstance(approve_audit["after"], dict)
        assert approve_audit["after"]["verified_at"] is not None
        assert approve_audit["note"] == "REN verified"

        engine, session_maker = create_engine_and_sessionmaker(base_settings.database_url)
        try:
            async with session_maker() as session:
                admin_user = await session.scalar(
                    select(User).where(User.clerk_user_id == "seed_admin_01")
                )
                assert admin_user is not None
                assert approve_audit["actor_id"] == str(admin_user.id)
                profile = await session.scalar(
                    select(AgentProfile).where(AgentProfile.user_id == admin_user.id)
                )
                assert profile is None
                target_profile = await session.scalar(
                    select(AgentProfile).where(AgentProfile.user_id == target_agent_id)
                )
                assert target_profile is not None
                assert target_profile.verified_at is not None
                properties = (
                    await session.scalars(
                        select(Property).where(Property.agent_id == target_agent_id)
                    )
                ).all()
                assert properties and all(item.verified for item in properties)
        finally:
            await engine.dispose()

        with structlog.testing.capture_logs() as reject_logs:
            reject_res = await client.patch(
                f"/api/v1/admin/verifications/{target_agent_id}",
                headers={"Authorization": f"Bearer {admin_token}"},
                json={"approved": False, "note": "REN expired"},
            )

        assert reject_res.status_code == 200
        rejected_body = reject_res.json()
        assert rejected_body["user_id"] == target_agent_id
        assert rejected_body["verified_at"] is None

        reject_audits = [
            entry for entry in reject_logs if entry.get("event") == "admin_audit"
        ]
        assert len(reject_audits) == 1
        reject_audit = reject_audits[0]
        assert reject_audit["entity"] == "agent_profile"
        assert reject_audit["entity_id"] == target_agent_id
        assert isinstance(reject_audit["before"], dict)
        assert reject_audit["before"]["verified_at"] is not None
        assert reject_audit["after"] == {"verified_at": None}
        assert reject_audit["note"] == "REN expired"

        engine, session_maker = create_engine_and_sessionmaker(base_settings.database_url)
        try:
            async with session_maker() as session:
                target_profile = await session.scalar(
                    select(AgentProfile).where(AgentProfile.user_id == target_agent_id)
                )
                assert target_profile is not None
                assert target_profile.verified_at is None
                properties = (
                    await session.scalars(
                        select(Property).where(Property.agent_id == target_agent_id)
                    )
                ).all()
                assert properties and all(not item.verified for item in properties)
        finally:
            await engine.dispose()


async def test_admin_listings_filter_moderate_and_404(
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

    admin_token = _sign_token(private_key, sub="seed_admin_01")
    agent_token = _sign_token(private_key, sub="seed_agent_01")
    student_token = _sign_token(private_key, sub="seed_student_01")

    async with app.router.lifespan_context(app), AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        unauth_res = await client.get("/api/v1/admin/listings")
        assert unauth_res.status_code == 401
        _assert_error_envelope(
            unauth_res.json(),
            "UNAUTHORIZED",
            unauth_res.headers.get("x-trace-id"),
        )

        for token in (agent_token, student_token):
            forbidden_list = await client.get(
                "/api/v1/admin/listings",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert forbidden_list.status_code == 403
            forbidden_patch = await client.patch(
                f"/api/v1/admin/listings/{uuid7()}",
                headers={"Authorization": f"Bearer {token}"},
                json={"status": "paused"},
            )
            assert forbidden_patch.status_code == 403

        all_listings: list[dict[str, object]] = []
        cursor: str | None = None
        while True:
            params: dict[str, str | int] = {"limit": 12}
            if cursor is not None:
                params["cursor"] = cursor
            res = await client.get(
                "/api/v1/admin/listings",
                params=params,
                headers={"Authorization": f"Bearer {admin_token}"},
            )
            assert res.status_code == 200
            body = res.json()
            assert set(body.keys()) == {"data", "next_cursor"}
            all_listings.extend(body["data"])
            cursor = body["next_cursor"]
            if cursor is None:
                break

        assert len(all_listings) == 30
        for item in all_listings:
            assert set(item.keys()) == {"id", "title", "area", "status", "rent_sen", "agent_id"}

        draft_res = await client.get(
            "/api/v1/admin/listings",
            params={"status": "draft", "limit": 50},
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert draft_res.status_code == 200
        draft_data = draft_res.json()["data"]
        assert len(draft_data) == 12
        assert all(item["status"] == "draft" for item in draft_data)

        unauth_patch_verif = await client.patch(
            f"/api/v1/admin/verifications/{uuid7()}",
            json={"approved": True},
        )
        assert unauth_patch_verif.status_code == 401
        unauth_patch_listing = await client.patch(
            f"/api/v1/admin/listings/{uuid7()}",
            json={"status": "paused"},
        )
        assert unauth_patch_listing.status_code == 401

        bad_cursor_res = await client.get(
            "/api/v1/admin/listings",
            headers={"Authorization": f"Bearer {admin_token}"},
            params={"cursor": "bad-cursor"},
        )
        assert bad_cursor_res.status_code == 422

        bad_status_res = await client.patch(
            f"/api/v1/admin/listings/{uuid7()}",
            headers={"Authorization": f"Bearer {admin_token}"},
            json={"status": "draft"},
        )
        assert bad_status_res.status_code == 422

        missing_res = await client.patch(
            f"/api/v1/admin/listings/{uuid7()}",
            headers={"Authorization": f"Bearer {admin_token}"},
            json={"status": "paused"},
        )
        assert missing_res.status_code == 404
        _assert_error_envelope(
            missing_res.json(),
            "NOT_FOUND",
            missing_res.headers.get("x-trace-id"),
        )

        published_item = next(item for item in all_listings if item["status"] == "published")
        target_unit_id = str(published_item["id"])

        with structlog.testing.capture_logs() as mod_logs:
            mod_res = await client.patch(
                f"/api/v1/admin/listings/{target_unit_id}",
                headers={"Authorization": f"Bearer {admin_token}"},
                json={"status": "paused", "note": "Incomplete photos"},
            )

        assert mod_res.status_code == 200
        mod_body = mod_res.json()
        assert mod_body["id"] == target_unit_id
        assert mod_body["status"] == "paused"

        audits = [entry for entry in mod_logs if entry.get("event") == "admin_audit"]
        assert len(audits) == 1
        audit = audits[0]
        assert audit["entity"] == "unit"
        assert audit["entity_id"] == target_unit_id
        assert audit["before"] == {"status": "published"}
        assert audit["after"] == {"status": "paused"}
        assert audit["note"] == "Incomplete photos"

        engine, session_maker = create_engine_and_sessionmaker(base_settings.database_url)
        try:
            async with session_maker() as session:
                admin_user = await session.scalar(
                    select(User).where(User.clerk_user_id == "seed_admin_01")
                )
                assert admin_user is not None
                assert audit["actor_id"] == str(admin_user.id)
                unit = await session.scalar(select(Unit).where(Unit.id == target_unit_id))
                assert unit is not None
                assert unit.status == "paused"
        finally:
            await engine.dispose()

        republish_res = await client.patch(
            f"/api/v1/admin/listings/{target_unit_id}",
            headers={"Authorization": f"Bearer {admin_token}"},
            json={"status": "published", "note": "Photos verified"},
        )
        assert republish_res.status_code == 200
        assert republish_res.json()["status"] == "published"

        archive_res = await client.patch(
            f"/api/v1/admin/listings/{target_unit_id}",
            headers={"Authorization": f"Bearer {admin_token}"},
            json={"status": "archived", "note": "Withdrawn"},
        )
        assert archive_res.status_code == 200
        assert archive_res.json()["status"] == "archived"

        engine, session_maker = create_engine_and_sessionmaker(base_settings.database_url)
        try:
            async with session_maker() as session, session.begin():
                no_photo_unit = Unit(
                    id=uuid7(),
                    property_id=unit.property_id,
                    title="No Photos Unit",
                    rent_sen=65000,
                    deposit_months=2,
                    available_from=unit.available_from,
                    min_lease_months=6,
                    gender_policy="mixed",
                    status="draft",
                )
                session.add(no_photo_unit)
                no_photo_id = str(no_photo_unit.id)
        finally:
            await engine.dispose()

        invalid_pub_res = await client.patch(
            f"/api/v1/admin/listings/{no_photo_id}",
            headers={"Authorization": f"Bearer {admin_token}"},
            json={"status": "published"},
        )
        assert invalid_pub_res.status_code == 422


async def test_billing_plan_counts_published_units_and_enforces_agent_role(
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
        free_listing_limit=7,
    )
    app = create_app(settings=settings)

    agent_token = _sign_token(private_key, sub="seed_agent_01")
    student_token = _sign_token(private_key, sub="seed_student_01")
    admin_token = _sign_token(private_key, sub="seed_admin_01")

    async with app.router.lifespan_context(app), AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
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
            _assert_error_envelope(
                forbidden_res.json(),
                "FORBIDDEN",
                forbidden_res.headers.get("x-trace-id"),
            )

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
