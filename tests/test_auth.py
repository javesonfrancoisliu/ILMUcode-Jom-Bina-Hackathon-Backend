import json
from datetime import UTC, datetime, timedelta
from typing import Annotated

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import APIRouter, Depends
from httpx import ASGITransport, AsyncClient
from jwt.algorithms import RSAAlgorithm
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.features.auth import require_role
from app.features.auth.jwks import _get_jwk_client
from app.main import create_app
from app.seed import seed_database
from app.shared import Settings, User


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
    email: str | None = None,
    role: str | None = None,
) -> str:
    now = datetime.now(tz=UTC)
    payload: dict[str, object] = {
        "sub": sub,
        "iss": iss,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(seconds=exp_offset_seconds)).timestamp()),
    }
    if email is not None:
        payload["email"] = email
    if role is not None:
        payload["public_metadata"] = {"role": role}
    return jwt.encode(payload, private_key, algorithm="RS256", headers={"kid": "test-kid-1"})


async def test_auth_me_jwks_upsert_cookies_ignored_and_role_guards(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _get_jwk_client.cache_clear()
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
    probe_router = APIRouter()

    @probe_router.get("/probe-agent")
    async def probe_agent(
        user: Annotated[User, Depends(require_role("agent"))],
    ) -> dict[str, str]:
        return {"role": user.role}

    app.include_router(probe_router, prefix="/api/v1")

    existing_student_token = _sign_token(private_key, sub="seed_student_01")
    new_user_token = _sign_token(
        private_key,
        sub="clerk_new_user_99",
        email="newbie@student.demo",
        role="student",
    )
    expired_token = _sign_token(private_key, sub="seed_student_01", exp_offset_seconds=-60)
    wrong_issuer_token = _sign_token(
        private_key,
        sub="seed_student_01",
        iss="https://evil.example.com",
    )

    async with app.router.lifespan_context(app), AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        missing_res = await client.get("/api/v1/me")
        cookie_only_res = await client.get(
            "/api/v1/me",
            headers={"Cookie": f"__session={existing_student_token}"},
        )
        expired_res = await client.get(
            "/api/v1/me",
            headers={"Authorization": f"Bearer {expired_token}"},
        )
        wrong_iss_res = await client.get(
            "/api/v1/me",
            headers={"Authorization": f"Bearer {wrong_issuer_token}"},
        )
        ok_existing = await client.get(
            "/api/v1/me",
            headers={"Authorization": f"Bearer {existing_student_token}"},
        )
        ok_upserted = await client.get(
            "/api/v1/me",
            headers={"Authorization": f"Bearer {new_user_token}"},
        )
        wrong_role_res = await client.get(
            "/api/v1/probe-agent",
            headers={"Authorization": f"Bearer {existing_student_token}"},
        )
        agent_token = _sign_token(private_key, sub="seed_agent_01")
        ok_role_res = await client.get(
            "/api/v1/probe-agent",
            headers={"Authorization": f"Bearer {agent_token}"},
        )

    assert missing_res.status_code == 401
    assert cookie_only_res.status_code == 401
    assert expired_res.status_code == 401
    assert wrong_iss_res.status_code == 401

    assert ok_existing.status_code == 200
    assert ok_existing.json()["email"] == "aina@student.demo"
    assert ok_existing.json()["role"] == "student"

    assert ok_upserted.status_code == 200
    assert ok_upserted.json()["email"] == "newbie@student.demo"
    assert ok_upserted.json()["role"] == "student"

    assert wrong_role_res.status_code == 403
    assert wrong_role_res.json()["code"] == "FORBIDDEN"
    assert ok_role_res.status_code == 200
    assert ok_role_res.json() == {"role": "agent"}

    engine = create_async_engine(base_settings.database_url)
    try:
        session_maker = async_sessionmaker(engine, expire_on_commit=False)
        async with session_maker() as session:
            persisted = await session.scalar(
                select(User).where(User.clerk_user_id == "clerk_new_user_99")
            )
            assert persisted is not None
            assert persisted.email == "newbie@student.demo"
    finally:
        await engine.dispose()


async def test_auth_fails_closed_when_jwks_not_configured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    private_key, _ = _generate_rsa_jwk_pair()
    token = _sign_token(private_key, sub="seed_student_01")
    unconfigured_app = create_app(
        settings=Settings(
            clerk_jwks_url="",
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
    assert response.json()["code"] == "UNAUTHORIZED"


async def test_suspended_user_receives_403(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _get_jwk_client.cache_clear()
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
    assert response.json()["code"] == "FORBIDDEN"
