"""Ownership checks and persistence helpers for match runs."""

from datetime import timedelta
from typing import cast

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import MatchBundle, MatchRun, StudentProfile, Unit
from app.services.matching.schemas import AgentSummary, Band, BundleResult
from app.services.matching.service import missing_questions, relaxation_suggestions
from app.shared import utcnow


async def find_reusable_run(
    db: AsyncSession,
    student_id: str,
    *,
    reuse_hours: int = 24,
) -> MatchRun | None:
    """Return a recent reusable run for this student, if any."""
    profile_updated_at = await db.scalar(
        select(StudentProfile.updated_at).where(StudentProfile.user_id == student_id)
    )
    in_flight = await db.scalar(
        select(MatchRun)
        .where(
            MatchRun.student_id == student_id,
            MatchRun.status.in_(("queued", "running")),
        )
        .order_by(MatchRun.created_at.desc())
        .limit(1)
    )
    if in_flight is not None and (
        profile_updated_at is None or in_flight.created_at >= profile_updated_at
    ):
        return in_flight
    if reuse_hours <= 0:
        return None

    cutoff = utcnow() - timedelta(hours=reuse_hours)
    latest_unit_created_at = await db.scalar(
        select(func.max(Unit.created_at)).where(Unit.status == "published")
    )
    for timestamp in (profile_updated_at, latest_unit_created_at):
        if timestamp is not None and timestamp > cutoff:
            cutoff = timestamp

    recent: MatchRun | None = await db.scalar(
        select(MatchRun)
        .where(
            MatchRun.student_id == student_id,
            MatchRun.status == "complete",
            MatchRun.created_at >= cutoff,
        )
        .order_by(MatchRun.created_at.desc())
        .limit(1)
    )
    if recent is None:
        return None
    published_count = (
        await db.scalar(select(func.count(Unit.id)).where(Unit.status == "published")) or 0
    )
    if (recent.diagnostics or {}).get("published_unit_count") != published_count:
        return None
    return recent


async def create_queued_run(db: AsyncSession, student_id: str) -> MatchRun:
    """Insert a queued run for the background worker."""
    run = MatchRun(
        student_id=student_id,
        status="queued",
        steps=[{"label": "Queued", "state": "pending"}],
    )
    db.add(run)
    await db.commit()
    await db.refresh(run)
    return run


async def get_run_for_student(
    db: AsyncSession, run_id: str, student_id: str
) -> MatchRun | None:
    """Return a run only when it belongs to the student."""
    run: MatchRun | None = await db.scalar(
        select(MatchRun).where(
            MatchRun.id == run_id,
            MatchRun.student_id == student_id,
        )
    )
    return run


async def get_bundles_for_run(db: AsyncSession, run_id: str) -> list[MatchBundle]:
    """Load the ordered bundles for a run."""
    result = await db.scalars(
        select(MatchBundle)
        .where(MatchBundle.run_id == run_id)
        .order_by(MatchBundle.score.desc())
    )
    return list(result)


async def get_bundle_for_student(
    db: AsyncSession, bundle_id: str, student_id: str
) -> MatchBundle | None:
    """Return a bundle only when its run belongs to the student."""
    bundle: MatchBundle | None = await db.scalar(
        select(MatchBundle)
        .join(MatchRun, MatchRun.id == MatchBundle.run_id)
        .where(
            MatchBundle.id == bundle_id,
            MatchRun.student_id == student_id,
        )
    )
    return bundle


async def missing_info_for_run(
    db: AsyncSession, run: MatchRun, student_id: str
) -> list[str]:
    """Compute onboarding or relaxation hints at poll time."""
    if run.status == "needs_input":
        profile = await db.scalar(
            select(StudentProfile).where(StudentProfile.user_id == student_id)
        )
        return missing_questions(profile) if profile is not None else []
    if run.status == "no_match":
        return relaxation_suggestions()
    return []


def to_bundle_result(row: MatchBundle) -> BundleResult:
    """Convert a persisted bundle row into the API result."""
    return BundleResult(
        bundle_id=row.id,
        unit_id=row.unit_id,
        roommate_ids=list(row.roommate_ids),
        unit_fit=row.unit_fit,
        roommate_fit=row.roommate_fit,
        score=row.score,
        band=cast(Band, row.band),
        why=row.why,
        tradeoffs=list(row.tradeoffs),
        verify_next=list(row.verify_next),
        score_breakdown=dict(row.score_breakdown),
        agent=AgentSummary.model_validate(row.agent_summary or {}),
    )
