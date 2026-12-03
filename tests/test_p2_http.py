"""P2 HTTP wiring tests that do not need a database."""

from datetime import UTC, datetime

from app.features.contacts.service import _card
from app.main import app
from app.models import AgentProfile, ContactRequest, User


def test_p2_routes_are_registered() -> None:
    """Test p2 routes are registered."""
    paths = set(app.openapi()["paths"])
    assert "/api/v1/matches/run" in paths
    assert "/api/v1/matches/runs/{run_id}" in paths
    assert "/api/v1/matches/runs/{run_id}/chat" in paths
    assert "/api/v1/matches/chat/{session_id}" in paths
    assert "/api/v1/matches/{bundle_id}" in paths
    assert "/api/v1/me/agent-profile" in paths
    assert "/api/v1/me/profile" in paths
    assert "/api/v1/me/profile/visibility" in paths
    assert "/api/v1/units/{unit_id}/contact-request" in paths
    assert "/api/v1/agent/contact-requests" in paths
    assert "/api/v1/agent/contact-requests/{request_id}/status" in paths
    assert "/api/v1/inquiries" in paths
    assert "/api/v1/agent/inquiries" in paths
    assert "/api/v1/agent/quota" in paths
    assert "/api/v1/inquiries/{inquiry_id}/quotes" in paths


def test_contact_card_only_returns_opted_in_channels() -> None:
    """Test contact card only returns opted in channels."""
    agent = AgentProfile(
        user_id="usr_agent",
        display_name="Faizal",
        agency_name="Faizal Properties",
        ren_number="REN123",
        phone="+60123456789",
        whatsapp="+60123456789",
        office_hours="9am-6pm",
        phone_enabled=False,
        whatsapp_enabled=True,
        email_enabled=False,
        contact_enabled=True,
        response_time_minutes=120,
    )
    agent_user = User(
        id="usr_agent",
        role="agent",
        email="faizal@agent.demo",
        status="active",
    )
    request = ContactRequest(
        id="cr_test",
        student_id="usr_student",
        agent_id="usr_agent",
        unit_id="un_test",
        share_phone=False,
        status="new",
        created_at=datetime.now(UTC),
    )

    card = _card(agent, agent_user, request)

    assert card.phone is None  # phone_enabled is false
    assert card.email is None  # email_enabled is false
    assert card.whatsapp == "+60123456789"
    assert card.agent_name == "Faizal"
