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
    AMENITY_ALIASES,
    _deterministic_tradeoffs,
    _deterministic_verify,
    _deterministic_why,
    band_for,
    commute_km,
    fallback_bundles,
    normalize_amenity,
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
CANONICAL_AMENITIES = (
    "wifi",
    "parking",
    "aircon",
    "washer",
    "gym",
    "pool",
    "security",
    "furnished",
    "kitchen",
    "balcony",
    "lift",
)

AMENITY_WORDS: dict[str, str] = {
    **AMENITY_ALIASES,
    **{name: name for name in CANONICAL_AMENITIES},
    "fitness center": "gym",
    "fitness centre": "gym",
    "elevator": "lift",
    "guard": "security",
    "gated": "security",
    "fully furnished": "furnished",
}


def _contains_phrase(text: str, phrase: str) -> bool:
    """Return whether a whole phrase appears in the text."""
    pattern = rf"(?<![a-z0-9]){re.escape(phrase)}(?![a-z0-9])"
    return re.search(pattern, text) is not None


PRICE_SUPERLATIVES: dict[str, str] = {
    "cheapest": "min",
    "least expensive": "min",
    "lowest rent": "min",
    "most affordable": "min",
    "priciest": "max",
    "most expensive": "max",
    "highest rent": "max",
}

DISTANCE_SUPERLATIVES: dict[str, str] = {
    "closest": "min",
    "nearest": "min",
    "shortest commute": "min",
}


def contains_contact(text: str) -> bool:
    """Return whether text contains a phone, email or chat link."""
    return any(pattern.search(text) for pattern in CONTACT_PATTERNS)


def _is_negated(text: str, phrase: str) -> bool:
    """Return whether a phrase is preceded by a negation."""
    index = text.find(phrase)
    if index == -1:
        return False
    window = text[max(0, index - 18) : index]
    if any(
        marker in window for marker in ("not ", "n't ", "never ", "hardly ", "without ")
    ):
        return True
    return re.search(r"(?<![a-z0-9])no\s+", window) is not None


def claims_false_comparison(
    text: str,
    unit: UnitCandidate,
    units: list[UnitCandidate],
    profile: StudentProfileView,
) -> bool:
    """Reject a superlative that the candidate facts do not support."""
    lowered = " ".join(text.lower().split())

    for phrase, direction in PRICE_SUPERLATIVES.items():
        if phrase not in lowered or _is_negated(lowered, phrase):
            continue
        rents = [candidate.rent_sen for candidate in units]
        if not rents:
            continue
        target = min(rents) if direction == "min" else max(rents)
        if unit.rent_sen != target:
            return True

    for phrase in DISTANCE_SUPERLATIVES:
        if phrase not in lowered or _is_negated(lowered, phrase):
            continue
        known: dict[str, float] = {}
        for candidate in units:
            distance = (
                candidate.commute_km
                if candidate.commute_km is not None
                else commute_km(profile, candidate)
            )
            if distance is not None:
                known[candidate.unit_id] = distance
        if not known:
            continue
        nearest_id = min(known, key=lambda unit_id: known[unit_id])
        if unit.unit_id != nearest_id:
            return True

    return False


def claims_missing_amenity(text: str, unit: UnitCandidate) -> bool:
    """Return whether text claims an amenity the unit lacks."""
    lowered = " ".join(text.lower().split())
    have = {normalize_amenity(a) for a in unit.amenities if a.strip()}
    for word, canonical in AMENITY_WORDS.items():
        if (
            _contains_phrase(lowered, word)
            and not _is_negated(lowered, word)
            and canonical not in have
        ):
            return True
    return False


def _clean_list(items: list[str], limit: int) -> list[str]:
    """Normalize, filter and cap a list of short strings."""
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
        if (
            contains_contact(why)
            or claims_missing_amenity(why, unit)
            or claims_false_comparison(why, unit, units, profile)
        ):
            warnings.append("Replaced an unverified explanation with deterministic copy.")
            why = _deterministic_why(
                profile, unit, [(r, roommate_fit(profile, r)[0]) for r in selected]
            )

        tradeoffs = [
            item
            for item in _clean_list(bundle.tradeoffs, 4)
            if not claims_false_comparison(item, unit, units, profile)
        ] or _deterministic_tradeoffs(profile, unit)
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


def backfill_bundles(
    profile: StudentProfileView,
    units: list[UnitCandidate],
    roommates: list[RoommateCandidate],
    bundles: list[dict[str, Any]],
    max_bundles: int = 3,
) -> list[dict[str, Any]]:
    target = min(max_bundles, len(units))
    if len(bundles) >= target:
        return bundles
    seen = {bundle["unit_id"] for bundle in bundles}
    missing_units = [unit for unit in units if unit.unit_id not in seen]
    needed = target - len(bundles)
    extras = fallback_bundles(profile, missing_units, roommates, max_bundles=needed)
    combined = [*bundles, *extras[:needed]]
    combined.sort(key=lambda bundle: -int(bundle["score"]))
    return combined
