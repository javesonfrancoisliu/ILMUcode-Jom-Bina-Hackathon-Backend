from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from app.services.matching.agent import rank_with_llm
from app.services.matching.chat import chat_with_llm
from app.services.matching.llm import (
    DeepSeekClient,
    ILMUClient,
    configured_client_types,
    format_llm_error,
)
from app.services.matching.scoring import rank_roommates, rank_units
from app.shared.config import Settings
from tests.helpers import make_profile, roommate_set, unit_set


class _FakeResponse:
    def __init__(self, content: str, prompt: int = 10, completion: int = 20) -> None:
        self.choices = [
            SimpleNamespace(message=SimpleNamespace(content=content, tool_calls=None))
        ]
        self.usage = SimpleNamespace(
            prompt_tokens=prompt,
            completion_tokens=completion,
            total_tokens=prompt + completion,
        )


def _valid_match_payload() -> dict[str, object]:
    def bundle(unit_id: str) -> dict[str, object]:
        return {
            "unit_id": unit_id,
            "roommate_ids": ["stu_nurul", "stu_priya"],
            "unit_fit": 85,
            "roommate_fit": 80,
            "score": 83,
            "why": "Within budget and close to campus.",
            "tradeoffs": ["Shared bathroom"],
            "verify_next": ["Check parking"],
            "score_breakdown": {"budget": 85},
        }

    return {
        "bundles": [bundle("un_close"), bundle("un_cheap"), bundle("un_far")],
        "missing_info": [],
    }


def _chat_context() -> dict[str, object]:
    profile = make_profile()
    units = rank_units(profile, unit_set(), 8)
    roommates = rank_roommates(profile, roommate_set(), 12)
    return {
        "profile": profile.model_dump(mode="json"),
        "units": [unit.public() for unit in units],
        "roommates": [roommate.public() for roommate in roommates],
        "bundles": [],
    }


def test_ilmu_settings_defaults_and_configured_clients_order() -> None:
    both = Settings(ilmu_api_key="sk-ilmu", deepseek_api_key="sk-ds")
    assert both.ilmu_base_url == "https://api.ilmu.ai/v1"
    assert both.ilmu_model == "ilmu-glm-5.3"
    assert both.deepseek_base_url == "https://api.deepseek.com"
    assert both.deepseek_model == "deepseek-chat"
    assert both.llm_enabled is True
    assert configured_client_types(both) == [ILMUClient, DeepSeekClient]

    ilmu_only = Settings(ilmu_api_key="sk-ilmu", deepseek_api_key="")
    assert ilmu_only.llm_enabled is True
    assert configured_client_types(ilmu_only) == [ILMUClient]

    ds_only = Settings(ilmu_api_key="", deepseek_api_key="sk-ds")
    assert ds_only.llm_enabled is True
    assert configured_client_types(ds_only) == [DeepSeekClient]

    disabled = Settings(
        ilmu_api_key="sk-ilmu",
        deepseek_api_key="sk-ds",
        match_agent_enabled=False,
    )
    assert disabled.llm_enabled is False
    assert configured_client_types(disabled) == []


@pytest.mark.asyncio
async def test_rank_with_llm_uses_ilmu_first_without_calling_deepseek(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    async def fake_ilmu(self: object, *args: object, **kwargs: object) -> _FakeResponse:
        calls.append("ilmu")
        return _FakeResponse(json.dumps(_valid_match_payload()))

    async def fake_ds(self: object, *args: object, **kwargs: object) -> _FakeResponse:
        calls.append("deepseek")
        raise AssertionError("DeepSeek should not be called when ILMU succeeds")

    monkeypatch.setattr(ILMUClient, "complete", fake_ilmu)
    monkeypatch.setattr(DeepSeekClient, "complete", fake_ds)

    settings = Settings(
        ilmu_api_key="sk-ilmu",
        deepseek_api_key="sk-ds",
        match_agent_enabled=True,
        match_timeout_seconds=5,
    )
    profile = make_profile()
    output, usage, reason = await rank_with_llm(
        profile,
        rank_units(profile, unit_set(), 8),
        rank_roommates(profile, roommate_set(), 12),
        settings,
    )

    assert reason is None
    assert output is not None
    assert len(output.bundles) == 3
    assert usage["total_tokens"] == 30
    assert calls == ["ilmu"]


@pytest.mark.asyncio
async def test_rank_with_llm_falls_back_to_deepseek_when_ilmu_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    async def failing_ilmu(self: object, *args: object, **kwargs: object) -> _FakeResponse:
        calls.append("ilmu")
        raise RuntimeError("ILMU upstream 503")

    async def healthy_ds(self: object, *args: object, **kwargs: object) -> _FakeResponse:
        calls.append("deepseek")
        return _FakeResponse(json.dumps(_valid_match_payload()), prompt=12, completion=18)

    monkeypatch.setattr(ILMUClient, "complete", failing_ilmu)
    monkeypatch.setattr(DeepSeekClient, "complete", healthy_ds)

    settings = Settings(
        ilmu_api_key="sk-ilmu",
        deepseek_api_key="sk-ds",
        match_agent_enabled=True,
        match_timeout_seconds=5,
    )
    profile = make_profile()
    output, usage, reason = await rank_with_llm(
        profile,
        rank_units(profile, unit_set(), 8),
        rank_roommates(profile, roommate_set(), 12),
        settings,
    )

    assert reason is None
    assert output is not None
    assert len(output.bundles) == 3
    assert usage["total_tokens"] == 30
    assert calls == ["ilmu", "deepseek"]


@pytest.mark.asyncio
async def test_chat_with_llm_falls_back_to_deepseek_when_ilmu_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    async def bad_ilmu(self: object, *args: object, **kwargs: object) -> _FakeResponse:
        calls.append("ilmu")
        return _FakeResponse("not json", prompt=5, completion=5)

    async def healthy_ds(self: object, *args: object, **kwargs: object) -> _FakeResponse:
        calls.append("deepseek")
        return _FakeResponse(
            json.dumps(
                {
                    "reply": "Unit un_close costs RM680 per month and includes wifi.",
                    "suggestions": ["Ask about deposit"],
                    "citations": ["un_close"],
                }
            ),
            prompt=20,
            completion=10,
        )

    monkeypatch.setattr(ILMUClient, "complete", bad_ilmu)
    monkeypatch.setattr(DeepSeekClient, "complete", healthy_ds)

    settings = Settings(
        ilmu_api_key="sk-ilmu",
        deepseek_api_key="sk-ds",
        match_agent_enabled=True,
        chat_timeout_seconds=5,
    )
    output, usage, reason = await chat_with_llm(
        _chat_context(),
        [],
        "How much is Room A?",
        settings,
    )

    assert reason is None
    assert output is not None
    assert "RM680" in output.reply
    assert output.citations == ["un_close"]
    assert calls == ["ilmu", "ilmu", "deepseek"]
    assert usage["total_tokens"] == 50


def test_format_llm_error_redacts_api_keys() -> None:
    err = RuntimeError("Incorrect API key provided: sk-secret1234567890abcdef")
    formatted = format_llm_error(err)
    assert "sk-secret1234567890abcdef" not in formatted
    assert "[REDACTED]" in formatted
    assert formatted.startswith("llm_error: RuntimeError:")


@pytest.mark.asyncio
async def test_rank_with_llm_falls_back_when_ilmu_returns_empty_bundles(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    async def empty_ilmu(self: object, *args: object, **kwargs: object) -> _FakeResponse:
        calls.append("ilmu")
        return _FakeResponse(json.dumps({"bundles": [], "missing_info": []}))

    async def healthy_ds(self: object, *args: object, **kwargs: object) -> _FakeResponse:
        calls.append("deepseek")
        return _FakeResponse(json.dumps(_valid_match_payload()))

    monkeypatch.setattr(ILMUClient, "complete", empty_ilmu)
    monkeypatch.setattr(DeepSeekClient, "complete", healthy_ds)

    settings = Settings(
        ilmu_api_key="sk-ilmu",
        deepseek_api_key="sk-ds",
        match_agent_enabled=True,
        match_timeout_seconds=5,
    )
    profile = make_profile()
    output, usage, reason = await rank_with_llm(
        profile,
        rank_units(profile, unit_set(), 8),
        rank_roommates(profile, roommate_set(), 12),
        settings,
    )

    assert reason is None
    assert output is not None
    assert len(output.bundles) == 3
    assert calls == ["ilmu", "ilmu", "deepseek"]
    assert usage["total_tokens"] == 90


@pytest.mark.asyncio
async def test_ilmu_and_deepseek_completion_kwargs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: list[dict[str, object]] = []

    async def fake_create(**kwargs: object) -> _FakeResponse:
        captured.append(dict(kwargs))
        return _FakeResponse("ok")

    settings = Settings(ilmu_api_key="sk-ilmu", deepseek_api_key="sk-ds")
    ilmu = ILMUClient(settings)
    ds = DeepSeekClient(settings)
    try:
        monkeypatch.setattr(ilmu.client.chat.completions, "create", fake_create)
        monkeypatch.setattr(ds.client.chat.completions, "create", fake_create)
        await ilmu.complete([{"role": "user", "content": "hi"}], max_tokens=900)
        await ds.complete([{"role": "user", "content": "hi"}], max_tokens=900)
    finally:
        await ilmu.close()
        await ds.close()

    assert captured[0]["reasoning_effort"] == "low"
    assert captured[0]["max_tokens"] == 1600
    assert "reasoning_effort" not in captured[1]
    assert captured[1]["max_tokens"] == 900
