"""Golden-set evaluation for the deterministic matching path.

Five hand-written student profiles run through the same rules-only pipeline
used when the LLM is disabled. The test records a pass rate and fails if any
profile breaks the contract (unknown ids, bad scores, contact leaks).
"""

from __future__ import annotations

from dataclasses import dataclass

from app.services.matching.schemas import Prefs
from app.services.matching.scoring import (
    UNIT_WEIGHTS,
    band_for,
    fallback_bundles,
    rank_roommates,
    rank_units,
)
from app.services.matching.validation import contains_contact
from tests.helpers import make_profile, roommate_set, unit_set


@dataclass(frozen=True)
class GoldenCase:
    """One hand-written evaluation case."""
    name: str
    profile_kwargs: dict[str, object]
    prefs: Prefs
    expect_match: bool


def _prefs(**overrides: object) -> Prefs:
    """Parse stored JSON preferences into the typed Prefs model."""
    base = dict(
        amenities=["wifi", "aircon", "parking", "washer"],
        sleep="early",
        cleanliness=4,
        smoking=False,
        guests="rarely",
        gender="female",
        roommate_gender="female",
        room_type="single",
    )
    base.update(overrides)
    return Prefs(**base)


CASES = [
    GoldenCase(
        name="aina_sunway_female_early",
        profile_kwargs={
            "student_id": "stu_aina",
            "university": "Sunway University",
            "budget_min_sen": 50000,
            "budget_max_sen": 90000,
            "lease_months": 12,
        },
        prefs=_prefs(),
        expect_match=True,
    ),
    GoldenCase(
        name="bala_sunway_male_late",
        profile_kwargs={
            "student_id": "stu_bala",
            "university": "Sunway University",
            "budget_min_sen": 40000,
            "budget_max_sen": 70000,
            "lease_months": 12,
        },
        prefs=_prefs(
            gender="male",
            roommate_gender="male",
            sleep="late",
            smoking=True,
            room_type="sharing",
            amenities=["wifi"],
        ),
        expect_match=True,
    ),
    GoldenCase(
        name="priya_sunway_any_gender",
        profile_kwargs={
            "student_id": "stu_priya",
            "university": "Sunway University",
            "budget_min_sen": 60000,
            "budget_max_sen": 100000,
            "lease_months": 12,
        },
        prefs=_prefs(gender=None, roommate_gender="any", amenities=["wifi", "aircon"]),
        expect_match=True,
    ),
    GoldenCase(
        name="chen_tight_budget_no_match",
        profile_kwargs={
            "student_id": "stu_chen",
            "university": "Sunway University",
            "budget_min_sen": 30000,
            "budget_max_sen": 45000,
            "lease_months": 12,
        },
        prefs=_prefs(gender=None, roommate_gender="any"),
        expect_match=False,
    ),
    GoldenCase(
        name="daniel_long_lease",
        profile_kwargs={
            "student_id": "stu_daniel",
            "university": "Sunway University",
            "budget_min_sen": 50000,
            "budget_max_sen": 90000,
            "lease_months": 18,
        },
        prefs=_prefs(gender=None, roommate_gender="any", amenities=["wifi"]),
        expect_match=True,
    ),
]


def _check_bundle(
    bundle: dict[str, object],
    *,
    profile_id: str,
    unit_ids: set[str],
    roommate_ids: set[str],
) -> None:
    """Assert the shape and safety of one generated bundle."""
    unit_id = bundle["unit_id"]
    assert isinstance(unit_id, str)
    assert unit_id in unit_ids

    bundle_roommates = bundle["roommate_ids"]
    assert isinstance(bundle_roommates, list)
    assert set(bundle_roommates) <= roommate_ids
    assert profile_id not in bundle_roommates

    score = bundle["score"]
    assert isinstance(score, int)
    assert 0 <= score <= 100
    assert bundle["band"] == band_for(score)

    unit_fit = bundle["unit_fit"]
    roommate_fit = bundle["roommate_fit"]
    assert isinstance(unit_fit, int) and 0 <= unit_fit <= 100
    assert isinstance(roommate_fit, int) and 0 <= roommate_fit <= 100

    why = bundle["why"]
    assert isinstance(why, str)
    assert why.strip()
    assert len(why) <= 320
    assert not contains_contact(why)

    breakdown = bundle["score_breakdown"]
    assert isinstance(breakdown, dict)
    assert set(breakdown) == set(UNIT_WEIGHTS)
    assert all(isinstance(value, int) and 0 <= value <= 100 for value in breakdown.values())

    tradeoffs = bundle["tradeoffs"]
    verify_next = bundle["verify_next"]
    assert isinstance(tradeoffs, list) and len(tradeoffs) <= 4
    assert isinstance(verify_next, list) and len(verify_next) <= 3


def test_golden_set_passes_all_cases() -> None:
    """Test golden set passes all cases."""
    units = unit_set()
    roommates = roommate_set()
    passed = 0

    for case in CASES:
        profile = make_profile(prefs=case.prefs, **case.profile_kwargs)
        ranked_units = rank_units(profile, units, 8)
        ranked_roommates = rank_roommates(profile, roommates, 12)
        bundles = fallback_bundles(profile, ranked_units, ranked_roommates)

        if not case.expect_match:
            assert bundles == [], f"{case.name} expected no match"
            passed += 1
            continue

        assert 1 <= len(bundles) <= 3, f"{case.name} expected at least one bundle"
        unit_ids = {unit.unit_id for unit in ranked_units}
        roommate_ids = {roommate.student_id for roommate in ranked_roommates}
        for bundle in bundles:
            _check_bundle(
                bundle,
                profile_id=profile.student_id,
                unit_ids=unit_ids,
                roommate_ids=roommate_ids,
            )
        passed += 1

    pass_rate = passed / len(CASES)
    assert pass_rate == 1.0, f"golden pass rate was {pass_rate:.0%}"
