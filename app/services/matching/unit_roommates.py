from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import StudentProfile, Unit, User
from app.services.matching.schemas import Band, RoommateCandidate, StudentProfileView
from app.services.matching.scoring import (
    _budget_overlap,
    _norm,
    band_for,
    normalize_room_type,
    normalize_sleep,
    roommate_fit,
    roommate_passes_filters,
)
from app.services.matching.service import (
    build_student_profile_view,
    load_matchable_roommates,
    missing_profile_fields,
)
from app.services.universities import load_directory
from app.shared import PREFER_NOT_TO_SAY

SLEEP_REASON_LABELS: dict[str, str] = {
    "early": "Both prefer early sleep schedules",
    "flexible": "Flexible daily schedule match",
    "late": "Both prefer later sleep schedules",
}


@dataclass(slots=True)
class UnitRoommateMatch:
    student_id: str
    first_name: str | None
    university: str
    same_university: bool
    budget_fits_unit: bool
    passes_strict_filters: bool
    score: int
    band: Band
    breakdown: dict[str, int]
    budget_min_sen: int
    budget_max_sen: int
    move_in_date: date
    lease_months: int
    nationality: str | None
    languages: list[str]
    hobbies: list[str]
    shared_languages: list[str]
    shared_hobbies: list[str]
    sleep: str | None
    cleanliness: int | None
    smoking: bool | None
    match_reasons: list[str]


@dataclass(slots=True)
class UnitRoommatesResult:
    profile_ready: bool
    missing_fields: list[str]
    total_matches: int
    roommates: list[UnitRoommateMatch]


def _build_match_reasons(
    viewer: StudentProfileView,
    candidate: RoommateCandidate,
    *,
    same_university: bool,
    shared_languages: list[str],
    shared_hobbies: list[str],
    budget_fits_unit: bool,
) -> list[str]:
    reasons: list[str] = []
    if shared_languages:
        reasons.append(f"Speaks {', '.join(shared_languages[:2])}")
    if shared_hobbies:
        reasons.append(f"Enjoys {', '.join(shared_hobbies[:2])}")
    if same_university:
        reasons.append(f"Same campus ({candidate.university})")
    elif _budget_overlap(viewer, candidate) > 0:
        reasons.append("Overlapping monthly budget")
    if len(reasons) < 3:
        viewer_sleep = normalize_sleep(viewer.prefs.sleep)
        cand_sleep = normalize_sleep(candidate.prefs.sleep)
        if viewer_sleep and viewer_sleep == cand_sleep and viewer_sleep in SLEEP_REASON_LABELS:
            reasons.append(SLEEP_REASON_LABELS[viewer_sleep])
    if not reasons and budget_fits_unit:
        reasons.append("Budget aligns with this unit")
    return reasons[:3]


async def rank_roommates_for_unit(
    session: AsyncSession,
    *,
    viewer_user: User,
    unit: Unit,
    limit: int = 6,
) -> UnitRoommatesResult:
    profile = await session.scalar(
        select(StudentProfile).where(StudentProfile.user_id == viewer_user.id)
    )
    missing = missing_profile_fields(profile)
    if profile is None or missing:
        return UnitRoommatesResult(
            profile_ready=False,
            missing_fields=missing,
            total_matches=0,
            roommates=[],
        )

    directory = await load_directory(session)
    viewer = build_student_profile_view(viewer_user, profile, directory)
    candidates = await load_matchable_roommates(
        session,
        exclude_user_id=viewer_user.id,
        directory=directory,
    )

    room_type_norm = normalize_room_type(unit.room_type)
    split_capable = room_type_norm in ("master", "sharing", "shared")
    effective_threshold_sen = (unit.rent_sen + 1) // 2 if split_capable else unit.rent_sen
    unit_gender = _norm(unit.gender_policy)
    viewer_pref_gender = _norm(viewer.prefs.roommate_gender)
    viewer_langs = {_norm(lang) for lang in viewer.prefs.languages if _norm(lang)}
    viewer_hobbies = {_norm(hobby) for hobby in viewer.prefs.hobbies if _norm(hobby)}

    ranked: list[tuple[tuple[bool, bool, int, int, str], UnitRoommateMatch]] = []
    for candidate in candidates:
        cand_gender = _norm(candidate.prefs.gender)
        if unit_gender != "any" and cand_gender and cand_gender != unit_gender:
            continue
        if viewer_pref_gender in ("male", "female") and cand_gender and (
            cand_gender != viewer_pref_gender
        ):
            continue

        strict_ok = roommate_passes_filters(viewer, candidate)
        budget_fits_unit = candidate.budget_max_sen >= effective_threshold_sen
        score, breakdown = roommate_fit(viewer, candidate)
        same_university = _norm(candidate.university) == _norm(viewer.university)
        exact_gender_tier = 1 if (unit_gender != "any" and cand_gender == unit_gender) else 0
        shared_languages = [
            lang for lang in candidate.prefs.languages if _norm(lang) in viewer_langs
        ]
        shared_hobbies = [
            hobby for hobby in candidate.prefs.hobbies if _norm(hobby) in viewer_hobbies
        ]
        nat = candidate.prefs.nationality
        nationality = nat if nat and _norm(nat) != PREFER_NOT_TO_SAY else None

        match = UnitRoommateMatch(
            student_id=candidate.student_id,
            first_name=candidate.first_name,
            university=candidate.university,
            same_university=same_university,
            budget_fits_unit=budget_fits_unit,
            passes_strict_filters=strict_ok,
            score=score,
            band=band_for(score),
            breakdown=breakdown,
            budget_min_sen=candidate.budget_min_sen,
            budget_max_sen=candidate.budget_max_sen,
            move_in_date=candidate.move_in_date,
            lease_months=candidate.lease_months,
            nationality=nationality,
            languages=list(candidate.prefs.languages),
            hobbies=list(candidate.prefs.hobbies),
            shared_languages=shared_languages,
            shared_hobbies=shared_hobbies,
            sleep=candidate.prefs.sleep,
            cleanliness=candidate.prefs.cleanliness,
            smoking=candidate.prefs.smoking,
            match_reasons=_build_match_reasons(
                viewer,
                candidate,
                same_university=same_university,
                shared_languages=shared_languages,
                shared_hobbies=shared_hobbies,
                budget_fits_unit=budget_fits_unit,
            ),
        )
        sort_key = (
            strict_ok,
            budget_fits_unit,
            exact_gender_tier,
            score,
            candidate.student_id,
        )
        ranked.append((sort_key, match))

    ranked.sort(
        key=lambda pair: (
            -int(pair[0][0]),
            -int(pair[0][1]),
            -pair[0][2],
            -pair[0][3],
            pair[0][4],
        )
    )
    ordered = [item for _, item in ranked]
    return UnitRoommatesResult(
        profile_ready=True,
        missing_fields=[],
        total_matches=len(ordered),
        roommates=ordered[:limit],
    )
