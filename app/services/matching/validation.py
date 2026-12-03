"""Fact-check and normalise bundles before persistence.

Scores are always recomputed from the deterministic rubric; the model only
contributes prose, and that prose is rejected if it leaks contact data or
claims an amenity the unit does not have.
"""

from __future__ import annotations

import re
from typing import Any

from app.services.matching.schemas import (
    LLMBundle,
    RoommateCandidate,
    StudentProfileView,
    UnitCandidate,
)
from app.services.matching.scoring import (
    _deterministic_tradeoffs,
    _deterministic_verify,
    _deterministic_why,
    band_for,
    roommate_fit,
    unit_fit,
)

CONTACT_PATTERNS = [
    re.compile(r"(?:\+?6?0)1\d[\s.-]?\d{3,4}[\s.-]?\d{4}"),  # MY mobile
    re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"),
    re.compile(r"(?:wa\.me|api\.whatsapp\.com|t\.me|telegram|whatsapp)", re.IGNORECASE),
]

# Amenity words that may appear in explanations. If the model claims one the
# unit does not list, we discard its prose instead of risking a false claim.
AMENITY_WORDS: dict[str, str] = {
    "wifi": "wifi",
    "wi-fi": "wifi",
    "parking": "parking",
    "aircon": "aircon",
    "air-conditioned": "aircon",
    "air conditioned": "aircon",
    "washer": "washer",
    "washing machine": "washer",
    "gym": "gym",
    "pool": "pool",
    "security": "security",
    "furnished": "furnished",
    "kitchen": "kitchen",
    "balcony": "balcony",
    "lift": "lift",
}


def contains_contact(text: str) -> bool:
    return any(pattern.search(text) for pattern in CONTACT_PATTERNS)


def claims_missing_amenity(text: str, unit: UnitCandidate) -> bool:
    lowered = text.lower()
    have = {a.strip().lower() for a in unit.amenities}
    for word, canonical in AMENITY_WORDS.items():
        if word in lowered and canonical not in have:
            return True
    return False


def _clean_list(items: list[str], limit: int) -> list[str]:
    out: list[str] = []
    for item in items:
        text = " ".join(str(item).split()).strip()
        if not text or contains_contact(text):
            continue
        out.append(text[:160])
        if len(out) >= limit:
            break
    return out


def validate_bundles(
    profile: StudentProfileView,
    units: list[UnitCandidate],
    roommates: list[RoommateCandidate],
    raw_bundles: list[dict[str, Any]],
    max_bundles: int = 3,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Return (validated bundles, warnings). Unknown ids are dropped, not trusted."""
    unit_map = {u.unit_id: u for u in units}
    roommate_map = {r.student_id: r for r in roommates}
    validated: list[dict[str, Any]] = []
    warnings: list[str] = []
    seen_units: set[str] = set()

    for raw in raw_bundles:
        try:
            bundle = LLMBundle.model_validate(raw)
        except Exception:
            warnings.append("Dropped a malformed bundle.")
            continue

        unit = unit_map.get(bundle.unit_id)
        if unit is None:
            warnings.append("Dropped a bundle with an unknown unit id.")
            continue
        if unit.unit_id in seen_units:
            continue

        selected = [
            roommate_map[rid]
            for rid in bundle.roommate_ids
            if rid in roommate_map and rid != profile.student_id
        ][:2]

        fit, breakdown = unit_fit(profile, unit)
        if selected:
            roommate_score = round(
                sum(roommate_fit(profile, r)[0] for r in selected) / len(selected)
            )
            score = max(0, min(100, round(0.7 * fit + 0.3 * roommate_score)))
        else:
            roommate_score = 0
            score = fit

        why = " ".join(bundle.why.split())
        if contains_contact(why) or claims_missing_amenity(why, unit):
            warnings.append("Replaced an unverified explanation with deterministic copy.")
            why = _deterministic_why(
                profile, unit, [(r, roommate_fit(profile, r)[0]) for r in selected]
            )

        tradeoffs = _clean_list(bundle.tradeoffs, 4) or _deterministic_tradeoffs(profile, unit)
        verify_next = _clean_list(bundle.verify_next, 4) or _deterministic_verify(unit)

        validated.append(
            {
                "unit_id": unit.unit_id,
                "roommate_ids": [r.student_id for r in selected],
                "unit_fit": fit,
                "roommate_fit": roommate_score,
                "score": score,
                "band": band_for(score),
                "why": why[:320],
                "tradeoffs": tradeoffs,
                "verify_next": verify_next,
                "score_breakdown": breakdown,
            }
        )
        seen_units.add(unit.unit_id)
        if len(validated) >= max_bundles:
            break

    return validated, warnings
