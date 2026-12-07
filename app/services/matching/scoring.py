"""Deterministic matching rubric.

This module is the source of truth for fit scores. The LLM may rerank and
explain, but every score is recomputed here before persistence, and the
rules-only path (``MATCH_AGENT_ENABLED=false`` or missing key) produces
bundles entirely from these functions.
"""

from __future__ import annotations

import math
from datetime import date
from typing import Any

from app.services.matching.schemas import (
    Band,
    Prefs,
    RoommateCandidate,
    StudentProfileView,
    UnitCandidate,
)
from app.shared import PREFER_NOT_TO_SAY

UNIT_WEIGHTS: dict[str, int] = {
    "budget": 25,
    "commute": 20,
    "amenities": 20,
    "lease": 15,
    "trust": 10,
    "room_type": 10,
}

ROOMMATE_WEIGHTS: dict[str, int] = {
    "university": 15,
    "budget": 25,
    "move_in": 15,
    "lease": 15,
    "lifestyle": 15,
    "affinity": 15,
}

AMENITY_ALIASES: dict[str, str] = {
    "air-conditioner": "aircon",
    "air conditioner": "aircon",
    "a/c": "aircon",
    "ac": "aircon",
    "wi-fi": "wifi",
    "internet": "wifi",
    "washing machine": "washer",
    "washing_machine": "washer",
    "laundry": "washer",
    "covered parking": "parking",
    "car park": "parking",
}

SLEEP_ALIASES: dict[str, str] = {
    "early_bird": "early",
    "night_owl": "late",
}

ROOM_TYPE_ALIASES: dict[str, str] = {
    "middle": "single",
    "shared": "sharing",
}

ROOM_TYPE_COMPAT: dict[str, dict[str, int]] = {
    "single": {"single": 100, "master": 85, "sharing": 25},
    "master": {"master": 100, "single": 70, "sharing": 25},
    "sharing": {"sharing": 100, "single": 30, "master": 30},
    "any": {"single": 80, "master": 80, "sharing": 80},
}


def _clamp(value: float) -> int:
    """Clamp a score to the 0-100 range."""
    return max(0, min(100, round(value)))


def normalize_amenity(value: str) -> str:
    """Normalize an amenity name to its canonical form."""
    key = " ".join(value.strip().lower().split())
    return AMENITY_ALIASES.get(key, key)


def _norm(value: str | None) -> str:
    """Normalize a value for case-insensitive comparison."""
    return (value or "").strip().lower()


def normalize_sleep(value: str | None) -> str:
    """Normalize a sleep preference to its canonical form."""
    key = _norm(value)
    return SLEEP_ALIASES.get(key, key)


def normalize_room_type(value: str | None) -> str:
    """Normalize a room type to its canonical form."""
    key = _norm(value)
    return ROOM_TYPE_ALIASES.get(key, key)


def _exceeds_commute_limit(profile: StudentProfileView, unit: UnitCandidate) -> bool:
    """Return whether a unit exceeds the student's commute_max_minutes limit."""
    max_commute = profile.prefs.commute_max_minutes
    if max_commute is None or max_commute <= 0:
        return False
    minutes = (
        unit.commute_minutes
        if unit.commute_minutes is not None
        else commute_minutes(profile, unit)
    )
    return minutes is not None and minutes > max_commute


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Return the great-circle distance between two coordinates."""
    radius = 6371.0
    dlat = math.radians(lat2 - lat1)
    dlng = math.radians(lng2 - lng1)
    a = (
        math.sin(dlat / 2) ** 2
        + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(dlng / 2) ** 2
    )
    return 2 * radius * math.asin(math.sqrt(a))


def commute_km(profile: StudentProfileView, unit: UnitCandidate) -> float | None:
    """Return the distance from campus to a unit, if both are known."""
    if (
        profile.campus_lat is None
        or profile.campus_lng is None
        or unit.lat is None
        or unit.lng is None
    ):
        return None
    return haversine_km(profile.campus_lat, profile.campus_lng, unit.lat, unit.lng)


def commute_minutes(profile: StudentProfileView, unit: UnitCandidate) -> int | None:
    """Estimate door-to-door commute minutes for a unit."""
    km = commute_km(profile, unit)
    if km is None:
        return None
    road_km = km * 1.35
    return max(4, round(road_km / 25 * 60))


# ---------------------------------------------------------------------------
# Component scores (0-100)
# ---------------------------------------------------------------------------


def budget_score(profile: StudentProfileView, unit: UnitCandidate) -> int:
    """Score how comfortably a unit fits the student's budget."""
    if profile.budget_max_sen <= 0 or unit.rent_sen > profile.budget_max_sen:
        return 0
    used = unit.rent_sen / profile.budget_max_sen
    # At or below 70% of budget scores 100; exactly at budget scores 76.
    return _clamp(100 - max(0.0, used - 0.70) * 80)


def commute_score(profile: StudentProfileView, unit: UnitCandidate) -> int:
    """Score a unit by its distance from campus."""
    if _exceeds_commute_limit(profile, unit):
        return 0
    km = commute_km(profile, unit)
    if km is None:
        return 65
    if km <= 2:
        return 100
    if km <= 5:
        return 90
    if km <= 10:
        return 75
    if km <= 15:
        return 55
    if km <= 25:
        return 40
    return 20


def amenities_score(profile: StudentProfileView, unit: UnitCandidate) -> int:
    """Score the share of preferred amenities a unit provides."""
    wanted = {normalize_amenity(a) for a in profile.prefs.amenities if a.strip()}
    if not wanted:
        return 70
    have = {normalize_amenity(a) for a in unit.amenities}
    return _clamp(100 * len(wanted & have) / len(wanted))


def room_type_score(profile: StudentProfileView, unit: UnitCandidate) -> int:
    """Score how well a unit's room type matches the preference."""
    wanted = normalize_room_type(profile.prefs.room_type)
    actual = normalize_room_type(unit.room_type)
    if not wanted or not actual:
        return 70
    if wanted == actual:
        return 100
    return ROOM_TYPE_COMPAT.get(wanted, {}).get(actual, 50)


def lease_score(profile: StudentProfileView, unit: UnitCandidate) -> int:
    """Score the unit's minimum lease against the student's lease."""
    score = 100.0
    if unit.min_lease_months > profile.lease_months:
        score -= min(70, (unit.min_lease_months - profile.lease_months) * 25)
    late_days = (unit.available_from - profile.move_in_date).days
    if late_days > 0:
        score -= min(60, late_days * 2)
    return _clamp(score)


def trust_score(unit: UnitCandidate) -> int:
    """Score listing trust from verification and photo count."""
    score = 40
    if unit.property_verified:
        score += 20
    if unit.agent_verified:
        score += 20
    if unit.photo_count >= 3:
        score += 20
    return min(100, score)


# ---------------------------------------------------------------------------
# Hard filters
# ---------------------------------------------------------------------------


def unit_passes_filters(profile: StudentProfileView, unit: UnitCandidate) -> bool:
    """Return whether a unit satisfies the hard constraints."""
    if unit.rent_sen > profile.budget_max_sen:
        return False
    if unit.min_lease_months > profile.lease_months:
        return False
    if (unit.available_from - profile.move_in_date).days > 30:
        return False
    wanted_gender = _norm(profile.prefs.gender)
    if wanted_gender and _norm(unit.gender_policy) not in ("any", wanted_gender):
        return False
    return not _exceeds_commute_limit(profile, unit)


def roommate_passes_filters(
    profile: StudentProfileView, roommate: RoommateCandidate
) -> bool:
    """Return whether a roommate satisfies the hard constraints."""
    if roommate.student_id == profile.student_id:
        return False
    if _norm(roommate.university) != _norm(profile.university):
        return False
    if _budget_overlap(profile, roommate) <= 0:
        return False
    if abs((roommate.move_in_date - profile.move_in_date).days) > 60:
        return False
    return abs(roommate.lease_months - profile.lease_months) <= 6


# ---------------------------------------------------------------------------
# Fit scores
# ---------------------------------------------------------------------------


def unit_fit(profile: StudentProfileView, unit: UnitCandidate) -> tuple[int, dict[str, int]]:
    """Compute the weighted unit-fit score and its breakdown."""
    breakdown = {
        "budget": budget_score(profile, unit),
        "commute": commute_score(profile, unit),
        "amenities": amenities_score(profile, unit),
        "lease": lease_score(profile, unit),
        "trust": trust_score(unit),
        "room_type": room_type_score(profile, unit),
    }
    total = sum(breakdown[key] * UNIT_WEIGHTS[key] for key in UNIT_WEIGHTS) / 100
    return _clamp(total), breakdown


def _budget_overlap(profile: StudentProfileView, roommate: RoommateCandidate) -> float:
    """Return the overlap between student and roommate budget ranges."""
    lo = max(profile.budget_min_sen, roommate.budget_min_sen)
    hi = min(profile.budget_max_sen, roommate.budget_max_sen)
    if hi <= lo:
        return 0.0
    union = max(profile.budget_max_sen, roommate.budget_max_sen) - min(
        profile.budget_min_sen, roommate.budget_min_sen
    )
    return (hi - lo) / union if union > 0 else 0.0


def _move_in_score(a: date, b: date) -> int:
    """Score how close two move-in dates are."""
    days = abs((a - b).days)
    if days == 0:
        return 100
    if days <= 7:
        return 92
    if days <= 14:
        return 84
    if days <= 30:
        return 70
    if days <= 45:
        return 55
    if days <= 60:
        return 40
    return 25


def _lease_match_score(a: int, b: int) -> int:
    """Score how close two lease lengths are."""
    diff = abs(a - b)
    if diff == 0:
        return 100
    if diff == 1:
        return 88
    if diff == 2:
        return 76
    if diff == 3:
        return 64
    if diff <= 6:
        return 45
    return 25


def _lifestyle_score(a: Prefs, b: Prefs) -> int:
    """Score shared lifestyle preferences between two students."""
    checks: list[float] = []
    if a.sleep and b.sleep:
        checks.append(1.0 if normalize_sleep(a.sleep) == normalize_sleep(b.sleep) else 0.0)
    if a.cleanliness is not None and b.cleanliness is not None:
        checks.append(1 - abs(a.cleanliness - b.cleanliness) / 4)
    if a.smoking is not None and b.smoking is not None:
        checks.append(1.0 if a.smoking == b.smoking else 0.0)
    if a.guests and b.guests:
        checks.append(1.0 if _norm(a.guests) == _norm(b.guests) else 0.0)
    if a.room_type and b.room_type:
        checks.append(
            1.0 if normalize_room_type(a.room_type) == normalize_room_type(b.room_type) else 0.0
        )
    if a.roommate_gender and b.gender:
        checks.append(1.0 if _norm(a.roommate_gender) in ("any", _norm(b.gender)) else 0.0)
    if not checks:
        return 65
    return _clamp(100 * sum(checks) / len(checks))


def _affinity_score(a: Prefs, b: Prefs) -> int:
    checks: list[tuple[float, float]] = []
    langs_a = {_norm(lang) for lang in a.languages if _norm(lang)}
    langs_b = {_norm(lang) for lang in b.languages if _norm(lang)}
    if langs_a and langs_b:
        shared_langs = len(langs_a & langs_b)
        min_langs = min(len(langs_a), len(langs_b))
        lang_score = (
            15.0
            if shared_langs == 0
            else min(100.0, 65.0 + 35.0 * shared_langs / min_langs)
        )
        checks.append((lang_score, 0.6))

    hobbies_a = {_norm(hobby) for hobby in a.hobbies if _norm(hobby)}
    hobbies_b = {_norm(hobby) for hobby in b.hobbies if _norm(hobby)}
    if hobbies_a and hobbies_b:
        shared_hobbies = len(hobbies_a & hobbies_b)
        min_hobbies = min(len(hobbies_a), len(hobbies_b))
        hobby_score = (
            25.0
            if shared_hobbies == 0
            else min(100.0, 45.0 + 55.0 * shared_hobbies / min_hobbies)
        )
        checks.append((hobby_score, 0.4))

    if not checks:
        base = 65.0
    else:
        total_weight = sum(weight for _, weight in checks)
        base = sum(score * weight for score, weight in checks) / total_weight

    nat_a = _norm(a.nationality)
    nat_b = _norm(b.nationality)
    same_nationality = (
        bool(nat_a and nat_b)
        and nat_a != PREFER_NOT_TO_SAY
        and nat_b != PREFER_NOT_TO_SAY
        and nat_a == nat_b
    )
    if same_nationality:
        base = min(100.0, base + 8.0)
    return _clamp(base)


def roommate_fit(
    profile: StudentProfileView, roommate: RoommateCandidate
) -> tuple[int, dict[str, int]]:
    """Compute the weighted roommate-fit score and its breakdown."""
    breakdown = {
        "university": 100 if _norm(roommate.university) == _norm(profile.university) else 35,
        "budget": _clamp(_budget_overlap(profile, roommate) * 100),
        "move_in": _move_in_score(profile.move_in_date, roommate.move_in_date),
        "lease": _lease_match_score(profile.lease_months, roommate.lease_months),
        "lifestyle": _lifestyle_score(profile.prefs, roommate.prefs),
        "affinity": _affinity_score(profile.prefs, roommate.prefs),
    }
    total = (
        sum(breakdown[key] * ROOMMATE_WEIGHTS[key] for key in ROOMMATE_WEIGHTS) / 100
    )
    return _clamp(total), breakdown


def band_for(score: int) -> Band:
    """Map a score to strong, good or stretch."""
    if score >= 80:
        return "strong"
    if score >= 65:
        return "good"
    return "stretch"


# ---------------------------------------------------------------------------
# Ranking + rules-only bundles
# ---------------------------------------------------------------------------


def rank_units(
    profile: StudentProfileView, units: list[UnitCandidate], limit: int
) -> list[UnitCandidate]:
    """Filter and rank candidate units for a student."""
    eligible = [u for u in units if unit_passes_filters(profile, u)]
    eligible.sort(key=lambda u: (-unit_fit(profile, u)[0], u.rent_sen))
    return eligible[:limit]


def rank_roommates(
    profile: StudentProfileView, roommates: list[RoommateCandidate], limit: int
) -> list[RoommateCandidate]:
    """Filter and rank candidate roommates for a student."""
    eligible = [r for r in roommates if roommate_passes_filters(profile, r)]
    eligible.sort(key=lambda r: (-roommate_fit(profile, r)[0], r.student_id))
    return eligible[:limit]


def _pick_roommates(
    profile: StudentProfileView,
    unit: UnitCandidate,
    roommates: list[RoommateCandidate],
    limit: int = 2,
) -> list[tuple[RoommateCandidate, int]]:
    """Choose up to two compatible roommates for a unit."""
    picked: list[tuple[RoommateCandidate, int]] = []
    for roommate in roommates:
        if len(picked) >= limit:
            break
        if roommate.student_id == profile.student_id:
            continue
        wanted = _norm(roommate.prefs.gender)
        if unit.gender_policy != "any" and wanted and wanted != _norm(unit.gender_policy):
            continue
        preferred = _norm(profile.prefs.roommate_gender)
        if preferred and preferred != "any" and wanted and wanted != preferred:
            continue
        picked.append((roommate, roommate_fit(profile, roommate)[0]))
    return picked


def _deterministic_why(
    profile: StudentProfileView,
    unit: UnitCandidate,
    roommates: list[tuple[RoommateCandidate, int]],
) -> str:
    """Build a factual fallback explanation for a bundle."""
    parts: list[str] = [f"RM{unit.rent_sen // 100:,} in {unit.area}"]
    minutes = commute_minutes(profile, unit)
    if minutes is not None:
        parts.append(f"~{minutes} min to {profile.university}")
    wanted = {normalize_amenity(a) for a in profile.prefs.amenities if a.strip()}
    if wanted:
        have = {normalize_amenity(a) for a in unit.amenities}
        parts.append(f"{len(wanted & have)}/{len(wanted)} preferred amenities")
    parts.append(f"{unit.min_lease_months}-month minimum lease")
    if roommates:
        parts.append(f"{len(roommates)} roommate match{'es' if len(roommates) > 1 else ''}")
        my_langs = {_norm(lang) for lang in profile.prefs.languages}
        shared_langs = [
            lang
            for roommate, _ in roommates
            for lang in roommate.prefs.languages
            if _norm(lang) in my_langs
        ]
        if shared_langs:
            parts.append(f"shared language ({shared_langs[0]})")
        my_hobbies = {_norm(hobby) for hobby in profile.prefs.hobbies}
        shared_hobbies = [
            hobby
            for roommate, _ in roommates
            for hobby in roommate.prefs.hobbies
            if _norm(hobby) in my_hobbies
        ]
        if shared_hobbies:
            parts.append(f"shared interest ({shared_hobbies[0]})")
    while len(" | ".join(parts)) > 320 and len(parts) > 1:
        parts.pop()
    return " | ".join(parts)[:320]


def _deterministic_tradeoffs(
    profile: StudentProfileView, unit: UnitCandidate
) -> list[str]:
    """Build fallback tradeoffs for a unit."""
    out: list[str] = []
    if unit.rent_sen >= profile.budget_max_sen * 0.9:
        out.append("Rent is close to your budget ceiling")
    late = (unit.available_from - profile.move_in_date).days
    if late > 0:
        out.append(f"Available {late} days after your move-in date")
    wanted = {normalize_amenity(a) for a in profile.prefs.amenities if a.strip()}
    missing = sorted(wanted - {normalize_amenity(a) for a in unit.amenities})
    if missing:
        out.append("Missing: " + ", ".join(missing[:3]))
    if not unit.property_verified:
        out.append("Listing is not yet verified")
    if unit.photo_count < 3:
        out.append("Fewer than 3 photos")
    if unit.gender_policy != "any":
        out.append(f"{unit.gender_policy.title()}-only unit")
    if room_type_score(profile, unit) < 50:
        out.append(
            f"Room type is {unit.room_type or 'unspecified'}, not {profile.prefs.room_type}"
        )
    return out[:4]


def _deterministic_verify(unit: UnitCandidate) -> list[str]:
    """Build fallback verification steps for a unit."""
    out: list[str] = []
    have = {normalize_amenity(a) for a in unit.amenities}
    if "wifi" not in have:
        out.append("Confirm wifi speed and provider")
    if unit.photo_count < 3:
        out.append("Request more photos")
    if not unit.agent_verified:
        out.append("Check agent verification")
    out.append("Confirm total move-in cost (deposit + first month)")
    return out[:3]


def fallback_bundles(
    profile: StudentProfileView,
    units: list[UnitCandidate],
    roommates: list[RoommateCandidate],
    max_bundles: int = 3,
) -> list[dict[str, Any]]:
    """Rules-only bundles, used as the kill-switch path and LLM fallback."""
    bundles: list[dict[str, Any]] = []
    for unit in units[:max_bundles]:
        fit, breakdown = unit_fit(profile, unit)
        picked = _pick_roommates(profile, unit, roommates)
        roommate_ids = [r.student_id for r, _ in picked]
        roommate_score = (
            round(sum(score for _, score in picked) / len(picked)) if picked else 0
        )
        score = _clamp(0.7 * fit + 0.3 * roommate_score) if picked else fit
        bundles.append(
            {
                "unit_id": unit.unit_id,
                "roommate_ids": roommate_ids,
                "unit_fit": fit,
                "roommate_fit": roommate_score,
                "score": score,
                "band": band_for(score),
                "why": _deterministic_why(profile, unit, picked),
                "tradeoffs": _deterministic_tradeoffs(profile, unit),
                "verify_next": _deterministic_verify(unit),
                "score_breakdown": breakdown,
            }
        )
    bundles.sort(key=lambda bundle: -bundle["score"])
    return bundles
