import json
from datetime import UTC, datetime, timedelta
from typing import Annotated

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import APIRouter, Depends
from httpx import ASGITransport, AsyncClient
from jwt import PyJWKClientConnectionError
from jwt.algorithms import RSAAlgorithm
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.features.auth import clear_jwks_cache, get_current_user, require_role
from app.main import create_app
from app.shared import (
    AgentProfile,
    Settings,
    User,
    create_engine_and_sessionmaker,
    get_db,
    new_id,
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
    sub: str | None = "seed_student_01",
    iss: str = "https://clerk.test",
    aud: str | None = None,
    exp_offset_seconds: int = 300,
    email: str | None = None,
    public_metadata: object | None = None,
) -> str:
    now = datetime.now(tz=UTC)
    payload: dict[str, object] = {
        "iss": iss,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(seconds=exp_offset_seconds)).timestamp()),
    }
    if sub is not None:
        payload["sub"] = sub
    if aud is not None:
        payload["aud"] = aud
    if email is not None:
        payload["email"] = email
    if public_metadata is not None:
        payload["public_metadata"] = public_metadata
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


async def _reset_and_seed_auth_users(database_url: str) -> None:
    engine, session_maker = create_engine_and_sessionmaker(database_url)
    try:
        async with session_maker() as session, session.begin():
            await session.execute(text("TRUNCATE TABLE users CASCADE"))
            session.add_all(
                [
                    User(
                        id=new_id("usr"),
                        clerk_user_id="seed_student_01",
                        role="student",
                        email="student01@student.demo",
                        status="active",
                    ),
                    User(
                        id=new_id("usr"),
                        clerk_user_id="seed_agent_01",
                        role="agent",
                        email="agent01@agent.demo",
                        status="active",
                    ),
                    User(
                        id=new_id("usr"),
                        clerk_user_id="seed_admin_01",
                        role="admin",
                        email="admin01@rentaja.demo",
                        status="active",
                    ),
                ]
            )
    finally:
        await engine.dispose()


async def test_auth_me_jwks_validation_upsert_and_role_guards(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_jwks_cache()
    base_settings = Settings()
    await _reset_and_seed_auth_users(base_settings.database_url)

    private_key, jwks_payload = _generate_rsa_jwk_pair()
    other_private_key, _ = _generate_rsa_jwk_pair()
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
    probe_router = APIRouter()

    @probe_router.get("/probe-student")
    async def probe_student(
        user: Annotated[User, Depends(require_role("student"))],
    ) -> dict[str, str]:
        return {"role": user.role}

    @probe_router.get("/probe-agent")
    async def probe_agent(
        user: Annotated[User, Depends(require_role("agent"))],
    ) -> dict[str, str]:
        return {"role": user.role}

    @probe_router.get("/probe-admin")
    async def probe_admin(
        user: Annotated[User, Depends(require_role("admin"))],
    ) -> dict[str, str]:
        return {"role": user.role}

    @probe_router.get("/probe-staff")
    async def probe_staff(
        user: Annotated[User, Depends(require_role("agent", "admin"))],
    ) -> dict[str, str]:
        return {"role": user.role}

    @probe_router.post("/probe-tx")
    async def probe_tx(
        user: Annotated[User, Depends(get_current_user)],
        db: Annotated[AsyncSession, Depends(get_db)],
    ) -> dict[str, object]:
        had_tx_before = db.in_transaction()
        async with db.begin():
            row = await db.scalar(select(User).where(User.id == user.id))
            assert row is not None
        return {"had_tx_before": had_tx_before, "user_id": user.id}

    app.include_router(probe_router, prefix="/api/v1")

    student_token = _sign_token(private_key, sub="seed_student_01", aud="rentaja-web")
    agent_token = _sign_token(private_key, sub="seed_agent_01")
    admin_token = _sign_token(private_key, sub="seed_admin_01")
    new_agent_token = _sign_token(
        private_key,
        sub="clerk_new_agent_99",
        email="newagent@agent.demo",
        public_metadata={"role": "agent"},
    )
    new_default_token = _sign_token(
        private_key,
        sub="clerk_new_default_100",
        public_metadata={"role": "superowner"},
    )
    email_sync_token = _sign_token(
        private_key,
        sub="clerk_new_default_100",
        email="synced@student.demo",
    )
    expired_token = _sign_token(private_key, exp_offset_seconds=-30)
    wrong_iss_token = _sign_token(private_key, iss="https://evil.test")
    wrong_sig_token = _sign_token(other_private_key)
    missing_sub_token = _sign_token(private_key, sub=None)

    async with (
        app.router.lifespan_context(app),
        AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client,
    ):
        missing_res = await client.get("/api/v1/me")
        assert missing_res.status_code == 401
        _assert_error_envelope(
            missing_res.json(),
            "UNAUTHORIZED",
            missing_res.headers.get("x-trace-id"),
        )

        malformed_res = await client.get(
            "/api/v1/me",
            headers={"Authorization": "Token abc"},
        )
        assert malformed_res.status_code == 401
        _assert_error_envelope(
            malformed_res.json(),
            "UNAUTHORIZED",
            malformed_res.headers.get("x-trace-id"),
        )

        for bad_token in (expired_token, wrong_iss_token, wrong_sig_token, missing_sub_token):
            bad_res = await client.get(
                "/api/v1/me",
                headers={"Authorization": f"Bearer {bad_token}"},
            )
            assert bad_res.status_code == 401
            _assert_error_envelope(
                bad_res.json(),
                "UNAUTHORIZED",
                bad_res.headers.get("x-trace-id"),
            )

        me_student = await client.get(
            "/api/v1/me",
            headers={"Authorization": f"Bearer {student_token}"},
        )
        assert me_student.status_code == 200
        student_body = me_student.json()
        assert student_body["id"].startswith("usr_")
        assert student_body["role"] == "student"
        assert student_body["email"] == "student01@student.demo"
        assert student_body["status"] == "active"

        upsert_agent = await client.get(
            "/api/v1/me",
            headers={"Authorization": f"Bearer {new_agent_token}"},
        )
        assert upsert_agent.status_code == 200
        assert upsert_agent.json()["role"] == "agent"
        assert upsert_agent.json()["email"] == "newagent@agent.demo"

        upsert_default = await client.get(
            "/api/v1/me",
            headers={"Authorization": f"Bearer {new_default_token}"},
        )
        assert upsert_default.status_code == 200
        assert upsert_default.json()["role"] == "student"
        assert upsert_default.json()["email"] == "clerk_new_default_100@users.clerk.local"

        synced_default = await client.get(
            "/api/v1/me",
            headers={"Authorization": f"Bearer {email_sync_token}"},
        )
        assert synced_default.status_code == 200
        assert synced_default.json()["email"] == "synced@student.demo"

        assert (
            await client.get(
                "/api/v1/probe-student",
                headers={"Authorization": f"Bearer {student_token}"},
            )
        ).status_code == 200
        forbidden_agent = await client.get(
            "/api/v1/probe-agent",
            headers={"Authorization": f"Bearer {student_token}"},
        )
        assert forbidden_agent.status_code == 403
        _assert_error_envelope(
            forbidden_agent.json(),
            "FORBIDDEN",
            forbidden_agent.headers.get("x-trace-id"),
        )
        assert (
            await client.get(
                "/api/v1/probe-staff",
                headers={"Authorization": f"Bearer {agent_token}"},
            )
        ).status_code == 200
        assert (
            await client.get(
                "/api/v1/probe-admin",
                headers={"Authorization": f"Bearer {admin_token}"},
            )
        ).status_code == 200
        assert (
            await client.get(
                "/api/v1/probe-admin",
                headers={"Authorization": f"Bearer {agent_token}"},
            )
        ).status_code == 403

        tx_res = await client.post(
            "/api/v1/probe-tx",
            headers={"Authorization": f"Bearer {agent_token}"},
        )
        assert tx_res.status_code == 200
        assert tx_res.json()["had_tx_before"] is False


async def test_auth_audience_validation_and_jwks_outage_503(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_jwks_cache()
    base_settings = Settings()
    await _reset_and_seed_auth_users(base_settings.database_url)

    private_key, jwks_payload = _generate_rsa_jwk_pair()
    monkeypatch.setattr(
        "jwt.jwks_client.PyJWKClient.fetch_data",
        lambda self: jwks_payload,
    )

    aud_settings = Settings(
        database_url=base_settings.database_url,
        clerk_jwks_url="https://clerk.test/.well-known/jwks.json",
        clerk_issuer="https://clerk.test",
        clerk_audience="rentaja-api",
    )
    app = create_app(settings=aud_settings)
    valid_aud_token = _sign_token(private_key, sub="seed_student_01", aud="rentaja-api")
    wrong_aud_token = _sign_token(private_key, sub="seed_student_01", aud="other-app")

    async with (
        app.router.lifespan_context(app),
        AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client,
    ):
        ok_res = await client.get(
            "/api/v1/me",
            headers={"Authorization": f"Bearer {valid_aud_token}"},
        )
        assert ok_res.status_code == 200

        bad_aud_res = await client.get(
            "/api/v1/me",
            headers={"Authorization": f"Bearer {wrong_aud_token}"},
        )
        assert bad_aud_res.status_code == 401

        clear_jwks_cache()

        def raise_conn_error(self: object) -> dict[str, object]:
            raise PyJWKClientConnectionError("JWKS endpoint unreachable")

        monkeypatch.setattr("jwt.jwks_client.PyJWKClient.fetch_data", raise_conn_error)
        outage_res = await client.get(
            "/api/v1/me",
            headers={"Authorization": f"Bearer {valid_aud_token}"},
        )
        assert outage_res.status_code == 503
        _assert_error_envelope(
            outage_res.json(),
            "AUTH_UNAVAILABLE",
            outage_res.headers.get("x-trace-id"),
        )


async def test_auth_fails_closed_when_jwks_not_configured() -> None:
    clear_jwks_cache()
    base_settings = Settings()
    private_key, _ = _generate_rsa_jwk_pair()
    token = _sign_token(private_key, sub="seed_student_01")
    unconfigured_settings = Settings(
        database_url=base_settings.database_url,
        clerk_jwks_url="",
        clerk_issuer="",
    )
    app = create_app(settings=unconfigured_settings)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client,
    ):
        res = await client.get(
            "/api/v1/me",
            headers={"Authorization": f"Bearer {token}"},
        )
    assert res.status_code == 401
    _assert_error_envelope(res.json(), "UNAUTHORIZED", res.headers.get("x-trace-id"))


async def test_suspended_user_receives_403(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_jwks_cache()
    base_settings = Settings()
    await _reset_and_seed_auth_users(base_settings.database_url)

    private_key, jwks_payload = _generate_rsa_jwk_pair()
    monkeypatch.setattr(
        "jwt.jwks_client.PyJWKClient.fetch_data",
        lambda self: jwks_payload,
    )

    engine, session_maker = create_engine_and_sessionmaker(base_settings.database_url)
    try:
        async with session_maker() as session, session.begin():
            user = await session.scalar(
                select(User).where(User.clerk_user_id == "seed_student_01")
            )
            assert user is not None
            user.status = "suspended"
    finally:
        await engine.dispose()

    settings = Settings(
        database_url=base_settings.database_url,
        clerk_jwks_url="https://clerk.test/.well-known/jwks.json",
        clerk_issuer="https://clerk.test",
    )
    app = create_app(settings=settings)
    suspended_token = _sign_token(private_key, sub="seed_student_01")

    async with (
        app.router.lifespan_context(app),
        AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client,
    ):
        res = await client.get(
            "/api/v1/me",
            headers={"Authorization": f"Bearer {suspended_token}"},
        )
    assert res.status_code == 403
    _assert_error_envelope(res.json(), "FORBIDDEN", res.headers.get("x-trace-id"))


async def test_suspended_placeholder_user_with_colliding_email_still_gets_403(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_jwks_cache()
    base_settings = Settings()
    await _reset_and_seed_auth_users(base_settings.database_url)

    private_key, jwks_payload = _generate_rsa_jwk_pair()
    monkeypatch.setattr(
        "jwt.jwks_client.PyJWKClient.fetch_data",
        lambda self: jwks_payload,
    )

    engine, session_maker = create_engine_and_sessionmaker(base_settings.database_url)
    try:
        async with session_maker() as session, session.begin():
            session.add(
                User(
                    id=new_id("usr"),
                    clerk_user_id="clerk_suspended_placeholder",
                    role="student",
                    email="clerk_suspended_placeholder@users.clerk.local",
                    status="suspended",
                )
            )
    finally:
        await engine.dispose()

    settings = Settings(
        database_url=base_settings.database_url,
        clerk_jwks_url="https://clerk.test/.well-known/jwks.json",
        clerk_issuer="https://clerk.test",
    )
    app = create_app(settings=settings)
    token = _sign_token(
        private_key,
        sub="clerk_suspended_placeholder",
        email="student01@student.demo",
    )

    async with (
        app.router.lifespan_context(app),
        AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client,
    ):
        res = await client.get(
            "/api/v1/me",
            headers={"Authorization": f"Bearer {token}"},
        )
    assert res.status_code == 403
    _assert_error_envelope(res.json(), "FORBIDDEN", res.headers.get("x-trace-id"))


async def test_active_email_collision_returns_409_and_oversized_sub_returns_401(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_jwks_cache()
    base_settings = Settings()
    await _reset_and_seed_auth_users(base_settings.database_url)

    private_key, jwks_payload = _generate_rsa_jwk_pair()
    monkeypatch.setattr(
        "jwt.jwks_client.PyJWKClient.fetch_data",
        lambda self: jwks_payload,
    )

    engine, session_maker = create_engine_and_sessionmaker(base_settings.database_url)
    try:
        async with session_maker() as session, session.begin():
            session.add(
                User(
                    id=new_id("usr"),
                    clerk_user_id="clerk_active_placeholder",
                    role="student",
                    email="clerk_active_placeholder@users.clerk.local",
                    status="active",
                )
            )
    finally:
        await engine.dispose()

    settings = Settings(
        database_url=base_settings.database_url,
        clerk_jwks_url="https://clerk.test/.well-known/jwks.json",
        clerk_issuer="https://clerk.test",
    )
    app = create_app(settings=settings)
    # Token for user deleted and recreated in Clerk - should update clerk_user_id
    recreated_user_token = _sign_token(
        private_key,
        sub="clerk_brand_new_999",
        email="student01@student.demo",
    )
    sync_collision_token = _sign_token(
        private_key,
        sub="clerk_active_placeholder",
        email="student01@student.demo",
    )
    oversized_sub_token = _sign_token(private_key, sub="x" * 129)
    oversized_email_token = _sign_token(
        private_key,
        sub="clerk_long_email_01",
        email=f"{'a' * 250}@example.com",
    )

    async with (
        app.router.lifespan_context(app),
        AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client,
    ):
        # User deleted from Clerk and recreated - should update existing DB record
        recreated_res = await client.get(
            "/api/v1/me",
            headers={"Authorization": f"Bearer {recreated_user_token}"},
        )
        assert recreated_res.status_code == 200
        recreated_data = recreated_res.json()
        assert recreated_data["email"] == "student01@student.demo"
        # Verify the clerk_user_id was updated to the new one
        engine_check, session_maker_check = create_engine_and_sessionmaker(
            base_settings.database_url
        )
        try:
            async with session_maker_check() as session:
                updated_user = await session.scalar(
                    select(User).where(User.email == "student01@student.demo")
                )
                assert updated_user is not None
                assert updated_user.clerk_user_id == "clerk_brand_new_999"
        finally:
            await engine_check.dispose()

        # Placeholder user trying to sync to already-used email should still fail
        sync_conflict = await client.get(
            "/api/v1/me",
            headers={"Authorization": f"Bearer {sync_collision_token}"},
        )
        assert sync_conflict.status_code == 409
        _assert_error_envelope(
            sync_conflict.json(),
            "CONFLICT",
            sync_conflict.headers.get("x-trace-id"),
        )

        oversized_res = await client.get(
            "/api/v1/me",
            headers={"Authorization": f"Bearer {oversized_sub_token}"},
        )
        assert oversized_res.status_code == 401
        _assert_error_envelope(
            oversized_res.json(),
            "UNAUTHORIZED",
            oversized_res.headers.get("x-trace-id"),
        )

        oversized_email_res = await client.get(
            "/api/v1/me",
            headers={"Authorization": f"Bearer {oversized_email_token}"},
        )
        assert oversized_email_res.status_code == 401
        _assert_error_envelope(
            oversized_email_res.json(),
            "UNAUTHORIZED",
            oversized_email_res.headers.get("x-trace-id"),
        )


async def test_deleted_agent_recreation_preserves_role_update(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test that when an agent is deleted from Clerk and recreated, the role is updated."""
    clear_jwks_cache()
    base_settings = Settings()
    await _reset_and_seed_auth_users(base_settings.database_url)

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

    # Token for agent deleted and recreated in Clerk
    recreated_agent_token = _sign_token(
        private_key,
        sub="clerk_new_agent_id_999",
        email="agent01@agent.demo",
        public_metadata={"role": "agent"},
    )

    async with (
        app.router.lifespan_context(app),
        AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client,
    ):
        # Agent deleted from Clerk and recreated - should update existing DB record
        recreated_res = await client.get(
            "/api/v1/me",
            headers={"Authorization": f"Bearer {recreated_agent_token}"},
        )
        assert recreated_res.status_code == 200
        recreated_data = recreated_res.json()
        assert recreated_data["email"] == "agent01@agent.demo"
        assert recreated_data["role"] == "agent"

        # Verify the clerk_user_id was updated to the new one
        engine_check, session_maker_check = create_engine_and_sessionmaker(
            base_settings.database_url
        )
        try:
            async with session_maker_check() as session:
                updated_user = await session.scalar(
                    select(User).where(User.email == "agent01@agent.demo")
                )
                assert updated_user is not None
                assert updated_user.clerk_user_id == "clerk_new_agent_id_999"
                assert updated_user.role == "agent"
        finally:
            await engine_check.dispose()


async def test_placeholder_sync_collision_after_recreation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test that a placeholder user cannot sync to an email updated by a recreated user."""
    clear_jwks_cache()
    base_settings = Settings()
    await _reset_and_seed_auth_users(base_settings.database_url)

    private_key, jwks_payload = _generate_rsa_jwk_pair()
    monkeypatch.setattr(
        "jwt.jwks_client.PyJWKClient.fetch_data",
        lambda self: jwks_payload,
    )

    # Create a placeholder user and a user that will be "deleted and recreated"
    engine, session_maker = create_engine_and_sessionmaker(base_settings.database_url)
    try:
        async with session_maker() as session, session.begin():
            session.add(
                User(
                    id=new_id("usr"),
                    clerk_user_id="clerk_placeholder_sync_test",
                    role="student",
                    email="clerk_placeholder_sync_test@users.clerk.local",
                    status="active",
                )
            )
    finally:
        await engine.dispose()

    settings = Settings(
        database_url=base_settings.database_url,
        clerk_jwks_url="https://clerk.test/.well-known/jwks.json",
        clerk_issuer="https://clerk.test",
    )
    app = create_app(settings=settings)

    # First, recreate a deleted user with admin01@rentaja.demo
    recreated_user_token = _sign_token(
        private_key,
        sub="clerk_new_admin_recreated",
        email="admin01@rentaja.demo",
    )

    # Then try to sync placeholder to the same email
    placeholder_sync_token = _sign_token(
        private_key,
        sub="clerk_placeholder_sync_test",
        email="admin01@rentaja.demo",
    )

    async with (
        app.router.lifespan_context(app),
        AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client,
    ):
        # First request: recreate the admin user
        recreated_res = await client.get(
            "/api/v1/me",
            headers={"Authorization": f"Bearer {recreated_user_token}"},
        )
        assert recreated_res.status_code == 200
        assert recreated_res.json()["email"] == "admin01@rentaja.demo"

        # Second request: try to sync placeholder to the same email (should fail)
        sync_res = await client.get(
            "/api/v1/me",
            headers={"Authorization": f"Bearer {placeholder_sync_token}"},
        )
        assert sync_res.status_code == 409
        _assert_error_envelope(
            sync_res.json(),
            "CONFLICT",
            sync_res.headers.get("x-trace-id"),
        )


async def test_onboarding_role_selection_and_admin_claim_sync(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_jwks_cache()
    base_settings = Settings()
    await _reset_and_seed_auth_users(base_settings.database_url)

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

    student_token = _sign_token(
        private_key,
        sub="clerk_onboarding_student",
        email="onboarding.user@rentaja.demo",
    )
    promoted_admin_token = _sign_token(
        private_key,
        sub="clerk_onboarding_student",
        email="onboarding.user@rentaja.demo",
        public_metadata={"role": "admin"},
    )

    async with (
        app.router.lifespan_context(app),
        AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client,
    ):
        unauth_res = await client.post("/api/v1/me/role", json={"role": "agent"})
        assert unauth_res.status_code == 401
        _assert_error_envelope(
            unauth_res.json(),
            "UNAUTHORIZED",
            unauth_res.headers.get("x-trace-id"),
        )

        forbidden_role_res = await client.post(
            "/api/v1/me/role",
            headers={"Authorization": f"Bearer {student_token}"},
            json={"role": "admin"},
        )
        assert forbidden_role_res.status_code == 422
        _assert_error_envelope(
            forbidden_role_res.json(),
            "VALIDATION_ERROR",
            forbidden_role_res.headers.get("x-trace-id"),
        )

        agent_res = await client.post(
            "/api/v1/me/role",
            headers={"Authorization": f"Bearer {student_token}"},
            json={"role": "agent"},
        )
        assert agent_res.status_code == 200
        agent_body = agent_res.json()
        assert agent_body["id"].startswith("usr_")
        assert agent_body["email"] == "onboarding.user@rentaja.demo"
        assert agent_body["status"] == "active"
        assert agent_body["role"] == "agent"
        assert agent_body["role_locked"] is True

        engine_check, session_maker_check = create_engine_and_sessionmaker(
            base_settings.database_url
        )
        try:
            async with session_maker_check() as session:
                created_profile = await session.scalar(
                    select(AgentProfile).where(AgentProfile.user_id == agent_body["id"])
                )
                assert created_profile is not None
        finally:
            await engine_check.dispose()

        idempotent_agent_res = await client.post(
            "/api/v1/me/role",
            headers={"Authorization": f"Bearer {student_token}"},
            json={"role": "agent"},
        )
        assert idempotent_agent_res.status_code == 200
        assert idempotent_agent_res.json()["role"] == "agent"

        switch_back_res = await client.post(
            "/api/v1/me/role",
            headers={"Authorization": f"Bearer {student_token}"},
            json={"role": "student"},
        )
        assert switch_back_res.status_code == 403
        _assert_error_envelope(
            switch_back_res.json(),
            "FORBIDDEN",
            switch_back_res.headers.get("x-trace-id"),
        )

        fresh_student_token = _sign_token(
            private_key,
            sub="clerk_locked_student",
            email="locked.student@rentaja.demo",
        )
        choose_student_res = await client.post(
            "/api/v1/me/role",
            headers={"Authorization": f"Bearer {fresh_student_token}"},
            json={"role": "student"},
        )
        assert choose_student_res.status_code == 200
        assert choose_student_res.json()["role"] == "student"
        assert choose_student_res.json()["role_locked"] is True

        escalate_res = await client.post(
            "/api/v1/me/role",
            headers={"Authorization": f"Bearer {fresh_student_token}"},
            json={"role": "agent"},
        )
        assert escalate_res.status_code == 403
        _assert_error_envelope(
            escalate_res.json(),
            "FORBIDDEN",
            escalate_res.headers.get("x-trace-id"),
        )

        admin_me_res = await client.get(
            "/api/v1/me",
            headers={"Authorization": f"Bearer {promoted_admin_token}"},
        )
        assert admin_me_res.status_code == 200
        assert admin_me_res.json()["role"] == "admin"

        persisted_me_res = await client.get(
            "/api/v1/me",
            headers={"Authorization": f"Bearer {student_token}"},
        )
        assert persisted_me_res.status_code == 200
        assert persisted_me_res.json()["role"] == "admin"

        engine_admin, session_maker_admin = create_engine_and_sessionmaker(
            base_settings.database_url
        )
        try:
            async with session_maker_admin() as session:
                admin_row = await session.scalar(
                    select(User).where(User.id == agent_body["id"])
                )
                assert admin_row is not None
                assert admin_row.role == "admin"
        finally:
            await engine_admin.dispose()

        admin_downgrade_res = await client.post(
            "/api/v1/me/role",
            headers={"Authorization": f"Bearer {student_token}"},
            json={"role": "student"},
        )
        assert admin_downgrade_res.status_code == 403
        _assert_error_envelope(
            admin_downgrade_res.json(),
            "FORBIDDEN",
            admin_downgrade_res.headers.get("x-trace-id"),
        )


async def test_email_collision_blocks_suspended_and_preserves_role(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_jwks_cache()
    base_settings = Settings()
    await _reset_and_seed_auth_users(base_settings.database_url)

    private_key, jwks_payload = _generate_rsa_jwk_pair()
    monkeypatch.setattr(
        "jwt.jwks_client.PyJWKClient.fetch_data",
        lambda self: jwks_payload,
    )

    engine, session_maker = create_engine_and_sessionmaker(base_settings.database_url)
    try:
        async with session_maker() as session, session.begin():
            student = await session.scalar(
                select(User).where(User.email == "student01@student.demo")
            )
            assert student is not None
            student.status = "suspended"
    finally:
        await engine.dispose()

    settings = Settings(
        database_url=base_settings.database_url,
        clerk_jwks_url="https://clerk.test/.well-known/jwks.json",
        clerk_issuer="https://clerk.test",
    )
    app = create_app(settings=settings)

    recreated_suspended_token = _sign_token(
        private_key,
        sub="clerk_recreated_suspended",
        email="student01@student.demo",
    )
    recreated_agent_default_role_token = _sign_token(
        private_key,
        sub="clerk_recreated_agent_no_meta",
        email="agent01@agent.demo",
    )

    async with (
        app.router.lifespan_context(app),
        AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client,
    ):
        suspended_res = await client.get(
            "/api/v1/me",
            headers={"Authorization": f"Bearer {recreated_suspended_token}"},
        )
        assert suspended_res.status_code == 403
        _assert_error_envelope(
            suspended_res.json(),
            "FORBIDDEN",
            suspended_res.headers.get("x-trace-id"),
        )

        agent_res = await client.get(
            "/api/v1/me",
            headers={"Authorization": f"Bearer {recreated_agent_default_role_token}"},
        )
        assert agent_res.status_code == 200
        assert agent_res.json()["role"] == "agent"

    engine_check, session_maker_check = create_engine_and_sessionmaker(
        base_settings.database_url
    )
    try:
        async with session_maker_check() as session:
            suspended_row = await session.scalar(
                select(User).where(User.email == "student01@student.demo")
            )
            assert suspended_row is not None
            assert suspended_row.status == "suspended"
            assert suspended_row.clerk_user_id == "seed_student_01"

            agent_row = await session.scalar(
                select(User).where(User.email == "agent01@agent.demo")
            )
            assert agent_row is not None
            assert agent_row.role == "agent"
            assert agent_row.clerk_user_id == "clerk_recreated_agent_no_meta"
    finally:
        await engine_check.dispose()
