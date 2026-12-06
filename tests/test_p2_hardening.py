"""P2 hardening tests: AI timeout fallback and unauthenticated access."""

from __future__ import annotations

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import app
from app.services.matching.agent import rank_with_llm
from app.services.matching.scoring import rank_roommates, rank_units
from app.shared.config import Settings
from tests.helpers import make_profile, roommate_set, unit_set


async def _raise_timeout(
    self: object,
    *args: object,
    **kwargs: object,
) -> None:
    """Raise a timeout instead of calling the model."""
    raise TimeoutError


@pytest.mark.asyncio
async def test_rank_with_llm_timeout_returns_failure_reason(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test rank with llm timeout returns failure reason."""
    monkeypatch.setattr(
        "app.services.matching.llm.DeepSeekClient.complete",
        _raise_timeout,
    )
    settings = Settings(
        ilmu_api_key="",
        deepseek_api_key="sk-test",
        match_agent_enabled=True,
        match_timeout_seconds=1,
    )
    profile = make_profile()
    output, usage, reason = await rank_with_llm(
        profile,
        rank_units(profile, unit_set(), 8),
        rank_roommates(profile, roommate_set(), 12),
        settings,
    )

    assert output is None
    assert usage["total_tokens"] == 0
    assert reason == "timeout"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/api/v1/me/profile"),
        ("PUT", "/api/v1/me/profile"),
        ("PATCH", "/api/v1/me/profile/visibility"),
        ("POST", "/api/v1/inquiries"),
        ("GET", "/api/v1/agent/inquiries"),
        ("GET", "/api/v1/agent/quota"),
        ("POST", "/api/v1/inquiries/inq_missing/quotes"),
    ],
)
async def test_p2_routes_require_authentication(method: str, path: str) -> None:
    """Test p2 routes require authentication."""
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.request(method, path, json={})

    assert response.status_code == 401
    assert response.json()["code"] == "UNAUTHORIZED"


def test_quote_schema_rejects_non_positive_rent() -> None:
    """Test quote schema rejects non positive rent."""
    from pydantic import ValidationError

    from app.features.inquiries.schemas import QuoteCreate

    with pytest.raises(ValidationError):
        QuoteCreate(rent_sen=0, deposit_sen=0)
