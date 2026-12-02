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
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.features.auth import clear_jwks_cache, get_current_user, require_role
from app.main import create_app
from app.seed import seed_database
from app.shared import Settings, User, get_db, uuid7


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


async def test_auth_me_jwks_validation_upsert_and_role_guards(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_jwks_cache()
    base_settings = Settings()
    await seed_database(base_settings.database_url, reset=True)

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
        return {"had_tx_before": had_tx_before, "user_id": str(user.id)}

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
    new_admin_token = _sign_token(
        private_key,
        sub="clerk_new_admin_99",
        public_metadata={"role": "admin"},
    )
    bad_meta_token = _sign_token(
        private_key,
        sub="clerk_bad_meta_99",
        public_metadata="malformed",
    )
    expired_token = _sign_token(private_key, sub="seed_student_01", exp_offset_seconds=-60)
    wrong_issuer_token = _sign_token(
        private_key,
        sub="seed_student_01",
        iss="https://evil.example.com",
    )
    wrong_sig_token = _sign_token(other_private_key, sub="seed_student_01")
    missing_sub_token = _sign_token(private_key, sub=None)
    hs256_token = jwt.encode(
        {
            "sub": "seed_student_01",
            "iss": "https://clerk.test",
            "exp": int((datetime.now(tz=UTC) + timedelta(minutes=5)).timestamp()),
        },
        "test-hs256-secret-key-32-bytes!!",
        algorithm="HS256",
    )

    async with app.router.lifespan_context(app), AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        for bad_headers in (
            {},
            {"Cookie": f"__session={student_token}"},
            {"Authorization": f"Basic {student_token}"},
            {"Authorization": "Bearer   "},
            {"Authorization": f"Bearer {expired_token}"},
            {"Authorization": f"Bearer {wrong_issuer_token}"},
            {"Authorization": f"Bearer {wrong_sig_token}"},
            {"Authorization": f"Bearer {missing_sub_token}"},
            {"Authorization": f"Bearer {hs256_token}"},
            {"Authorization": "Bearer not.a.jwt"},
        ):
            res = await client.get("/api/v1/me", headers=bad_headers)
            assert res.status_code == 401
            _assert_error_envelope(res.json(), "UNAUTHORIZED", res.headers.get("x-trace-id"))

        ok_existing = await client.get(
            "/api/v1/me",
            headers={"Authorization": f"Bearer {student_token}"},
        )
        ok_agent_upsert = await client.get(
            "/api/v1/me",
            headers={"Authorization": f"Bearer {new_agent_token}"},
        )
        ok_admin_upsert = await client.get(
            "/api/v1/me",
            headers={"Authorization": f"Bearer {new_admin_token}"},
        )
        ok_bad_meta = await client.get(
            "/api/v1/me",
            headers={"Authorization": f"Bearer {bad_meta_token}"},
        )
        dup_token = _sign_token(
            private_key,
            sub="clerk_dup_email",
            email="aina@student.demo",
        )
        email_collision = await client.get(
            "/api/v1/me",
            headers={"Authorization": f"Bearer {dup_token}"},
        )
        sync_email_token = _sign_token(
            private_key,
            sub="clerk_bad_meta_99",
            email="synced@student.demo",
        )
        ok_synced = await client.get(
            "/api/v1/me",
            headers={"Authorization": f"Bearer {sync_email_token}"},
        )

        wrong_role = await client.get(
            "/api/v1/probe-agent",
            headers={"Authorization": f"Bearer {student_token}"},
        )
        ok_student = await client.get(
            "/api/v1/probe-student",
            headers={"Authorization": f"Bearer {student_token}"},
        )
        ok_agent = await client.get(
            "/api/v1/probe-agent",
            headers={"Authorization": f"Bearer {agent_token}"},
        )
        ok_admin = await client.get(
            "/api/v1/probe-admin",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        ok_staff = await client.get(
            "/api/v1/probe-staff",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        tx_existing = await client.post(
            "/api/v1/probe-tx",
            headers={"Authorization": f"Bearer {student_token}"},
        )
        tx_new = await client.post(
            "/api/v1/probe-tx",
            headers={
                "Authorization": f"Bearer {_sign_token(private_key, sub='clerk_tx_new_01')}"
            },
        )

    assert ok_existing.status_code == 200
    assert set(ok_existing.json().keys()) == {"id", "role", "email", "status"}
    assert ok_existing.json()["email"] == "aina@student.demo"
    assert ok_existing.json()["role"] == "student"
    assert ok_existing.json()["status"] == "active"

    assert ok_agent_upsert.status_code == 200
    assert ok_agent_upsert.json()["role"] == "agent"
    assert ok_admin_upsert.status_code == 200
    assert ok_admin_upsert.json()["role"] == "admin"
    assert ok_admin_upsert.json()["email"] == "clerk_new_admin_99@users.clerk.local"
    assert ok_bad_meta.status_code == 200
    assert ok_bad_meta.json()["role"] == "student"

    assert email_collision.status_code == 409
    _assert_error_envelope(
        email_collision.json(),
        "CONFLICT",
        email_collision.headers.get("x-trace-id"),
    )
    assert ok_synced.status_code == 200
    assert ok_synced.json()["email"] == "synced@student.demo"

    assert wrong_role.status_code == 403
    _assert_error_envelope(wrong_role.json(), "FORBIDDEN", wrong_role.headers.get("x-trace-id"))
    assert ok_student.status_code == 200 and ok_student.json() == {"role": "student"}
    assert ok_agent.status_code == 200 and ok_agent.json() == {"role": "agent"}
    assert ok_admin.status_code == 200 and ok_admin.json() == {"role": "admin"}
    assert ok_staff.status_code == 200 and ok_staff.json() == {"role": "admin"}
    assert tx_existing.status_code == 200 and tx_existing.json()["had_tx_before"] is False
    assert tx_new.status_code == 200 and tx_new.json()["had_tx_before"] is False


async def test_auth_audience_validation_and_jwks_outage_503(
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
        clerk_audience="rentaja-api",
    )
    app = create_app(settings=settings)
    good_aud_token = _sign_token(private_key, sub="seed_student_01", aud="rentaja-api")
    wrong_aud_token = _sign_token(private_key, sub="seed_student_01", aud="other-app")

    async with app.router.lifespan_context(app), AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        ok_res = await client.get(
            "/api/v1/me",
            headers={"Authorization": f"Bearer {good_aud_token}"},
        )
        bad_aud = await client.get(
            "/api/v1/me",
            headers={"Authorization": f"Bearer {wrong_aud_token}"},
        )

        clear_jwks_cache()

        def _raise_conn(self: object) -> object:
            raise PyJWKClientConnectionError("upstream down")

        monkeypatch.setattr("jwt.jwks_client.PyJWKClient.fetch_data", _raise_conn)
        outage_res = await client.get(
            "/api/v1/me",
            headers={"Authorization": f"Bearer {good_aud_token}"},
        )

    assert ok_res.status_code == 200
    assert bad_aud.status_code == 401
    _assert_error_envelope(bad_aud.json(), "UNAUTHORIZED", bad_aud.headers.get("x-trace-id"))
    assert outage_res.status_code == 503
    _assert_error_envelope(
        outage_res.json(),
        "AUTH_UNAVAILABLE",
        outage_res.headers.get("x-trace-id"),
    )


async def test_auth_fails_closed_when_jwks_not_configured() -> None:
    clear_jwks_cache()
    private_key, _ = _generate_rsa_jwk_pair()
    token = _sign_token(private_key, sub="seed_student_01")
    unconfigured_app = create_app(
        settings=Settings(
            clerk_jwks_url="   ",
            clerk_issuer="",
        )
    )
    async with unconfigured_app.router.lifespan_context(unconfigured_app), AsyncClient(
        transport=ASGITransport(app=unconfigured_app),
        base_url="http://test",
    ) as client:
        response = await client.get(
            "/api/v1/me",
            headers={"Authorization": f"Bearer {token}"},
        )
    assert response.status_code == 401
    _assert_error_envelope(response.json(), "UNAUTHORIZED", response.headers.get("x-trace-id"))


async def test_suspended_user_receives_403(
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
    token = _sign_token(private_key, sub="seed_student_02")

    engine = create_async_engine(base_settings.database_url)
    try:
        session_maker = async_sessionmaker(engine, expire_on_commit=False)
        async with session_maker() as session, session.begin():
            user = await session.scalar(select(User).where(User.clerk_user_id == "seed_student_02"))
            assert user is not None
            user.status = "suspended"
    finally:
        await engine.dispose()

    async with app.router.lifespan_context(app), AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.get(
            "/api/v1/me",
            headers={"Authorization": f"Bearer {token}"},
        )
    assert response.status_code == 403
    _assert_error_envelope(response.json(), "FORBIDDEN", response.headers.get("x-trace-id"))


async def test_suspended_placeholder_user_with_colliding_email_still_gets_403(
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
    sub = "clerk_suspended_placeholder_01"
    placeholder_email = f"{sub}@users.clerk.local"

    engine = create_async_engine(base_settings.database_url)
    try:
        session_maker = async_sessionmaker(engine, expire_on_commit=False)
        async with session_maker() as session, session.begin():
            session.add(
                User(
                    id=uuid7(),
                    clerk_user_id=sub,
                    role="student",
                    email=placeholder_email,
                    status="suspended",
                )
            )
    finally:
        await engine.dispose()

    token = _sign_token(private_key, sub=sub, email="aina@student.demo")
    async with app.router.lifespan_context(app), AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.get(
            "/api/v1/me",
            headers={"Authorization": f"Bearer {token}"},
        )
    assert response.status_code == 403
    _assert_error_envelope(response.json(), "FORBIDDEN", response.headers.get("x-trace-id"))

    engine = create_async_engine(base_settings.database_url)
    try:
        session_maker = async_sessionmaker(engine, expire_on_commit=False)
        async with session_maker() as session:
            user = await session.scalar(select(User).where(User.clerk_user_id == sub))
            assert user is not None
            assert user.email == placeholder_email
    finally:
        await engine.dispose()
