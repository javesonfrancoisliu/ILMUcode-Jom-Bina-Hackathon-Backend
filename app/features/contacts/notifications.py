"""Best-effort email notification for new contact requests."""

import httpx
import structlog

from app.models import AgentProfile, ContactRequest, StudentProfile, Unit, User
from app.shared import Settings

logger = structlog.get_logger("rentaja.notifications")

RESEND_URL = "https://api.resend.com/emails"


async def notify_new_contact_request(
    settings: Settings,
    *,
    agent_user: User,
    agent: AgentProfile,
    student: User,
    student_profile: StudentProfile | None,
    unit: Unit,
    request: ContactRequest,
) -> None:
    """Email the agent about a new contact request, best-effort."""
    if not settings.resend_api_key.strip():
        return

    sender = agent.display_name or agent.agency_name or "your listing"
    student_name = student.full_name or "A student"
    university = student_profile.university if student_profile is not None else None
    lines = [
        f"{student_name} requested contact details for {unit.title or unit.id}.",
        f"Agent: {sender}",
    ]
    if university:
        lines.append(f"University: {university}")
    if request.share_phone and student_profile is not None and student_profile.phone:
        lines.append(f"Student phone: {student_profile.phone}")
    lines.append("Open the agent inbox to reply or close the request.")

    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            response = await client.post(
                RESEND_URL,
                headers={"Authorization": f"Bearer {settings.resend_api_key}"},
                json={
                    "from": settings.notification_from_email,
                    "to": [agent_user.email],
                    "subject": f"New contact request for {unit.title or 'your unit'}",
                    "text": "\n".join(lines),
                },
            )
            if 400 <= response.status_code < 500:
                logger.warning(
                    "contact_notification_rejected",
                    agent_id=agent_user.id,
                    request_id=request.id,
                    status_code=response.status_code,
                    reason=response.text[:200],
                )
                return
            response.raise_for_status()
    except Exception:
        logger.warning(
            "contact_notification_failed",
            agent_id=agent_user.id,
            request_id=request.id,
            exc_info=True,
        )


__all__ = ["notify_new_contact_request"]
