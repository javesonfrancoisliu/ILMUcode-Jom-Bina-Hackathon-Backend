"""Agent prompt/parsing and tool-scoping tests (no network)."""

from __future__ import annotations

import pytest

from app.services.matching.agent import build_messages, extract_json, rank_with_llm
from app.services.matching.scoring import rank_roommates, rank_units
from app.services.matching.tools import MatchTools
from app.shared.config import Settings
from tests.helpers import make_profile, roommate_set, unit_set


def test_extract_json_handles_plain_and_fenced_payloads() -> None:
    assert extract_json('{"a": 1}') == {"a": 1}
    assert extract_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert extract_json("no json here") is None
    assert extract_json("{broken}") is None


def test_prompt_marks_bio_as_untrusted_and_has_no_contact_data() -> None:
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
    settings = Settings(deepseek_api_key="", match_agent_enabled=True)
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
