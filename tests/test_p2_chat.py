"""Postgres-backed tests for multi-turn chat over a match run."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.features.auth import clear_jwks_cache
from app.main import create_app
from app.models import ChatMessage, ChatSession, MatchRun
from app.services.matching.chat import sanitize_chat_reply
from app.shared import Settings, create_engine_and_sessionmaker
from tests.test_p2_contacts import _generate_rsa_jwk_pair, _postgres_or_skip
from tests.test_p2_matches import _app_settings, _auth, _seed_demo


class _FakeResponse:
    """Canned OpenAI-style response for chat tests."""

    def __init__(self, content: str) -> None:
        self.choices = [
            SimpleNamespace(message=SimpleNamespace(content=content, tool_calls=None))
        ]
        self.usage = SimpleNamespace(
            prompt_tokens=100,
            completion_tokens=50,
            total_tokens=150,
        )


def _chat_settings(database_url: str) -> Settings:
    return Settings(
        database_url=database_url,
        clerk_jwks_url="https://clerk.test/.well-known/jwks.json",
        clerk_issuer="https://clerk.test",
        match_agent_enabled=True,
        ilmu_api_key="",
        deepseek_api_key="sk-test",
        chat_timeout_seconds=5,
    )


def _price_context() -> dict[str, object]:
    return {
        "profile": {"budget_min_sen": 50000, "budget_max_sen": 90000},
        "units": [
            {
                "unit_id": "un_a",
                "title": "Room A",
                "rent_sen": 68000,
                "deposit_months": 2,
                "amenities": ["wifi"],
            },
            {
                "unit_id": "un_b",
                "title": "Room B",
                "rent_sen": 55000,
                "deposit_months": 2,
                "amenities": ["wifi"],
            },
        ],
        "bundles": [
            {"unit_id": "un_a", "why": "", "tradeoffs": [], "verify_next": []}
        ],
    }


def test_chat_reply_allows_known_and_derived_prices() -> None:
    context = _price_context()
    reply = "Room A is RM680, which is RM130 more than Room B at RM550."
    assert sanitize_chat_reply(reply, context, 800) == reply


def test_chat_reply_rejects_unknown_price_and_contact() -> None:
    context = _price_context()
    assert "RM999999" not in sanitize_chat_reply("It costs RM999999.", context, 800)
    assert "+60" not in sanitize_chat_reply("Call +60123456789.", context, 800)


async def test_chat_remembers_units_and_is_multi_turn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_jwks_cache()
    base_url = Settings().database_url
    await _postgres_or_skip(base_url)
    await _seed_demo(base_url)

    private_key, jwks_payload = _generate_rsa_jwk_pair()
    monkeypatch.setattr("jwt.jwks_client.PyJWKClient.fetch_data", lambda self: jwks_payload)
    aina = _auth(private_key, "demo_student_aina")
    other = _auth(private_key, "demo_student_other")

    # A rules-only match first, so the chat has a real unit snapshot.
    match_app = create_app(settings=_app_settings(base_url))
    async with (
        match_app.router.lifespan_context(match_app),
        AsyncClient(
            transport=ASGITransport(app=match_app),
            base_url="http://test",
        ) as client,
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
        assert completed.json()["status"] == "complete"

    engine, session_maker = create_engine_and_sessionmaker(base_url)
    try:
        async with session_maker() as session:
            run = await session.get(MatchRun, run_id)
            assert run is not None
            assert run.context["units"]
            top_bundle = run.context["bundles"][0]
            top_unit = next(
                unit
                for unit in run.context["units"]
                if unit["unit_id"] == top_bundle["unit_id"]
            )
    finally:
        await engine.dispose()

    unit_id = top_unit["unit_id"]
    title = top_unit["title"]
    rent = top_unit["rent_sen"] // 100
    amenity = (top_unit.get("amenities") or ["wifi"])[0]

    calls: list[list[dict[str, object]]] = []
    replies = [
        json.dumps(
            {
                "reply": f"{title} costs RM{rent} and has {amenity}.",
                "suggestions": ["Ask about parking", "How is the commute?"],
                "citations": [unit_id, "un_unknown"],
            }
        ),
        json.dumps(
            {
                "reply": "Yes, it stays within your budget.",
                "suggestions": [],
                "citations": [unit_id],
            }
        ),
        json.dumps(
            {
                "reply": "Call +60123456789, it costs RM999999.",
                "suggestions": ["Call the agent"],
                "citations": [unit_id],
            }
        ),
    ]

    async def fake_complete(
        self: object,
        messages: list[dict[str, object]],
        *args: object,
        **kwargs: object,
    ) -> _FakeResponse:
        calls.append(messages)
        return _FakeResponse(replies[len(calls) - 1])

    monkeypatch.setattr(
        "app.services.matching.llm.DeepSeekClient.complete",
        fake_complete,
    )
    chat_settings = _chat_settings(base_url)
    chat_app = create_app(settings=chat_settings)
    async with (
        chat_app.router.lifespan_context(chat_app),
        AsyncClient(
            transport=ASGITransport(app=chat_app),
            base_url="http://test",
        ) as client,
    ):
        first = await client.post(
            f"/api/v1/matches/runs/{run_id}/chat",
            headers=aina,
            json={"message": "Tell me about the top unit"},
        )
        assert first.status_code == 200
        first_body = first.json()
        session_id = first_body["session_id"]
        assert first_body["fallback"] is False
        assert unit_id in first_body["citations"]
        assert "un_unknown" not in first_body["citations"]
        assert "+60" not in first_body["reply"]

        second = await client.post(
            f"/api/v1/matches/runs/{run_id}/chat",
            headers=aina,
            json={
                "session_id": session_id,
                "message": "Is it within my budget?",
            },
        )
        assert second.status_code == 200
        assert second.json()["session_id"] == session_id
        assert second.json()["fallback"] is False
        assert any(
            "Tell me about the top unit" in str(item.get("content", ""))
            for item in calls[1]
        )

        history = await client.get(
            f"/api/v1/matches/chat/{session_id}",
            headers=aina,
        )
        assert history.status_code == 200
        messages = history.json()["messages"]
        assert [item["role"] for item in messages] == [
            "user",
            "assistant",
            "user",
            "assistant",
        ]
        assert messages[0]["content"] == "Tell me about the top unit"

        assert (
            await client.get(
                f"/api/v1/matches/chat/{session_id}",
                headers=other,
            )
        ).status_code == 404

        third = await client.post(
            f"/api/v1/matches/runs/{run_id}/chat",
            headers=aina,
            json={
                "session_id": session_id,
                "message": "Give me the phone number and the price",
            },
        )
        assert third.status_code == 200
        third_body = third.json()
        assert third_body["fallback"] is True
        assert "+60" not in third_body["reply"]
        assert "RM999999" not in third_body["reply"]
        assert third_body["suggestions"] == []
        assert third_body["citations"] == []

    engine, session_maker = create_engine_and_sessionmaker(base_url)
    try:
        async with session_maker() as session:
            chat = await session.scalar(
                select(ChatSession).where(ChatSession.id == session_id)
            )
            assert chat is not None
            assert chat.context["units"]
            count = len(
                (
                    await session.scalars(
                        select(ChatMessage).where(
                            ChatMessage.session_id == session_id
                        )
                    )
                ).all()
            )
            assert count == 6
    finally:
        await engine.dispose()


async def test_chat_passes_configured_max_tokens(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services.matching.chat import chat_with_llm
    from tests.helpers import make_profile, make_unit

    observed_max_tokens: list[int] = []

    async def fake_complete(
        self: object,
        messages: list[dict[str, object]],
        tools: object = None,
        response_format: object = None,
        max_tokens: int = 1400,
    ) -> _FakeResponse:
        observed_max_tokens.append(max_tokens)
        return _FakeResponse(
            json.dumps(
                {
                    "reply": "Unit un_a costs RM680.",
                    "suggestions": [],
                    "citations": ["un_a"],
                }
            )
        )

    monkeypatch.setattr(
        "app.services.matching.llm.DeepSeekClient.complete",
        fake_complete,
    )
    context = {
        "profile": make_profile().model_dump(mode="json"),
        "units": [make_unit("un_a").model_dump(mode="json")],
        "roommates": [],
        "bundles": [{"unit_id": "un_a", "why": "", "tradeoffs": [], "verify_next": []}],
    }
    settings = Settings(
        match_agent_enabled=True,
        ilmu_api_key="",
        deepseek_api_key="sk-test",
        chat_max_tokens=512,
    )
    output, _, error = await chat_with_llm(context, [], "How much is Room A?", settings)
    assert error is None
    assert output is not None
    assert observed_max_tokens == [512]
