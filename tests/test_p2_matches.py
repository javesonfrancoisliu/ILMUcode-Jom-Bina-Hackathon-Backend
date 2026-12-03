"""Postgres-backed test for the match HTTP route on the rules-only path.

Covers the full contract: ``202`` -> poll -> complete bundles -> bundle detail
-> ownership, plus run reuse. It also seeds an incomplete but ``matchable``
student to prove they are skipped instead of crashing candidate validation.
"""

from __future__ import annotations

import os
import subprocess
import sys

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text

from app.features.auth import clear_jwks_cache
from app.main import create_app
from app.models import StudentProfile, Unit, User
from app.shared import Settings, create_engine_and_sessionmaker
from tests.test_p2_contacts import (
    _generate_rsa_jwk_pair,
    _postgres_or_skip,
    _sign_token,
)


def _auth(private_key: object, sub: str) -> dict[str, str]:
    token = _sign_token(private_key, sub=sub)  # type: ignore[arg-type]
    return {"Authorization": f"Bearer {token}"}


def _app_settings(database_url: str) -> Settings:
    return Settings(
        database_url=database_url,
        clerk_jwks_url="https://clerk.test/.well-known/jwks.json",
        clerk_issuer="https://clerk.test",
        match_agent_enabled=False,
    )


async def test_match_http_flow_skips_incomplete_roommates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_jwks_cache()
    base_url = Settings().database_url
    await _postgres_or_skip(base_url)

    engine, session_maker = create_engine_and_sessionmaker(base_url)
    try:
        async with session_maker() as session, session.begin():
            await session.execute(text("TRUNCATE TABLE users CASCADE"))
    finally:
        await engine.dispose()

    env = {**os.environ, "DATABASE_URL": base_url}
    subprocess.run(
        [
            sys.executable,
            "-m",
            "scripts.seed_demo",
            "--student-clerk-sub",
            "demo_student_aina",
            "--agent-clerk-sub",
            "demo_agent_faizal",
        ],
        check=True,
        env=env,
    )

    engine, session_maker = create_engine_and_sessionmaker(base_url)
    try:
        async with session_maker() as session, session.begin():
            session.add(
                User(
                    id="usr_incomplete",
                    clerk_user_id="p2_incomplete",
                    role="student",
                    email="incomplete@student.demo",
                    full_name="Incomplete",
                    status="active",
                )
            )
            await session.flush()
            session.add(
                StudentProfile(
                    user_id="usr_incomplete",
                    university="Sunway University",
                    matchable=True,
                )
            )

        async with session_maker() as session:
            published_ids = set(
                (
                    await session.scalars(
                        select(Unit.id).where(Unit.status == "published")
                    )
                ).all()
            )
    finally:
        await engine.dispose()

    private_key, jwks_payload = _generate_rsa_jwk_pair()
    monkeypatch.setattr("jwt.jwks_client.PyJWKClient.fetch_data", lambda self: jwks_payload)
    aina = _auth(private_key, "demo_student_aina")
    other = _auth(private_key, "demo_student_other")

    app = create_app(settings=_app_settings(base_url))
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        started = await client.post(
            "/api/v1/matches/run",
            headers=aina,
            json={"force_refresh": True},
        )
        assert started.status_code == 202
        run_id = started.json()["run_id"]

        completed = await client.get(f"/api/v1/matches/runs/{run_id}", headers=aina)
        assert completed.status_code == 200
        body = completed.json()
        assert body["status"] == "complete"
        assert body["fallback"] is True
        assert len(body["bundles"]) == 3
        for bundle in body["bundles"]:
            assert bundle["unit_id"] in published_ids
            assert 0 <= bundle["score"] <= 100
            assert bundle["band"] in {"strong", "good", "stretch"}
            assert "@" not in bundle["why"]
            assert "+60" not in bundle["why"]
            assert "usr_incomplete" not in bundle["roommate_ids"]

        bundle_id = body["bundles"][0]["bundle_id"]
        one = await client.get(f"/api/v1/matches/{bundle_id}", headers=aina)
        assert one.status_code == 200
        assert one.json()["bundle_id"] == bundle_id

        assert (
            await client.get(f"/api/v1/matches/{bundle_id}", headers=other)
        ).status_code == 404
        assert (
            await client.get(f"/api/v1/matches/runs/{run_id}", headers=other)
        ).status_code == 404

        reused = await client.post("/api/v1/matches/run", headers=aina, json={})
        assert reused.status_code == 202
        assert reused.json()["reused"] is True
        assert reused.json()["run_id"] == run_id
