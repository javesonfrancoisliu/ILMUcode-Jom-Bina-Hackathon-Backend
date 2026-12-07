"""Matching run orchestration: load -> hard filter -> rank -> agent -> persist."""

from __future__ import annotations

import logging
import time
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    AgentProfile,
    MatchBundle,
    MatchRun,
    Property,
    StudentProfile,
    Unit,
    UnitPhoto,
    User,
)
from app.models.base import utcnow
from app.services.matching.agent import rank_with_llm
from app.services.matching.schemas import (
    AgentSummary,
    BundleResult,
    MatchResult,
    Prefs,
    RoommateCandidate,
    StudentProfileView,
    UnitCandidate,
)
from app.services.matching.scoring import (
    commute_km,
    commute_minutes,
    fallback_bundles,
    rank_roommates,
    rank_units,
)
from app.services.matching.validation import backfill_bundles, validate_bundles
from app.services.universities import UniversityDirectory, load_directory
from app.shared.config import Settings, get_settings

logger = logging.getLogger(__name__)

REQUIRED_FIELDS: dict[str, str] = {
    "university": "Which university or campus will you attend?",
    "budget": "What is your maximum monthly budget?",
    "move_in_date": "When do you need to move in?",
    "lease_months": "How many months do you want to lease?",
}

RELAXATIONS: dict[str, str] = {
    "budget": "Increase your budget by about 10%",
    "move_in": "Shift your move-in date by 2-4 weeks",
    "lease": "Consider a shorter minimum lease",
    "area": "Include nearby areas or another campus",
}


# ---------------------------------------------------------------------------
# Loading helpers
# ---------------------------------------------------------------------------


def _prefs(raw: dict[str, Any] | None) -> Prefs:
    """Parse stored JSON preferences into the typed Prefs model."""
    try:
        return Prefs.model_validate(raw or {})
    except Exception:
        return Prefs()


def _first_name(full_name: str | None) -> str | None:
    """Return the first word of a full name."""
    if not full_name:
        return None
    return full_name.strip().split()[0][:40]


def _to_unit(unit: Unit, prop: Property, agent: AgentProfile, photo_count: int) -> UnitCandidate:
    """Convert a unit row into the safe LLM candidate view."""
    return UnitCandidate(
        unit_id=unit.id,
        property_id=prop.id,
        title=unit.title,
        area=prop.area,
        rent_sen=unit.rent_sen,
        deposit_months=unit.deposit_months,
        available_from=unit.available_from,
        min_lease_months=unit.min_lease_months,
        gender_policy=unit.gender_policy,
        room_type=unit.room_type,
        amenities=list(unit.amenities or []),
        lat=float(prop.lat) if prop.lat is not None else None,
        lng=float(prop.lng) if prop.lng is not None else None,
        property_verified=bool(prop.verified),
        agent_id=agent.user_id,
        agent_name=agent.display_name or agent.agency_name,
        agent_agency=agent.agency_name,
        agent_verified=agent.verified_at is not None,
        agent_response_time_minutes=agent.response_time_minutes,
        photo_count=int(photo_count or 0),
    )


def _roommate_ready(profile: StudentProfile) -> bool:
    """A matchable profile still needs enough fields to be a candidate."""
    return bool(
        (profile.university or "").strip()
        and profile.budget_max
        and profile.budget_max > 0
        and profile.move_in_date is not None
        and (profile.lease_months or 0) > 0
    )


def _to_roommate(profile: StudentProfile, user: User) -> RoommateCandidate:
    """Convert a student profile into the safe roommate candidate view."""
    return RoommateCandidate(
        student_id=user.id,
        first_name=_first_name(user.full_name),
        university=profile.university or "",
        budget_min_sen=profile.budget_min or 0,
        budget_max_sen=profile.budget_max or 0,
        move_in_date=profile.move_in_date,
        lease_months=profile.lease_months or 0,
        prefs=_prefs(profile.prefs),
    )


def missing_profile_fields(profile: StudentProfile | None) -> list[str]:
    if profile is None:
        return ["university", "budget", "move_in_date", "lease_months"]
    missing: list[str] = []
    if not (profile.university or "").strip():
        missing.append("university")
    if not profile.budget_max or profile.budget_max <= 0:
        missing.append("budget")
    if profile.move_in_date is None:
        missing.append("move_in_date")
    if not profile.lease_months or profile.lease_months <= 0:
        missing.append("lease_months")
    return missing


def build_student_profile_view(
    user: User,
    profile: StudentProfile,
    directory: UniversityDirectory,
) -> StudentProfileView:
    campus = directory.resolve(profile.university)
    return StudentProfileView(
        student_id=user.id,
        university=campus.name if campus else (profile.university or ""),
        campus_lat=campus.lat if campus else None,
        campus_lng=campus.lng if campus else None,
        budget_min_sen=profile.budget_min or 0,
        budget_max_sen=profile.budget_max or 0,
        move_in_date=profile.move_in_date,
        lease_months=profile.lease_months or 0,
        prefs=_prefs(profile.prefs),
        bio=profile.bio,
    )


async def load_matchable_roommates(
    session: AsyncSession,
    *,
    exclude_user_id: str,
    directory: UniversityDirectory,
) -> list[RoommateCandidate]:
    roommate_stmt = (
        select(StudentProfile, User)
        .join(User, User.id == StudentProfile.user_id)
        .where(
            StudentProfile.matchable.is_(True),
            User.status == "active",
            User.role == "student",
            User.id != exclude_user_id,
        )
    )
    roommate_rows = (await session.execute(roommate_stmt)).all()
    roommates = [
        _to_roommate(sp, u) for sp, u in roommate_rows if _roommate_ready(sp)
    ]
    for roommate in roommates:
        known = directory.resolve(roommate.university)
        if known is not None:
            roommate.university = known.name
    return roommates


def _missing_fields(profile: StudentProfile) -> list[str]:
    """Return the profile fields required before matching."""
    return missing_profile_fields(profile)


def missing_questions(profile: StudentProfile) -> list[str]:
    """Human-readable questions for a ``needs_input`` run."""
    return [REQUIRED_FIELDS[key] for key in _missing_fields(profile)]


def relaxation_suggestions() -> list[str]:
    """Concrete ways to widen the search after a ``no_match`` run."""
    return list(RELAXATIONS.values())


def _agent_summary(unit: UnitCandidate) -> AgentSummary:
    """Build the safe agent summary shown in a bundle."""
    minutes = unit.agent_response_time_minutes
    if minutes >= 60:
        hours = minutes // 60
        rest = minutes % 60
        response = f"~{hours}h" + (f"{rest}m" if rest else "")
    else:
        response = f"~{minutes}m"
    return AgentSummary(
        name=unit.agent_name,
        agency=unit.agent_agency,
        verified=unit.agent_verified,
        response_time=response,
    )


async def resolve_student(
    session: AsyncSession, *, student_id: str | None = None, email: str | None = None
) -> tuple[User, StudentProfile] | None:
    """Resolve a student and profile by id or email."""
    stmt = select(User, StudentProfile).join(StudentProfile, StudentProfile.user_id == User.id)
    if student_id:
        stmt = stmt.where(User.id == student_id)
    elif email:
        stmt = stmt.where(User.email == email)
    else:
        return None
    row = (await session.execute(stmt)).first()
    if row is None:
        return None
    return row[0], row[1]


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------


async def run_match(
    session: AsyncSession,
    *,
    student_id: str | None = None,
    email: str | None = None,
    force_refresh: bool = False,
    settings: Settings | None = None,
    run_id: str | None = None,
) -> MatchResult:
    """Run one matching pass.

    ``run_id`` lets the HTTP layer create a queued run, return ``202`` and then
    hand the same row to a background task. Without it (CLI use), a new run is
    created here.
    """
    settings = settings or get_settings()
    started = time.perf_counter()

    resolved = await resolve_student(session, student_id=student_id, email=email)
    if resolved is None:
        if student_id:
            user = await session.scalar(select(User).where(User.id == student_id))
        elif email:
            user = await session.scalar(select(User).where(User.email == email))
        else:
            user = None
        if user is None:
            raise ValueError("student not found")
        profile = StudentProfile(user_id=user.id)
        session.add(profile)
        await session.flush()
        resolved = (user, profile)
    user, profile = resolved

    run: MatchRun
    if run_id is None:
        run = MatchRun(student_id=user.id, status="running", steps=[])
        session.add(run)
    else:
        existing_run = await session.scalar(
            select(MatchRun).where(MatchRun.id == run_id, MatchRun.student_id == user.id)
        )
        if existing_run is None:
            raise ValueError("match run not found")
        run = existing_run
        run.status = "running"
        run.steps = []
        run.error = None
        run.diagnostics = {}
        run.context = {}
        run.finished_at = None
    await session.flush()
    active_run_id = run.id
    await session.commit()

    steps: list[dict[str, str]] = []

    def add_step(label: str, state: str = "done") -> None:
        """Record a progress step on the match run."""
        steps.append({"label": label, "state": state})
        run.steps = list(steps)

    try:
        missing = _missing_fields(profile)
        add_step("Read preferences")
        if missing:
            run.status = "needs_input"
            run.steps = list(steps)
            run.finished_at = utcnow()
            run.latency_ms = int((time.perf_counter() - started) * 1000)
            run.diagnostics = {
                "fallback_reason": None,
                "warnings": [],
                "rewrite_count": 0,
                "bundle_count": 0,
            }
            run.context = {}
            await session.commit()
            questions = [REQUIRED_FIELDS[key] for key in missing]
            return MatchResult(
                run_id=run.id,
                status="needs_input",
                fallback=False,
                steps=steps,
                missing_info=questions,
            )

        directory = await load_directory(session)
        student = build_student_profile_view(user, profile, directory)

        # --- Hard-filtered candidate pool -----------------------------------
        photo_count = func.count(UnitPhoto.id).label("photo_count")
        unit_stmt = (
            select(Unit, Property, AgentProfile, photo_count)
            .join(Property, Unit.property_id == Property.id)
            .join(AgentProfile, Property.agent_id == AgentProfile.user_id)
            .outerjoin(UnitPhoto, UnitPhoto.unit_id == Unit.id)
            .where(Unit.status == "published")
            .group_by(Unit.id, Property.id, AgentProfile.user_id)
        )
        unit_rows = (await session.execute(unit_stmt)).all()
        units = [_to_unit(u, p, a, count) for u, p, a, count in unit_rows]
        for unit in units:
            unit.commute_km = commute_km(student, unit)
            unit.commute_minutes = commute_minutes(student, unit)

        roommates = await load_matchable_roommates(
            session,
            exclude_user_id=user.id,
            directory=directory,
        )

        add_step(f"Searched {len(units)} units")
        add_step(f"Scored {len(roommates)} roommates")
        await session.commit()

        ranked_units = rank_units(student, units, settings.match_top_units)
        ranked_roommates = rank_roommates(student, roommates, settings.match_top_roommates)

        if not ranked_units:
            add_step("No match at current filters", "failed")
            run.status = "no_match"
            run.steps = list(steps)
            run.finished_at = utcnow()
            run.latency_ms = int((time.perf_counter() - started) * 1000)
            run.diagnostics = {
                "fallback_reason": None,
                "warnings": [],
                "rewrite_count": 0,
                "bundle_count": 0,
            }
            run.context = {
                "profile": student.model_dump(mode="json"),
                "units": [unit.public() for unit in ranked_units],
                "roommates": [roommate.public() for roommate in ranked_roommates],
                "bundles": [],
            }
            await session.commit()
            relax = [value for value in RELAXATIONS.values()]
            return MatchResult(
                run_id=run.id,
                status="no_match",
                fallback=False,
                steps=steps,
                missing_info=relax,
            )

        # --- Rerank + explain ------------------------------------------------
        used_llm = False
        fallback_reason: str | None = None
        usage: dict[str, int] | None = None
        raw_bundles: list[dict[str, Any]] = []

        if settings.llm_enabled:
            output, usage, failure = await rank_with_llm(
                student, ranked_units, ranked_roommates, settings
            )
            if output is not None and output.bundles:
                raw_bundles = [b.model_dump() for b in output.bundles]
                used_llm = True
                add_step("AI reranked and explained bundles")
            else:
                fallback_reason = failure or "empty_output"
                logger.warning("matching LLM unavailable, using fallback: %s", fallback_reason)
                add_step("AI rerank unavailable", "skipped")
        else:
            fallback_reason = "agent_disabled_or_missing_key"
            add_step("AI rerank disabled", "skipped")
        await session.commit()

        bundles, warnings = (
            validate_bundles(
                student, ranked_units, ranked_roommates, raw_bundles, settings.match_max_bundles
            )
            if raw_bundles
            else ([], [])
        )
        if not bundles:
            raw_bundles = fallback_bundles(
                student, ranked_units, ranked_roommates, settings.match_max_bundles
            )
            bundles, warnings = validate_bundles(
                student, ranked_units, ranked_roommates, raw_bundles, settings.match_max_bundles
            )
            used_llm = False
        elif len(bundles) < min(settings.match_max_bundles, len(ranked_units)):
            bundles = backfill_bundles(
                student,
                ranked_units,
                ranked_roommates,
                bundles,
                settings.match_max_bundles,
            )
            warnings = [*warnings, "Backfilled remaining bundles with deterministic scoring."]
        if warnings:
            logger.info("matching validation warnings: %s", warnings)

        add_step(f"Composed {len(bundles)} bundles")

        # --- Persist ---------------------------------------------------------
        unit_map = {u.unit_id: u for u in ranked_units}
        persisted: list[MatchBundle] = []
        for bundle in bundles:
            unit = unit_map[bundle["unit_id"]]
            row = MatchBundle(
                run_id=run.id,
                unit_id=unit.unit_id,
                roommate_ids=list(bundle["roommate_ids"]),
                unit_fit=bundle["unit_fit"],
                roommate_fit=bundle["roommate_fit"],
                score=bundle["score"],
                band=bundle["band"],
                why=bundle["why"],
                tradeoffs=list(bundle["tradeoffs"]),
                verify_next=list(bundle["verify_next"]),
                score_breakdown=dict(bundle["score_breakdown"]),
                agent_summary=_agent_summary(unit).model_dump(),
            )
            session.add(row)
            persisted.append(row)

        run.status = "complete"
        run.fallback = not used_llm
        run.steps = list(steps)
        run.tokens = usage if used_llm else None
        run.latency_ms = int((time.perf_counter() - started) * 1000)
        run.finished_at = utcnow()
        if fallback_reason and not used_llm:
            run.error = None
        rewrite_count = sum(1 for warning in warnings if "Replaced" in warning)
        run.diagnostics = {
            "fallback_reason": fallback_reason,
            "warnings": list(warnings),
            "rewrite_count": rewrite_count,
            "bundle_count": len(bundles),
            "published_unit_count": len(units),
        }
        run.context = {
            "profile": student.model_dump(mode="json"),
            "units": [unit.public() for unit in ranked_units],
            "roommates": [roommate.public() for roommate in ranked_roommates],
            "bundles": bundles,
        }
        logger.info(
            "match run complete: run_id=%s fallback=%s fallback_reason=%s tokens=%s "
            "latency_ms=%s bundles=%s warnings=%s rewrite_rate=%.2f",
            run.id,
            run.fallback,
            fallback_reason,
            run.tokens or {},
            run.latency_ms,
            len(bundles),
            len(warnings),
            rewrite_count / max(len(bundles), 1),
        )
        await session.flush()
        results = [
            BundleResult(
                bundle_id=row.id,
                unit_id=row.unit_id,
                roommate_ids=list(row.roommate_ids),
                unit_fit=row.unit_fit,
                roommate_fit=row.roommate_fit,
                score=row.score,
                band=row.band,
                why=row.why,
                tradeoffs=list(row.tradeoffs),
                verify_next=list(row.verify_next),
                score_breakdown=dict(row.score_breakdown),
                agent=_agent_summary(unit_map[row.unit_id]),
            )
            for row in persisted
        ]
        await session.commit()
        return MatchResult(
            run_id=run.id,
            status="complete",
            fallback=not used_llm,
            steps=steps,
            bundles=results,
            missing_info=[],
        )

    except Exception as exc:
        logger.exception("match run failed")
        await session.rollback()
        failed_run = await session.get(MatchRun, active_run_id)
        if failed_run is not None:
            failed_run.status = "failed"
            failed_run.steps = list(steps)
            failed_run.error = f"{type(exc).__name__}: {str(exc)[:400]}"
            failed_run.finished_at = utcnow()
            failed_run.latency_ms = int((time.perf_counter() - started) * 1000)
            await session.commit()
        raise
