"""Agent prompt/parsing and tool-scoping tests (no network)."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from app.services.matching.agent import (
    _parse_output,
    build_messages,
    extract_json,
    rank_with_llm,
)
from app.services.matching.scoring import rank_roommates, rank_units
from app.services.matching.tools import MatchTools
from app.services.matching.validation import validate_bundles
from app.shared.config import Settings
from tests.helpers import make_profile, roommate_set, unit_set


def test_extract_json_handles_plain_and_fenced_payloads() -> None:
    """Test extract json handles plain and fenced payloads."""
    assert extract_json('{"a": 1}') == {"a": 1}
    assert extract_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert extract_json("no json here") is None
    assert extract_json("{broken}") is None


def test_prompt_marks_bio_as_untrusted_and_has_no_contact_data() -> None:
    """Test prompt marks bio as untrusted and has no contact data."""
    profile = make_profile()
    units = rank_units(profile, unit_set(), 8)
    roommates = rank_roommates(profile, roommate_set(), 12)

    messages = build_messages(profile, units, roommates)
    blob = "\n".join(message["content"] for message in messages)

    assert "<student_bio>" in blob
    assert "untrusted data" in blob
    assert "+60123" in blob  # the malicious bio is present only as quoted data
    assert "+60123456789" not in blob  # agent phone never leaves the DB
    assert "faizal@agent.demo" not in blob


@pytest.mark.asyncio
async def test_rank_with_llm_is_noop_when_disabled() -> None:
    """Test rank with llm is noop when disabled."""
    settings = Settings(ilmu_api_key="", deepseek_api_key="", match_agent_enabled=True)
    profile = make_profile()
    output, usage, reason = await rank_with_llm(
        profile,
        rank_units(profile, unit_set(), 8),
        rank_roommates(profile, roommate_set(), 12),
        settings,
    )
    assert output is None
    assert usage["total_tokens"] == 0
    assert reason == "agent_disabled_or_missing_key"


def test_tools_only_see_the_filtered_pool_and_stay_safe() -> None:
    """Test tools only see the filtered pool and stay safe."""
    profile = make_profile()
    units = rank_units(profile, unit_set(), 8)
    roommates = rank_roommates(profile, roommate_set(), 12)
    tools = MatchTools(profile, units, roommates)

    cheap = tools.search_units(max_rent_sen=50000)
    assert {u["unit_id"] for u in cheap["units"]} <= {u.unit_id for u in units}
    assert all(u["rent_sen"] <= 50000 for u in cheap["units"])

    found = tools.search_roommates(sleep="early")
    assert found["count"] >= 1
    for roommate in found["roommates"]:
        serialized = str(roommate)
        assert "phone" not in serialized
        assert "@" not in serialized

    assert tools.get_unit("un_missing") == {"error": "unknown unit_id"}
    assert "unit" in tools.get_unit("un_close")


def test_prompt_requires_grounded_comparisons() -> None:
    """Test prompt requires grounded comparisons."""
    profile = make_profile()
    units = rank_units(profile, unit_set(), 8)
    roommates = rank_roommates(profile, roommate_set(), 12)

    blob = "\n".join(
        message["content"] for message in build_messages(profile, units, roommates)
    )

    assert "Comparisons and superlatives" in blob
    assert "commute_minutes" in blob
    assert "Never compare against listings" in blob


def test_parse_output_normalizes_minor_schema_overages() -> None:
    """Test parse output normalizes minor schema overages."""
    raw = {
        "bundles": [
            {
                "unit_id": "un_close",
                "roommate_ids": ["stu_nurul", "stu_priya", "stu_extra"],
                "unit_fit": 120,
                "roommate_fit": -5,
                "score": 150,
                "why": "A" * 400,
                "tradeoffs": ["a", "b", "c", "d", "e"],
                "verify_next": ["a", "b", "c", "d", "e"],
                "score_breakdown": {"budget": 120, "commute": "90"},
            }
        ]
        * 4,
        "missing_info": ["a", "b", "c", "d", "e", "f"],
    }

    output, error = _parse_output(json.dumps(raw))

    assert error is None
    assert output is not None
    assert len(output.bundles) == 3
    assert output.bundles[0].score == 100
    assert output.bundles[0].unit_fit == 100
    assert output.bundles[0].roommate_fit == 0
    assert len(output.bundles[0].why) <= 320
    assert len(output.bundles[0].tradeoffs) == 4
    assert len(output.bundles[0].verify_next) == 4
    assert len(output.bundles[0].roommate_ids) == 2
    assert output.bundles[0].score_breakdown == {"budget": 100, "commute": 90}
    assert len(output.missing_info) == 5


def test_build_messages_includes_comparison_facts() -> None:
    """Test build messages includes comparison facts."""
    profile = make_profile()
    units = rank_units(profile, unit_set(), 8)
    roommates = rank_roommates(profile, roommate_set(), 12)

    messages = build_messages(profile, units, roommates)
    user = messages[1]["content"]
    start = user.index("<run_input>") + len("<run_input>")
    end = user.index("</run_input>")
    facts = json.loads(user[start:end].strip())["comparison_facts"]

    assert facts["unit_count"] == len(units)
    assert facts["rent_min_sen"] == min(unit.rent_sen for unit in units)
    assert facts["rent_max_sen"] == max(unit.rent_sen for unit in units)
    assert facts["cheapest_unit_id"] == min(units, key=lambda unit: unit.rent_sen).unit_id
    assert facts["priciest_unit_id"] == max(units, key=lambda unit: unit.rent_sen).unit_id
    assert facts["nearest_unit_id"] is not None
    assert facts["upfront_min_sen"] <= facts["upfront_max_sen"]


class _FakeResponse:
    """Canned OpenAI-style response for LLM tests."""
    def __init__(self, content: str) -> None:
        """Store the canned response content."""
        self.choices = [
            SimpleNamespace(message=SimpleNamespace(content=content, tool_calls=None))
        ]
        self.usage = SimpleNamespace(
            prompt_tokens=10,
            completion_tokens=20,
            total_tokens=30,
        )


@pytest.mark.asyncio
async def test_llm_output_is_normalized_and_fact_checked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test llm output is normalized and fact checked."""
    def bundle(unit_id: str) -> dict[str, object]:
        """Build one raw LLM bundle."""
        return {
            "unit_id": unit_id,
            "roommate_ids": ["stu_nurul", "stu_priya", "stu_ghost"],
            "unit_fit": 120,
            "roommate_fit": 120,
            "score": 150,
            "why": "Priciest option. Free gym! Call +60123456789.",
            "tradeoffs": ["a", "b", "c", "d", "e"],
            "verify_next": ["a", "b", "c", "d", "e"],
            "score_breakdown": {"budget": 120},
        }

    payload = {
        "bundles": [
            bundle("un_close"),
            bundle("un_cheap"),
            bundle("un_far"),
            bundle("un_male"),
        ],
        "missing_info": ["a", "b", "c", "d", "e", "f"],
    }

    async def fake_complete(
        self: object,
        *args: object,
        **kwargs: object,
    ) -> _FakeResponse:
        """Return a canned LLM response."""
        return _FakeResponse(json.dumps(payload))

    monkeypatch.setattr(
        "app.services.matching.llm.DeepSeekClient.complete",
        fake_complete,
    )
    settings = Settings(
        ilmu_api_key="",
        deepseek_api_key="sk-test",
        match_agent_enabled=True,
        match_timeout_seconds=5,
    )
    profile = make_profile()
    units = rank_units(profile, unit_set(), 8)
    roommates = rank_roommates(profile, roommate_set(), 12)

    output, usage, reason = await rank_with_llm(profile, units, roommates, settings)

    assert reason is None
    assert output is not None
    assert usage["total_tokens"] == 30
    assert len(output.bundles) == 3
    assert output.bundles[0].score == 100
    assert len(output.bundles[0].why) <= 320
    assert len(output.bundles[0].tradeoffs) == 4
    assert len(output.bundles[0].roommate_ids) == 2

    validated, warnings = validate_bundles(
        profile,
        units,
        roommates,
        [bundle.model_dump() for bundle in output.bundles],
        3,
    )

    assert len(validated) == 3
    assert any("unverified explanation" in warning for warning in warnings)
    assert "+60" not in validated[0]["why"]
    assert "gym" not in validated[0]["why"].lower()
    known = {roommate.student_id for roommate in roommates}
    assert set(validated[0]["roommate_ids"]) <= known


@pytest.mark.asyncio
async def test_run_tool_loop_responds_to_all_skipped_tool_calls_on_budget_exhaustion(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured_messages: list[list[dict[str, object]]] = []
    call_count = 0

    def _tool_call(call_id: str, unit_id: str) -> SimpleNamespace:
        return SimpleNamespace(
            id=call_id,
            function=SimpleNamespace(
                name="get_unit",
                arguments=json.dumps({"unit_id": unit_id}),
            ),
        )

    async def fake_complete(
        self: object,
        messages: list[dict[str, object]],
        *args: object,
        **kwargs: object,
    ) -> SimpleNamespace:
        nonlocal call_count
        captured_messages.append([dict(m) for m in messages])
        call_count += 1
        if call_count == 1:
            return SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        message=SimpleNamespace(
                            content=None,
                            tool_calls=[
                                _tool_call("call_1", "un_close"),
                                _tool_call("call_2", "un_cheap"),
                                _tool_call("call_3", "un_far"),
                            ],
                        )
                    )
                ],
                usage=SimpleNamespace(prompt_tokens=10, completion_tokens=10, total_tokens=20),
            )
        final_payload = {
            "bundles": [
                {
                    "unit_id": "un_close",
                    "roommate_ids": [],
                    "unit_fit": 85,
                    "roommate_fit": 0,
                    "score": 85,
                    "why": "Within budget and close to campus.",
                    "tradeoffs": [],
                    "verify_next": ["Check wifi"],
                    "score_breakdown": {"budget": 85},
                }
            ],
            "missing_info": [],
        }
        return _FakeResponse(json.dumps(final_payload))

    monkeypatch.setattr(
        "app.services.matching.llm.DeepSeekClient.complete",
        fake_complete,
    )
    settings = Settings(
        ilmu_api_key="",
        deepseek_api_key="sk-test",
        match_agent_enabled=True,
        match_max_tool_calls=1,
        match_timeout_seconds=5,
    )
    profile = make_profile()
    units = rank_units(profile, unit_set(), 8)
    roommates = rank_roommates(profile, roommate_set(), 12)

    output, _, reason = await rank_with_llm(profile, units, roommates, settings)
    assert reason is None
    assert output is not None
    assert len(captured_messages) == 2

    tool_msgs = [m for m in captured_messages[1] if m.get("role") == "tool"]
    assert [m["tool_call_id"] for m in tool_msgs] == ["call_1", "call_2", "call_3"]
    assert json.loads(str(tool_msgs[1]["content"])) == {"error": "Tool budget exhausted."}
    assert json.loads(str(tool_msgs[2]["content"])) == {"error": "Tool budget exhausted."}


def test_prompts_forbid_raw_ids_in_prose() -> None:
    from app.services.matching.agent import SYSTEM_PROMPT
    from app.services.matching.chat import CHAT_SYSTEM_PROMPT

    for prompt in (SYSTEM_PROMPT, CHAT_SYSTEM_PROMPT):
        assert "un_" in prompt
        assert "usr_" in prompt
        assert "stu_" in prompt
        assert "prp_" in prompt
        assert "first name" in prompt.lower()
