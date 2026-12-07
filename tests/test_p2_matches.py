"""Postgres-backed tests for the match HTTP route and run diagnostics.

Covers the full contract: ``202`` -> poll -> complete bundles -> bundle detail
-> ownership, run reuse, unit-only bundles when there are no roommates, and a
missing student profile becoming ``needs_input`` instead of a failed run.
"""

from __future__ import annotations

import os
import subprocess
import sys

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text, update

from app.features.auth import clear_jwks_cache
from app.main import create_app
from app.models import MatchRun, StudentProfile, Unit, User
from app.shared import Settings, create_engine_and_sessionmaker
from tests.test_p2_contacts import (
    _generate_rsa_jwk_pair,
    _postgres_or_skip,
    _sign_token,
)


def _auth(private_key: object, sub: str) -> dict[str, str]:
    """Build a bearer header for a test token."""
    token = _sign_token(private_key, sub=sub)  # type: ignore[arg-type]
    return {"Authorization": f"Bearer {token}"}


def _app_settings(database_url: str) -> Settings:
    """Build app settings for tests."""
    return Settings(
        database_url=database_url,
        clerk_jwks_url="https://clerk.test/.well-known/jwks.json",
        clerk_issuer="https://clerk.test",
        match_agent_enabled=False,
    )


async def _seed_demo(base_url: str) -> None:
    """Reset and seed the demo dataset for a test."""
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


async def test_match_http_flow_skips_incomplete_roommates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test match http flow skips incomplete roommates."""
    clear_jwks_cache()
    base_url = Settings().database_url
    await _postgres_or_skip(base_url)
    await _seed_demo(base_url)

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

    engine, session_maker = create_engine_and_sessionmaker(base_url)
    try:
        async with session_maker() as session:
            run = await session.get(MatchRun, run_id)
            assert run is not None
            assert run.diagnostics["bundle_count"] == 3
            assert isinstance(run.diagnostics["warnings"], list)
            assert isinstance(run.diagnostics["rewrite_count"], int)
    finally:
        await engine.dispose()


async def test_match_without_roommates_returns_unit_only_bundles(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test match without roommates returns unit only bundles."""
    clear_jwks_cache()
    base_url = Settings().database_url
    await _postgres_or_skip(base_url)
    await _seed_demo(base_url)

    engine, session_maker = create_engine_and_sessionmaker(base_url)
    try:
        async with session_maker() as session, session.begin():
            aina_id = await session.scalar(
                select(User.id).where(User.email == "aina@student.demo")
            )
            assert aina_id is not None
            await session.execute(
                update(StudentProfile)
                .where(StudentProfile.user_id != aina_id)
                .values(matchable=False)
            )
    finally:
        await engine.dispose()

    private_key, jwks_payload = _generate_rsa_jwk_pair()
    monkeypatch.setattr("jwt.jwks_client.PyJWKClient.fetch_data", lambda self: jwks_payload)
    aina = _auth(private_key, "demo_student_aina")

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
        assert len(body["bundles"]) == 3
        assert all(bundle["roommate_ids"] == [] for bundle in body["bundles"])
        assert all(bundle["roommate_fit"] == 0 for bundle in body["bundles"])


async def test_match_without_profile_returns_needs_input(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test match without profile returns needs input."""
    clear_jwks_cache()
    base_url = Settings().database_url
    await _postgres_or_skip(base_url)

    private_key, jwks_payload = _generate_rsa_jwk_pair()
    monkeypatch.setattr("jwt.jwks_client.PyJWKClient.fetch_data", lambda self: jwks_payload)
    newbie = _auth(private_key, "demo_student_newbie")

    app = create_app(settings=_app_settings(base_url))
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        started = await client.post(
            "/api/v1/matches/run",
            headers=newbie,
            json={"force_refresh": True},
        )
        assert started.status_code == 202
        run_id = started.json()["run_id"]

        polled = await client.get(f"/api/v1/matches/runs/{run_id}", headers=newbie)
        assert polled.status_code == 200
        body = polled.json()
        assert body["status"] == "needs_input"
        assert len(body["missing_info"]) == 4

        profile = await client.get("/api/v1/me/profile", headers=newbie)
        assert profile.status_code == 200
        assert profile.json()["university"] is None


async def test_run_match_commits_running_mid_run_and_rolls_back_on_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    base_url = Settings().database_url
    await _postgres_or_skip(base_url)
    await _seed_demo(base_url)

    engine, session_maker = create_engine_and_sessionmaker(base_url)
    try:
        async with session_maker() as session:
            aina_id = await session.scalar(
                select(User.id).where(User.email == "aina@student.demo")
            )
            assert aina_id is not None

        observed_mid_run: list[tuple[str, int]] = []
        created_run_id: str | None = None

        async def spy_llm(*args: object, **kwargs: object) -> tuple[None, dict[str, int], str]:
            async with session_maker() as poll_session:
                latest = await poll_session.scalar(
                    select(MatchRun)
                    .where(MatchRun.student_id == aina_id)
                    .order_by(MatchRun.created_at.desc())
                )
                assert latest is not None
                nonlocal created_run_id
                created_run_id = latest.id
                observed_mid_run.append((latest.status, len(latest.steps or [])))
            return None, {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}, "spy"

        from app.services.matching import service as matching_service

        monkeypatch.setattr(matching_service, "rank_with_llm", spy_llm)
        settings = Settings(
            database_url=base_url,
            ilmu_api_key="",
            deepseek_api_key="sk-test",
            match_agent_enabled=True,
        )
        async with session_maker() as session:
            result = await matching_service.run_match(
                session, student_id=aina_id, settings=settings
            )
            assert result.status == "complete"
            assert observed_mid_run == [("running", 3)]

        def exploding_validate(*args: object, **kwargs: object) -> object:
            raise RuntimeError("boom after dirty session")

        monkeypatch.setattr(matching_service, "validate_bundles", exploding_validate)
        async with session_maker() as session:
            with pytest.raises(RuntimeError, match="boom after dirty session"):
                await matching_service.run_match(
                    session, student_id=aina_id, settings=settings
                )
            latest = await session.scalar(
                select(MatchRun)
                .where(MatchRun.student_id == aina_id)
                .order_by(MatchRun.created_at.desc())
            )
            assert latest is not None
            created_run_id = latest.id

        async with session_maker() as verify_session:
            failed = await verify_session.get(MatchRun, created_run_id)
            assert failed is not None
            assert failed.status == "failed"
            assert failed.error is not None
            assert "boom after dirty session" in failed.error
    finally:
        await engine.dispose()


async def test_match_run_respects_configured_reuse_hours(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_jwks_cache()
    base_url = Settings().database_url
    await _postgres_or_skip(base_url)
    await _seed_demo(base_url)

    private_key, jwks_payload = _generate_rsa_jwk_pair()
    monkeypatch.setattr("jwt.jwks_client.PyJWKClient.fetch_data", lambda self: jwks_payload)
    aina = _auth(private_key, "demo_student_aina")

    settings = Settings(
        database_url=base_url,
        clerk_jwks_url="https://clerk.test/.well-known/jwks.json",
        clerk_issuer="https://clerk.test",
        match_agent_enabled=False,
        match_reuse_hours=0,
    )
    app = create_app(settings=settings)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        first = await client.post("/api/v1/matches/run", headers=aina, json={})
        assert first.status_code == 202
        first_id = first.json()["run_id"]
        await client.get(f"/api/v1/matches/runs/{first_id}", headers=aina)

        second = await client.post("/api/v1/matches/run", headers=aina, json={})
        assert second.status_code == 202
        assert second.json()["reused"] is False
        assert second.json()["run_id"] != first_id


async def test_match_run_invalidates_cache_after_profile_or_unit_update(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_jwks_cache()
    base_url = Settings().database_url
    await _postgres_or_skip(base_url)
    await _seed_demo(base_url)

    private_key, jwks_payload = _generate_rsa_jwk_pair()
    monkeypatch.setattr("jwt.jwks_client.PyJWKClient.fetch_data", lambda self: jwks_payload)
    aina = _auth(private_key, "demo_student_aina")

    app = create_app(settings=_app_settings(base_url))
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        first = await client.post(
            "/api/v1/matches/run",
            headers=aina,
            json={"force_refresh": True},
        )
        assert first.status_code == 202
        first_id = first.json()["run_id"]
        assert (await client.get(f"/api/v1/matches/runs/{first_id}", headers=aina)).status_code == 200

        reused = await client.post("/api/v1/matches/run", headers=aina, json={})
        assert reused.status_code == 202
        assert reused.json()["reused"] is True
        assert reused.json()["run_id"] == first_id

        updated = await client.put(
            "/api/v1/me/profile",
            headers=aina,
            json={"university": "Sunway University"},
        )
        assert updated.status_code == 200

        after_profile_edit = await client.post("/api/v1/matches/run", headers=aina, json={})
        assert after_profile_edit.status_code == 202
        assert after_profile_edit.json()["reused"] is False
        second_id = after_profile_edit.json()["run_id"]
        assert second_id != first_id
        assert (await client.get(f"/api/v1/matches/runs/{second_id}", headers=aina)).status_code == 200

        reused_second = await client.post("/api/v1/matches/run", headers=aina, json={})
        assert reused_second.status_code == 202
        assert reused_second.json()["reused"] is True
        assert reused_second.json()["run_id"] == second_id

    engine, session_maker = create_engine_and_sessionmaker(base_url)
    try:
        async with session_maker() as session, session.begin():
            await session.execute(
                update(Unit)
                .where(Unit.status == "draft")
                .values(status="published")
            )
    finally:
        await engine.dispose()

    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        after_unit_publish = await client.post("/api/v1/matches/run", headers=aina, json={})
        assert after_unit_publish.status_code == 202
        assert after_unit_publish.json()["reused"] is False
        assert after_unit_publish.json()["run_id"] != second_id
