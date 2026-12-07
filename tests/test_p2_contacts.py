"""Postgres-backed tests for P2 contact requests and agent profile toggles.

These follow the P1 test style and use the configured ``DATABASE_URL``. They are
skipped automatically when Postgres is not reachable so local non-DB runs stay green.
"""

import json
from datetime import UTC, date, datetime, timedelta

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from httpx import ASGITransport, AsyncClient
from jwt.algorithms import RSAAlgorithm
from sqlalchemy import exc as sa_exc
from sqlalchemy import text

from app.features.auth import clear_jwks_cache
from app.main import create_app
from app.models import (
    AgentProfile,
    ContactRequest,
    Property,
    StudentProfile,
    Unit,
    User,
)
from app.shared import Settings, create_engine_and_sessionmaker, new_id, utcnow


def _generate_rsa_jwk_pair() -> tuple[rsa.RSAPrivateKey, dict[str, object]]:
    """Generate a test RSA key and JWKS payload."""
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_jwk = json.loads(RSAAlgorithm.to_jwk(private_key.public_key()))
    public_jwk["kid"] = "test-kid-1"
    public_jwk["use"] = "sig"
    public_jwk["alg"] = "RS256"
    return private_key, {"keys": [public_jwk]}


def _sign_token(private_key: rsa.RSAPrivateKey, *, sub: str) -> str:
    """Sign a short-lived test JWT."""
    now = datetime.now(tz=UTC)
    payload: dict[str, object] = {
        "iss": "https://clerk.test",
        "sub": sub,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=10)).timestamp()),
    }
    return jwt.encode(payload, private_key, algorithm="RS256", headers={"kid": "test-kid-1"})


async def _postgres_or_skip(database_url: str) -> None:
    """Skip the test when Postgres is unavailable."""
    engine, _ = create_engine_and_sessionmaker(database_url)
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
    except (sa_exc.OperationalError, sa_exc.InterfaceError, OSError) as exc:
        await engine.dispose()
        pytest.skip(f"Postgres is not available: {exc}")
    else:
        await engine.dispose()


async def _seed(database_url: str) -> dict[str, str]:
    """Seed the test database."""
    engine, session_maker = create_engine_and_sessionmaker(database_url)
    try:
        async with session_maker() as session, session.begin():
            await session.execute(text("TRUNCATE TABLE users CASCADE"))

            ids = {name: new_id(prefix) for name, prefix in {
                "agent1": "usr",
                "agent2": "usr",
                "student1": "usr",
                "student2": "usr",
                "student3": "usr",
            }.items()}
            session.add_all(
                [
                    User(
                        id=ids["agent1"],
                        clerk_user_id="p2_agent_1",
                        role="agent",
                        email="faizal@agent.demo",
                        full_name="Faizal",
                        status="active",
                    ),
                    User(
                        id=ids["agent2"],
                        clerk_user_id="p2_agent_2",
                        role="agent",
                        email="mei@agent.demo",
                        full_name="Mei",
                        status="active",
                    ),
                    User(
                        id=ids["student1"],
                        clerk_user_id="p2_student_1",
                        role="student",
                        email="aina@student.demo",
                        full_name="Aina",
                        status="active",
                    ),
                    User(
                        id=ids["student2"],
                        clerk_user_id="p2_student_2",
                        role="student",
                        email="bala@student.demo",
                        full_name="Bala",
                        status="active",
                    ),
                    User(
                        id=ids["student3"],
                        clerk_user_id="p2_student_3",
                        role="student",
                        email="chen@student.demo",
                        full_name="Chen",
                        status="active",
                    ),
                ]
            )
            await session.flush()

            session.add_all(
                [
                    # Phone + email opted in; WhatsApp deliberately off.
                    AgentProfile(
                        user_id=ids["agent1"],
                        display_name="Faizal Properties",
                        agency_name="Faizal Realty",
                        ren_number="REN 12345",
                        phone="+60123456789",
                        whatsapp="+60123456789",
                        office_hours="9am-6pm",
                        phone_enabled=True,
                        whatsapp_enabled=False,
                        email_enabled=True,
                        contact_enabled=True,
                    ),
                    # Agent 2 is not accepting contact requests.
                    AgentProfile(
                        user_id=ids["agent2"],
                        display_name="Mei Lin",
                        agency_name="Urban Nest",
                        phone="+60198887777",
                        phone_enabled=True,
                        contact_enabled=False,
                    ),
                    StudentProfile(
                        user_id=ids["student1"],
                        university="Sunway University",
                        phone="+60111111111",
                    ),
                    StudentProfile(
                        user_id=ids["student2"],
                        university="Monash University",
                        phone="+60122222222",
                    ),
                ]
            )
            await session.flush()

            ids["property"] = new_id("prp")
            session.add(
                Property(
                    id=ids["property"],
                    agent_id=ids["agent1"],
                    area="Sunway",
                    public_address="Jalan Lagoon Selatan",
                )
            )
            await session.flush()

            ids["unit_published"] = new_id("un")
            ids["unit_cap_a"] = new_id("un")
            ids["unit_cap_b"] = new_id("un")
            session.add_all(
                [
                    Unit(
                        id=ids["unit_published"],
                        property_id=ids["property"],
                        title="Bright Master Room",
                        rent_sen=82000,
                        available_from=date(2026, 12, 1),
                        status="published",
                        amenities=["wifi"],
                    ),
                    Unit(
                        id=ids["unit_cap_a"],
                        property_id=ids["property"],
                        title="Cap Room A",
                        rent_sen=70000,
                        available_from=date(2026, 12, 1),
                        status="published",
                        amenities=["wifi"],
                    ),
                    Unit(
                        id=ids["unit_cap_b"],
                        property_id=ids["property"],
                        title="Cap Room B",
                        rent_sen=71000,
                        available_from=date(2026, 12, 1),
                        status="published",
                        amenities=["wifi"],
                    ),
                ]
            )

            draft_id = new_id("un")
            session.add(
                Unit(
                    id=draft_id,
                    property_id=ids["property"],
                    title="Hidden Draft",
                    rent_sen=50000,
                    available_from=date(2026, 12, 1),
                    status="draft",
                    amenities=["wifi"],
                )
            )
            ids["unit_draft"] = draft_id

            agent2_property = new_id("prp")
            session.add(
                Property(
                    id=agent2_property,
                    agent_id=ids["agent2"],
                    area="Subang",
                    public_address="SS15",
                )
            )
            await session.flush()
            ids["unit_agent2"] = new_id("un")
            session.add(
                Unit(
                    id=ids["unit_agent2"],
                    property_id=agent2_property,
                    title="Mei's Room",
                    rent_sen=65000,
                    available_from=date(2026, 12, 1),
                    status="published",
                    amenities=["wifi"],
                )
            )

        return ids
    finally:
        await engine.dispose()


def _app_settings(database_url: str) -> Settings:
    """Build app settings for tests."""
    return Settings(
        database_url=database_url,
        clerk_jwks_url="https://clerk.test/.well-known/jwks.json",
        clerk_issuer="https://clerk.test",
        contact_requests_enabled=True,
    )


async def test_contact_request_reveal_cooldown_inbox_and_status(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test contact request reveal cooldown inbox and status."""
    clear_jwks_cache()
    base_url = Settings().database_url
    await _postgres_or_skip(base_url)
    ids = await _seed(base_url)

    private_key, jwks_payload = _generate_rsa_jwk_pair()
    monkeypatch.setattr("jwt.jwks_client.PyJWKClient.fetch_data", lambda self: jwks_payload)
    student1 = {"Authorization": f"Bearer {_sign_token(private_key, sub='p2_student_1')}"}
    student2 = {"Authorization": f"Bearer {_sign_token(private_key, sub='p2_student_2')}"}
    agent1 = {"Authorization": f"Bearer {_sign_token(private_key, sub='p2_agent_1')}"}
    agent2 = {"Authorization": f"Bearer {_sign_token(private_key, sub='p2_agent_2')}"}

    app = create_app(settings=_app_settings(base_url))
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        # --- Reveal + per-channel opt-in + no-store ---
        res = await client.post(
            f"/api/v1/units/{ids['unit_published']}/contact-request",
            headers=student1,
            json={"share_phone": True},
        )
        assert res.status_code == 201
        assert res.headers["cache-control"] == "no-store"
        card = res.json()
        request_id = card["request_id"]
        assert card["phone"] == "+60123456789"
        assert card["whatsapp"] is None
        assert card["email"] == "faizal@agent.demo"
        assert card["agent_name"] == "Faizal Properties"

        # --- 30-day student–unit cooldown ---
        dup = await client.post(
            f"/api/v1/units/{ids['unit_published']}/contact-request",
            headers=student1,
            json={"share_phone": True},
        )
        assert dup.status_code == 409
        assert dup.json()["code"] == "CONTACT_LIMIT_REACHED"

        # --- Only published units are requestable ---
        assert (
            await client.post(
                f"/api/v1/units/{ids['unit_draft']}/contact-request",
                headers=student1,
                json={},
            )
        ).status_code == 404

        # --- Agent must accept contact requests ---
        disabled = await client.post(
            f"/api/v1/units/{ids['unit_agent2']}/contact-request",
            headers=student1,
            json={},
        )
        assert disabled.status_code == 409
        assert disabled.json()["code"] == "CONTACT_DISABLED"

        # --- A second student may request the same unit ---
        res2 = await client.post(
            f"/api/v1/units/{ids['unit_published']}/contact-request",
            headers=student2,
            json={"share_phone": False},
        )
        assert res2.status_code == 201
        request2_id = res2.json()["request_id"]

        # --- Card ownership ---
        assert (
            await client.get(f"/api/v1/contact-requests/{request_id}", headers=student1)
        ).status_code == 200
        assert (
            await client.get(f"/api/v1/contact-requests/{request2_id}", headers=student1)
        ).status_code == 404
        assert (
            await client.get(f"/api/v1/contact-requests/{request_id}", headers=agent1)
        ).status_code == 403

        # --- Inbox is scoped to the owning agent and gates the student phone ---
        inbox = await client.get("/api/v1/agent/contact-requests", headers=agent1)
        assert inbox.status_code == 200
        items = {item["request_id"]: item for item in inbox.json()["data"]}
        assert set(items) == {request_id, request2_id}
        assert items[request_id]["share_phone"] is True
        assert items[request_id]["student_phone"] == "+60111111111"
        assert items[request2_id]["share_phone"] is False
        assert items[request2_id]["student_phone"] is None
        assert items[request_id]["unit_title"] == "Bright Master Room"

        assert (
            await client.get("/api/v1/agent/contact-requests", headers=agent2)
        ).json()["data"] == []
        assert (
            await client.get("/api/v1/agent/contact-requests", headers=student1)
        ).status_code == 403

        # --- Status transitions are ownership-checked and terminal ---
        foreign = await client.post(
            f"/api/v1/agent/contact-requests/{request_id}/status",
            headers=agent2,
            json={"status": "contacted"},
        )
        assert foreign.status_code == 404

        contacted = await client.post(
            f"/api/v1/agent/contact-requests/{request_id}/status",
            headers=agent1,
            json={"status": "contacted"},
        )
        assert contacted.status_code == 200
        assert contacted.json()["status"] == "contacted"
        assert contacted.json()["contacted_at"] is not None

        closed = await client.post(
            f"/api/v1/agent/contact-requests/{request_id}/status",
            headers=agent1,
            json={"status": "closed"},
        )
        assert closed.status_code == 200
        assert closed.json()["closed_at"] is not None

        reopen = await client.post(
            f"/api/v1/agent/contact-requests/{request_id}/status",
            headers=agent1,
            json={"status": "contacted"},
        )
        assert reopen.status_code == 409
        assert reopen.json()["code"] == "INVALID_STATUS_TRANSITION"

        bad_status = await client.post(
            f"/api/v1/agent/contact-requests/{request_id}/status",
            headers=agent1,
            json={"status": "new"},
        )
        assert bad_status.status_code == 422


async def test_contact_request_daily_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    """Test contact request daily limit."""
    clear_jwks_cache()
    base_url = Settings().database_url
    await _postgres_or_skip(base_url)
    ids = await _seed(base_url)

    # Seed exactly 10 requests today, then request an 11th unit.
    engine, session_maker = create_engine_and_sessionmaker(base_url)
    try:
        async with session_maker() as session, session.begin():
            now = utcnow()
            for _ in range(10):
                session.add(
                    ContactRequest(
                        student_id=ids["student3"],
                        agent_id=ids["agent1"],
                        unit_id=ids["unit_cap_a"],
                        share_phone=False,
                        status="new",
                        created_at=now,
                    )
                )
    finally:
        await engine.dispose()

    private_key, jwks_payload = _generate_rsa_jwk_pair()
    monkeypatch.setattr("jwt.jwks_client.PyJWKClient.fetch_data", lambda self: jwks_payload)
    student3 = {"Authorization": f"Bearer {_sign_token(private_key, sub='p2_student_3')}"}

    app = create_app(settings=_app_settings(base_url))
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        limited = await client.post(
            f"/api/v1/units/{ids['unit_cap_b']}/contact-request",
            headers=student3,
            json={},
        )
        assert limited.status_code == 429
        assert limited.json()["code"] == "DAILY_LIMIT_REACHED"
        assert limited.json()["details"] == {"limit": 10}


async def test_agent_profile_channel_toggles(monkeypatch: pytest.MonkeyPatch) -> None:
    """Test agent profile channel toggles."""
    clear_jwks_cache()
    base_url = Settings().database_url
    await _postgres_or_skip(base_url)
    ids = await _seed(base_url)

    private_key, jwks_payload = _generate_rsa_jwk_pair()
    monkeypatch.setattr("jwt.jwks_client.PyJWKClient.fetch_data", lambda self: jwks_payload)
    agent1 = {"Authorization": f"Bearer {_sign_token(private_key, sub='p2_agent_1')}"}
    student1 = {"Authorization": f"Bearer {_sign_token(private_key, sub='p2_student_1')}"}

    app = create_app(settings=_app_settings(base_url))
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        assert (await client.get("/api/v1/me/agent-profile", headers=student1)).status_code == 403

        updated = await client.put(
            "/api/v1/me/agent-profile",
            headers=agent1,
            json={
                "display_name": "Faizal Updated",
                "phone": "+60199999999",
                "phone_enabled": False,
                "whatsapp_enabled": True,
                "email_enabled": True,
                "contact_enabled": True,
                "office_hours": "10am-7pm",
            },
        )
        assert updated.status_code == 200
        body = updated.json()
        assert body["user_id"] == ids["agent1"]
        assert body["display_name"] == "Faizal Updated"
        assert body["phone_enabled"] is False
        assert body["whatsapp_enabled"] is True
        assert body["email_enabled"] is True

        # PATCH only changes the field that was sent.
        patched = await client.patch(
            "/api/v1/me/agent-profile",
            headers=agent1,
            json={"response_time_minutes": 30},
        )
        assert patched.status_code == 200
        assert patched.json()["response_time_minutes"] == 30
        assert patched.json()["display_name"] == "Faizal Updated"


async def test_get_active_unit_contact_request_reveal_and_cooldown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_jwks_cache()
    base_url = Settings().database_url
    await _postgres_or_skip(base_url)
    ids = await _seed(base_url)

    private_key, jwks_payload = _generate_rsa_jwk_pair()
    monkeypatch.setattr("jwt.jwks_client.PyJWKClient.fetch_data", lambda self: jwks_payload)
    student1 = {"Authorization": f"Bearer {_sign_token(private_key, sub='p2_student_1')}"}
    student2 = {"Authorization": f"Bearer {_sign_token(private_key, sub='p2_student_2')}"}
    agent1 = {"Authorization": f"Bearer {_sign_token(private_key, sub='p2_agent_1')}"}

    app = create_app(settings=_app_settings(base_url))
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        missing = await client.get(
            f"/api/v1/units/{ids['unit_published']}/contact-request",
            headers=student1,
        )
        assert missing.status_code == 404
        assert missing.json()["code"] == "NOT_FOUND"

        assert (
            await client.get(
                f"/api/v1/units/{ids['unit_published']}/contact-request",
                headers=agent1,
            )
        ).status_code == 403

        created = await client.post(
            f"/api/v1/units/{ids['unit_published']}/contact-request",
            headers=student1,
            json={"share_phone": True},
        )
        assert created.status_code == 201

        active = await client.get(
            f"/api/v1/units/{ids['unit_published']}/contact-request",
            headers=student1,
        )
        assert active.status_code == 200
        assert active.headers["cache-control"] == "no-store"
        assert active.json()["request_id"] == created.json()["request_id"]
        assert active.json()["phone"] == "+60123456789"

        other_student = await client.get(
            f"/api/v1/units/{ids['unit_published']}/contact-request",
            headers=student2,
        )
        assert other_student.status_code == 404

    engine, session_maker = create_engine_and_sessionmaker(base_url)
    try:
        async with session_maker() as session, session.begin():
            session.add(
                ContactRequest(
                    student_id=ids["student2"],
                    agent_id=ids["agent1"],
                    unit_id=ids["unit_published"],
                    share_phone=False,
                    status="new",
                    created_at=utcnow() - timedelta(days=31),
                )
            )
    finally:
        await engine.dispose()

    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        expired = await client.get(
            f"/api/v1/units/{ids['unit_published']}/contact-request",
            headers=student2,
        )
        assert expired.status_code == 404


async def test_contact_request_uses_configured_daily_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_jwks_cache()
    base_url = Settings().database_url
    await _postgres_or_skip(base_url)
    ids = await _seed(base_url)

    engine, session_maker = create_engine_and_sessionmaker(base_url)
    try:
        async with session_maker() as session, session.begin():
            now = utcnow()
            for _ in range(2):
                session.add(
                    ContactRequest(
                        student_id=ids["student3"],
                        agent_id=ids["agent1"],
                        unit_id=ids["unit_cap_a"],
                        share_phone=False,
                        status="new",
                        created_at=now,
                    )
                )
    finally:
        await engine.dispose()

    private_key, jwks_payload = _generate_rsa_jwk_pair()
    monkeypatch.setattr("jwt.jwks_client.PyJWKClient.fetch_data", lambda self: jwks_payload)
    student3 = {"Authorization": f"Bearer {_sign_token(private_key, sub='p2_student_3')}"}

    settings = Settings(
        database_url=base_url,
        clerk_jwks_url="https://clerk.test/.well-known/jwks.json",
        clerk_issuer="https://clerk.test",
        contact_requests_enabled=True,
        daily_contact_limit=2,
    )
    app = create_app(settings=settings)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        limited = await client.post(
            f"/api/v1/units/{ids['unit_cap_b']}/contact-request",
            headers=student3,
            json={},
        )
        assert limited.status_code == 429
        assert limited.json()["code"] == "DAILY_LIMIT_REACHED"
        assert limited.json()["details"] == {"limit": 2}
