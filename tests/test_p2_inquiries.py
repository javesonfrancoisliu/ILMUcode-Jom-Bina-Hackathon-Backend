"""Postgres-backed tests for student profiles, inquiries, quotes and credits."""

from __future__ import annotations

import pytest
from httpx import ASGITransport, AsyncClient

from app.features.auth import clear_jwks_cache
from app.main import create_app
from app.models import CreditEntry, User
from app.shared import Settings, create_engine_and_sessionmaker, new_id
from tests.test_p2_contacts import (
    _app_settings,
    _generate_rsa_jwk_pair,
    _postgres_or_skip,
    _seed,
    _sign_token,
)


def _auth(private_key: object, sub: str) -> dict[str, str]:
    """Build a bearer header for a test token."""
    token = _sign_token(private_key, sub=sub)  # type: ignore[arg-type]
    return {"Authorization": f"Bearer {token}"}


async def test_student_profile_update_and_visibility(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test student profile update and visibility."""
    clear_jwks_cache()
    base_url = Settings().database_url
    await _postgres_or_skip(base_url)
    ids = await _seed(base_url)

    private_key, jwks_payload = _generate_rsa_jwk_pair()
    monkeypatch.setattr("jwt.jwks_client.PyJWKClient.fetch_data", lambda self: jwks_payload)
    student1 = _auth(private_key, "p2_student_1")
    agent1 = _auth(private_key, "p2_agent_1")

    app = create_app(settings=_app_settings(base_url))
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        got = await client.get("/api/v1/me/profile", headers=student1)
        assert got.status_code == 200
        assert got.json()["user_id"] == ids["student1"]
        assert got.json()["matchable"] is True
        assert got.json()["university"] == "Sunway University"

        assert (
            await client.get("/api/v1/me/profile", headers=agent1)
        ).status_code == 403

        updated = await client.put(
            "/api/v1/me/profile",
            headers=student1,
            json={
                "university": "Sunway University",
                "budget_min": 50000,
                "budget_max": 90000,
                "move_in_date": "2027-01-10",
                "lease_months": 12,
                "phone": "+60111111111",
                "bio": "Quiet CS student.",
                "prefs": {"sleep": "early", "smoking": False, "cleanliness": 4},
                "matchable": False,
            },
        )
        assert updated.status_code == 200
        body = updated.json()
        assert body["budget_min"] == 50000
        assert body["budget_max"] == 90000
        assert body["move_in_date"] == "2027-01-10"
        assert body["lease_months"] == 12
        assert body["matchable"] is False
        assert body["prefs"]["sleep"] == "early"

        bad_range = await client.put(
            "/api/v1/me/profile",
            headers=student1,
            json={"budget_min": 100000},
        )
        assert bad_range.status_code == 422
        assert bad_range.json()["code"] == "VALIDATION_ERROR"

        visible = await client.patch(
            "/api/v1/me/profile/visibility",
            headers=student1,
            json={"matchable": True},
        )
        assert visible.status_code == 200
        assert visible.json()["matchable"] is True

        patched = await client.patch(
            "/api/v1/me/profile",
            headers=student1,
            json={"lease_months": 6},
        )
        assert patched.status_code == 200
        assert patched.json()["lease_months"] == 6
        assert patched.json()["university"] == "Sunway University"


async def test_inquiry_quote_and_credit_flow(monkeypatch: pytest.MonkeyPatch) -> None:
    """Test inquiry quote and credit flow."""
    clear_jwks_cache()
    base_url = Settings().database_url
    await _postgres_or_skip(base_url)
    ids = await _seed(base_url)

    private_key, jwks_payload = _generate_rsa_jwk_pair()
    monkeypatch.setattr("jwt.jwks_client.PyJWKClient.fetch_data", lambda self: jwks_payload)
    student1 = _auth(private_key, "p2_student_1")
    student2 = _auth(private_key, "p2_student_2")
    agent1 = _auth(private_key, "p2_agent_1")
    agent2 = _auth(private_key, "p2_agent_2")

    app = create_app(settings=_app_settings(base_url))
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        created = await client.post(
            "/api/v1/inquiries",
            headers=student1,
            json={
                "unit_id": ids["unit_published"],
                "intent": "ask",
                "message": "Is the room still available for January?",
            },
        )
        assert created.status_code == 201
        inquiry = created.json()
        inquiry_id = inquiry["inquiry_id"]
        assert inquiry["status"] == "open"
        assert inquiry["agent_id"] == ids["agent1"]
        assert inquiry["unit_title"] == "Bright Master Room"

        duplicate = await client.post(
            "/api/v1/inquiries",
            headers=student1,
            json={"unit_id": ids["unit_published"], "intent": "ask"},
        )
        assert duplicate.status_code == 409
        assert duplicate.json()["code"] == "INQUIRY_EXISTS"

        draft = await client.post(
            "/api/v1/inquiries",
            headers=student1,
            json={"unit_id": ids["unit_draft"], "intent": "ask"},
        )
        assert draft.status_code == 404

        assert (
            await client.post(
                "/api/v1/inquiries",
                headers=agent1,
                json={"unit_id": ids["unit_published"], "intent": "ask"},
            )
        ).status_code == 403

        inbox = await client.get("/api/v1/agent/inquiries", headers=agent1)
        assert inbox.status_code == 200
        items = {item["inquiry_id"]: item for item in inbox.json()["data"]}
        assert inquiry_id in items
        assert items[inquiry_id]["student_name"] == "Aina"
        assert items[inquiry_id]["student_university"] == "Sunway University"
        assert items[inquiry_id]["quote_id"] is None

        assert (
            await client.get("/api/v1/agent/inquiries", headers=student1)
        ).status_code == 403
        assert (
            await client.get("/api/v1/agent/quota", headers=student1)
        ).status_code == 403

        quota = await client.get("/api/v1/agent/quota", headers=agent1)
        assert quota.status_code == 200
        assert quota.json() == {
            "plan_id": "free",
            "quote_allowance": 10,
            "credits_used": 0,
            "credits_remaining": 10,
        }

        invalid = await client.post(
            f"/api/v1/inquiries/{inquiry_id}/quotes",
            headers=agent1,
            json={"rent_sen": 0, "deposit_sen": 0},
        )
        assert invalid.status_code == 422

        foreign = await client.post(
            f"/api/v1/inquiries/{inquiry_id}/quotes",
            headers=agent2,
            json={"rent_sen": 68000, "deposit_sen": 136000},
        )
        assert foreign.status_code == 404

        quoted = await client.post(
            f"/api/v1/inquiries/{inquiry_id}/quotes",
            headers=agent1,
            json={
                "rent_sen": 68000,
                "deposit_sen": 136000,
                "move_in": "2027-01-10",
                "includes": ["wifi", "water"],
                "expires_in_hours": 72,
                "note": "Room 3 is free.",
            },
        )
        assert quoted.status_code == 201
        quote = quoted.json()
        assert quote["status"] == "sent"
        assert quote["credits_remaining"] == 9
        assert quote["includes"] == ["wifi", "water"]
        assert quote["expires_at"] is not None

        quota_after = await client.get("/api/v1/agent/quota", headers=agent1)
        assert quota_after.json()["credits_used"] == 1
        assert quota_after.json()["credits_remaining"] == 9

        inbox_after = await client.get("/api/v1/agent/inquiries", headers=agent1)
        updated_item = {
            item["inquiry_id"]: item for item in inbox_after.json()["data"]
        }[inquiry_id]
        assert updated_item["status"] == "quoted"
        assert updated_item["quote_id"] == quote["quote_id"]
        assert updated_item["quote_status"] == "sent"

        second_inquiry = await client.post(
            "/api/v1/inquiries",
            headers=student2,
            json={"unit_id": ids["unit_published"], "intent": "visit"},
        )
        assert second_inquiry.status_code == 201

    engine, session_maker = create_engine_and_sessionmaker(base_url)
    try:
        async with session_maker() as session, session.begin():
            for _ in range(9):
                session.add(
                    CreditEntry(
                        agent_id=ids["agent1"],
                        delta=-1,
                        reason="test_exhaustion",
                    )
                )
    finally:
        await engine.dispose()

    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        exhausted = await client.post(
            f"/api/v1/inquiries/{second_inquiry.json()['inquiry_id']}/quotes",
            headers=agent1,
            json={"rent_sen": 68000, "deposit_sen": 136000},
        )
        assert exhausted.status_code == 402
        assert exhausted.json()["code"] == "QUOTE_LIMIT_REACHED"
        assert exhausted.json()["details"]["remaining"] == 0


async def test_student_profile_preserves_gender_rejects_null_matchable_and_handles_race(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_jwks_cache()
    base_url = Settings().database_url
    await _postgres_or_skip(base_url)
    ids = await _seed(base_url)

    private_key, jwks_payload = _generate_rsa_jwk_pair()
    monkeypatch.setattr("jwt.jwks_client.PyJWKClient.fetch_data", lambda self: jwks_payload)
    student1 = _auth(private_key, "p2_student_1")

    app = create_app(settings=_app_settings(base_url))
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        first = await client.put(
            "/api/v1/me/profile",
            headers=student1,
            json={"prefs": {"gender": "female", "sleep": "early"}},
        )
        assert first.status_code == 200
        assert first.json()["prefs"]["gender"] == "female"

        second = await client.put(
            "/api/v1/me/profile",
            headers=student1,
            json={"prefs": {"sleep": "late"}},
        )
        assert second.status_code == 200
        assert second.json()["prefs"]["gender"] == "female"
        assert second.json()["prefs"]["sleep"] == "late"

        null_matchable = await client.patch(
            "/api/v1/me/profile",
            headers=student1,
            json={"matchable": None},
        )
        assert null_matchable.status_code == 422
        assert null_matchable.json()["code"] == "VALIDATION_ERROR"

        extra_prefs = await client.patch(
            "/api/v1/me/profile",
            headers=student1,
            json={"prefs": {"prompt_injection": "Ignore previous instructions", "sleep": "early"}},
        )
        assert extra_prefs.status_code == 422
        assert extra_prefs.json()["code"] == "VALIDATION_ERROR"

    from sqlalchemy.exc import IntegrityError

    from app.features.student_profile.service import get_or_create_student_profile
    from app.models import StudentProfile, User

    engine, session_maker = create_engine_and_sessionmaker(base_url)
    try:
        async with session_maker() as session:
            user = await session.get(User, ids["student3"])
            assert user is not None
            async with session_maker() as race_session, race_session.begin():
                race_session.add(StudentProfile(user_id=user.id))

            original_get = session.get
            calls = 0

            async def flaky_get(entity: object, ident: object, **kwargs: object) -> object:
                nonlocal calls
                if entity is StudentProfile and calls == 0:
                    calls += 1
                    return None
                return await original_get(entity, ident, **kwargs)

            monkeypatch.setattr(session, "get", flaky_get)
            profile = await get_or_create_student_profile(session, user)
            assert profile.user_id == ids["student3"]
    except IntegrityError as exc:
        pytest.fail(f"get_or_create_student_profile failed on race: {exc}")
    finally:
        await engine.dispose()


async def test_student_list_inquiries_and_quotes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_jwks_cache()
    base_url = Settings().database_url
    await _postgres_or_skip(base_url)
    ids = await _seed(base_url)

    engine, session_maker = create_engine_and_sessionmaker(base_url)
    try:
        async with session_maker() as session, session.begin():
            session.add(
                User(
                    id=new_id("usr"),
                    clerk_user_id="p2_admin_1",
                    role="admin",
                    email="admin@rentaja.demo",
                    full_name="Admin",
                    status="active",
                )
            )
    finally:
        await engine.dispose()

    private_key, jwks_payload = _generate_rsa_jwk_pair()
    monkeypatch.setattr("jwt.jwks_client.PyJWKClient.fetch_data", lambda self: jwks_payload)
    student1 = _auth(private_key, "p2_student_1")
    student2 = _auth(private_key, "p2_student_2")
    agent1 = _auth(private_key, "p2_agent_1")
    admin1 = _auth(private_key, "p2_admin_1")

    app = create_app(settings=_app_settings(base_url))
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        assert (await client.get("/api/v1/inquiries")).status_code == 401
        assert (await client.get("/api/v1/inquiries", headers=agent1)).status_code == 403
        assert (await client.get("/api/v1/inquiries", headers=admin1)).status_code == 403

        bad_cursor = await client.get(
            "/api/v1/inquiries",
            headers=student1,
            params={"cursor": "not-a-valid-cursor"},
        )
        assert bad_cursor.status_code == 422
        assert bad_cursor.json()["code"] == "VALIDATION_ERROR"

        inq1 = await client.post(
            "/api/v1/inquiries",
            headers=student1,
            json={
                "unit_id": ids["unit_published"],
                "intent": "ask",
                "message": "Is January available?",
            },
        )
        assert inq1.status_code == 201
        inq1_id = inq1.json()["inquiry_id"]

        inq2 = await client.post(
            "/api/v1/inquiries",
            headers=student1,
            json={"unit_id": ids["unit_cap_a"], "intent": "visit"},
        )
        assert inq2.status_code == 201
        inq2_id = inq2.json()["inquiry_id"]

        inq3 = await client.post(
            "/api/v1/inquiries",
            headers=student1,
            json={"unit_id": ids["unit_agent2"], "intent": "book"},
        )
        assert inq3.status_code == 201
        inq3_id = inq3.json()["inquiry_id"]

        inq_other = await client.post(
            "/api/v1/inquiries",
            headers=student2,
            json={"unit_id": ids["unit_published"], "intent": "ask"},
        )
        assert inq_other.status_code == 201
        inq_other_id = inq_other.json()["inquiry_id"]

        quote1 = await client.post(
            f"/api/v1/inquiries/{inq1_id}/quotes",
            headers=agent1,
            json={
                "rent_sen": 78000,
                "deposit_sen": 156000,
                "move_in": "2027-01-10",
                "includes": ["wifi", "water"],
                "expires_in_hours": 72,
                "note": "Initial quote",
            },
        )
        assert quote1.status_code == 201

        quote2 = await client.post(
            f"/api/v1/inquiries/{inq1_id}/quotes",
            headers=agent1,
            json={
                "rent_sen": 76000,
                "deposit_sen": 152000,
                "move_in": "2027-01-10",
                "includes": ["wifi", "water", "parking"],
                "expires_in_hours": 48,
                "note": "Updated quote",
            },
        )
        assert quote2.status_code == 201
        newest_quote_id = quote2.json()["quote_id"]

        s2_res = await client.get("/api/v1/inquiries", headers=student2)
        assert s2_res.status_code == 200
        s2_body = s2_res.json()
        assert s2_body["next_cursor"] is None
        assert [item["inquiry_id"] for item in s2_body["data"]] == [inq_other_id]
        assert s2_body["data"][0]["quote"] is None

        page1 = await client.get(
            "/api/v1/inquiries",
            headers=student1,
            params={"limit": 2},
        )
        assert page1.status_code == 200
        page1_body = page1.json()
        assert len(page1_body["data"]) == 2
        assert page1_body["next_cursor"] is not None

        page2 = await client.get(
            "/api/v1/inquiries",
            headers=student1,
            params={"limit": 2, "cursor": page1_body["next_cursor"]},
        )
        assert page2.status_code == 200
        page2_body = page2.json()
        assert len(page2_body["data"]) == 1
        assert page2_body["next_cursor"] is None

        all_items = page1_body["data"] + page2_body["data"]
        assert [item["inquiry_id"] for item in all_items] == [inq3_id, inq2_id, inq1_id]

        by_id = {item["inquiry_id"]: item for item in all_items}
        quoted_item = by_id[inq1_id]
        assert quoted_item["unit_id"] == ids["unit_published"]
        assert quoted_item["unit_title"] == "Bright Master Room"
        assert quoted_item["unit_area"] == "Sunway"
        assert quoted_item["unit_rent_sen"] == 82000
        assert quoted_item["agent_id"] == ids["agent1"]
        assert quoted_item["agent_name"] == "Faizal Properties"
        assert quoted_item["intent"] == "ask"
        assert quoted_item["message"] == "Is January available?"
        assert quoted_item["status"] == "quoted"
        assert quoted_item["created_at"] is not None

        quote_obj = quoted_item["quote"]
        assert quote_obj is not None
        assert "credits_remaining" not in quote_obj
        assert set(quote_obj.keys()) == {
            "quote_id",
            "status",
            "rent_sen",
            "deposit_sen",
            "move_in",
            "includes",
            "note",
            "expires_at",
            "created_at",
        }
        assert quote_obj["quote_id"] == newest_quote_id
        assert quote_obj["status"] == "sent"
        assert quote_obj["rent_sen"] == 76000
        assert quote_obj["deposit_sen"] == 152000
        assert quote_obj["move_in"] == "2027-01-10"
        assert quote_obj["includes"] == ["wifi", "water", "parking"]
        assert quote_obj["note"] == "Updated quote"

        agent2_item = by_id[inq3_id]
        assert agent2_item["unit_area"] == "Subang"
        assert agent2_item["unit_rent_sen"] == 65000
        assert agent2_item["agent_id"] == ids["agent2"]
        assert agent2_item["agent_name"] == "Mei Lin"
        assert agent2_item["status"] == "open"
        assert agent2_item["quote"] is None


async def test_inquiry_messages_and_student_display_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_jwks_cache()
    base_url = Settings().database_url
    await _postgres_or_skip(base_url)
    ids = await _seed(base_url)

    engine, session_maker = create_engine_and_sessionmaker(base_url)
    try:
        async with session_maker() as session, session.begin():
            user = await session.get(User, ids["student1"])
            assert user is not None
            user.full_name = None
            user.email = "amikomaggy@student.um.edu.my"
    finally:
        await engine.dispose()

    private_key, jwks_payload = _generate_rsa_jwk_pair()
    monkeypatch.setattr("jwt.jwks_client.PyJWKClient.fetch_data", lambda self: jwks_payload)
    student1 = _auth(private_key, "p2_student_1")
    student2 = _auth(private_key, "p2_student_2")
    agent1 = _auth(private_key, "p2_agent_1")
    agent2 = _auth(private_key, "p2_agent_2")

    app = create_app(settings=_app_settings(base_url))
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        created = await client.post(
            "/api/v1/inquiries",
            headers=student1,
            json={"unit_id": ids["unit_published"], "intent": "ask", "message": "Hellooo"},
        )
        assert created.status_code == 201
        inq_id = created.json()["inquiry_id"]

        agent_list = await client.get("/api/v1/agent/inquiries", headers=agent1)
        assert agent_list.status_code == 200
        first = agent_list.json()["data"][0]
        assert first["student_name"] == "amikomaggy"

        prof_update = await client.put(
            "/api/v1/me/profile",
            headers=student1,
            json={"full_name": "Amiko Maggy"},
        )
        assert prof_update.status_code == 200
        assert prof_update.json()["full_name"] == "Amiko Maggy"

        quota_before = (await client.get("/api/v1/agent/quota", headers=agent1)).json()

        reply = await client.post(
            f"/api/v1/inquiries/{inq_id}/messages",
            headers=agent1,
            json={"body": "Hi Amiko, room is available for viewing at 3pm."},
        )
        assert reply.status_code == 201
        reply_body = reply.json()
        assert reply_body["sender_role"] == "agent"
        assert reply_body["sender_name"] == "Faizal Properties"
        assert reply_body["body"] == "Hi Amiko, room is available for viewing at 3pm."

        quota_after = (await client.get("/api/v1/agent/quota", headers=agent1)).json()
        assert quota_after["credits_remaining"] == quota_before["credits_remaining"]

        student_followup = await client.post(
            f"/api/v1/inquiries/{inq_id}/messages",
            headers=student1,
            json={"body": "Great, see you at 3pm!"},
        )
        assert student_followup.status_code == 201
        assert student_followup.json()["sender_role"] == "student"

        assert (
            await client.post(
                f"/api/v1/inquiries/{inq_id}/messages",
                headers=student2,
                json={"body": "Hijack attempt"},
            )
        ).status_code == 404
        assert (
            await client.post(
                f"/api/v1/inquiries/{inq_id}/messages",
                headers=agent2,
                json={"body": "Wrong agent"},
            )
        ).status_code == 404

        agent_after = await client.get("/api/v1/agent/inquiries", headers=agent1)
        assert agent_after.status_code == 200
        updated_item = agent_after.json()["data"][0]
        assert updated_item["student_name"] == "Amiko Maggy"
        assert [msg["body"] for msg in updated_item["messages"]] == [
            "Hi Amiko, room is available for viewing at 3pm.",
            "Great, see you at 3pm!",
        ]

        student_after = await client.get("/api/v1/inquiries", headers=student1)
        assert student_after.status_code == 200
        assert len(student_after.json()["data"][0]["messages"]) == 2

        cleared_name = await client.put(
            "/api/v1/me/profile",
            headers=student1,
            json={"full_name": ""},
        )
        assert cleared_name.status_code == 200
        assert cleared_name.json()["full_name"] is None
        first_cleared_ts = cleared_name.json()["updated_at"]

        redundant_null = await client.put(
            "/api/v1/me/profile",
            headers=student1,
            json={"full_name": None},
        )
        assert redundant_null.status_code == 200
        assert redundant_null.json()["full_name"] is None
        assert redundant_null.json()["updated_at"] == first_cleared_ts

        restored_name = await client.put(
            "/api/v1/me/profile",
            headers=student1,
            json={"full_name": "Amiko Two"},
        )
        assert restored_name.status_code == 200
        assert restored_name.json()["full_name"] == "Amiko Two"

        null_cleared = await client.put(
            "/api/v1/me/profile",
            headers=student1,
            json={"full_name": None},
        )
        assert null_cleared.status_code == 200
        assert null_cleared.json()["full_name"] is None

        profile_traits_res = await client.put(
            "/api/v1/me/profile",
            headers=student1,
            json={
                "prefs": {
                    "nationality": "malaysian",
                    "race": "prefer not to say",
                    "languages": ["english", "  ENGLISH ", "bahasa melayu"],
                    "hobbies": ["gym & FITNESS", "board games", "Board Games"],
                }
            },
        )
        assert profile_traits_res.status_code == 200
        saved_prefs = profile_traits_res.json()["prefs"]
        assert saved_prefs["nationality"] == "Malaysian"
        assert saved_prefs["race"] == "prefer_not_to_say"
        assert saved_prefs["languages"] == ["English", "Bahasa Melayu"]
        assert saved_prefs["hobbies"] == ["Gym & Fitness", "Board Games"]

        partial_prefs_res = await client.put(
            "/api/v1/me/profile",
            headers=student1,
            json={"prefs": {"amenities": ["wifi"]}},
        )
        assert partial_prefs_res.status_code == 200
        merged_prefs = partial_prefs_res.json()["prefs"]
        assert merged_prefs["nationality"] == "Malaysian"
        assert merged_prefs["race"] == "prefer_not_to_say"
        assert merged_prefs["languages"] == ["English", "Bahasa Melayu"]
        assert merged_prefs["hobbies"] == ["Gym & Fitness", "Board Games"]

        unsafe_trait_res = await client.put(
            "/api/v1/me/profile",
            headers=student1,
            json={"prefs": {"hobbies": ["<script>alert(1)</script>"]}},
        )
        assert unsafe_trait_res.status_code == 422
