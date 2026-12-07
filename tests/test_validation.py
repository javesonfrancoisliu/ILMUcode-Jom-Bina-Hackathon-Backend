"""Fact-check / validation gate tests."""

from __future__ import annotations

from app.services.matching.scoring import fallback_bundles, rank_roommates, rank_units
from app.services.matching.validation import (
    backfill_bundles,
    claims_missing_amenity,
    contains_contact,
    validate_bundles,
)
from tests.helpers import make_profile, make_unit, roommate_set, unit_set


def _raw(unit_id: str = "un_close", **overrides) -> dict:
    """Build a raw model bundle for validation tests."""
    data = dict(
        unit_id=unit_id,
        roommate_ids=["stu_nurul"],
        unit_fit=99,
        roommate_fit=99,
        score=99,
        why="Great fit near campus.",
        tradeoffs=["No covered parking"],
        verify_next=["Confirm wifi speed"],
        score_breakdown={"budget": 99},
    )
    data.update(overrides)
    return data


def _context():
    """Build the profile, unit and roommate fixture."""
    profile = make_profile()
    units = rank_units(profile, unit_set(), 8)
    roommates = rank_roommates(profile, roommate_set(), 12)
    return profile, units, roommates


def test_unknown_unit_is_dropped() -> None:
    """Test unknown unit is dropped."""
    profile, units, roommates = _context()
    bundles, warnings = validate_bundles(profile, units, roommates, [_raw("un_missing")])
    assert bundles == []
    assert any("unknown unit" in w for w in warnings)


def test_duplicate_units_are_dropped() -> None:
    """Test duplicate units are dropped."""
    profile, units, roommates = _context()
    bundles, _ = validate_bundles(
        profile, units, roommates, [_raw("un_close"), _raw("un_close")]
    )
    assert len(bundles) == 1


def test_scores_are_recomputed_not_trusted() -> None:
    """Test scores are recomputed not trusted."""
    profile, units, roommates = _context()
    bundles, _ = validate_bundles(profile, units, roommates, [_raw(score=1, unit_fit=1)])
    assert bundles[0]["score"] >= 1
    assert bundles[0]["score_breakdown"] != {"budget": 99}
    assert set(bundles[0]["score_breakdown"]) == {
        "budget",
        "commute",
        "amenities",
        "lease",
        "trust",
        "room_type",
    }


def test_contact_details_in_explanation_are_replaced() -> None:
    """Test contact details in explanation are replaced."""
    profile, units, roommates = _context()
    bundles, warnings = validate_bundles(
        profile, units, roommates, [_raw(why="Call the agent at +60123456789 now!")]
    )
    assert "+60" not in bundles[0]["why"]
    assert "@" not in bundles[0]["why"]
    assert any("unverified explanation" in w for w in warnings)


def test_email_in_tradeoffs_is_removed() -> None:
    """Test email in tradeoffs is removed."""
    profile, units, roommates = _context()
    bundles, _ = validate_bundles(
        profile, units, roommates, [_raw(tradeoffs=["Email faizal@example.com"])]
    )
    assert all("@" not in item for item in bundles[0]["tradeoffs"])


def test_claimed_missing_amenity_replaces_copy() -> None:
    """Test claimed missing amenity replaces copy."""
    profile, units, roommates = _context()
    no_parking = next(u for u in units if u.unit_id == "un_cheap")
    assert claims_missing_amenity("Free parking included", no_parking) is True
    bundles, warnings = validate_bundles(
        profile, units, roommates, [_raw(unit_id="un_cheap", why="Free parking included!")]
    )
    assert "parking" not in bundles[0]["why"].lower()
    assert any("unverified explanation" in w for w in warnings)


def test_false_price_superlative_replaces_copy() -> None:
    """Test false price superlative replaces copy."""
    profile, units, roommates = _context()
    bundles, warnings = validate_bundles(
        profile,
        units,
        roommates,
        [_raw(unit_id="un_close", why="This is the priciest option at RM680.")],
    )
    assert "priciest" not in bundles[0]["why"].lower()
    assert any("unverified explanation" in warning for warning in warnings)


def test_true_price_superlative_is_kept() -> None:
    """Test true price superlative is kept."""
    profile, units, roommates = _context()
    bundles, warnings = validate_bundles(
        profile,
        units,
        roommates,
        [_raw(unit_id="un_far", why="This is the priciest option.")],
    )
    assert bundles[0]["why"] == "This is the priciest option."
    assert warnings == []


def test_negated_superlative_is_not_treated_as_a_claim() -> None:
    """Test negated superlative is not treated as a claim."""
    profile, units, roommates = _context()
    bundles, warnings = validate_bundles(
        profile,
        units,
        roommates,
        [_raw(unit_id="un_close", why="This is not the cheapest option.")],
    )
    assert bundles[0]["why"] == "This is not the cheapest option."
    assert warnings == []


def test_false_closest_claim_replaces_copy() -> None:
    """Test false closest claim replaces copy."""
    profile, units, roommates = _context()
    bundles, warnings = validate_bundles(
        profile,
        units,
        roommates,
        [_raw(unit_id="un_far", why="The closest unit to campus.")],
    )
    assert "closest" not in bundles[0]["why"].lower()
    assert any("unverified explanation" in warning for warning in warnings)


def test_amenity_synonyms_are_checked() -> None:
    """Test amenity synonyms are checked."""
    with_gym = make_unit("un_gym", amenities=["wifi", "gym"])
    without_gym = make_unit("un_no_gym", amenities=["wifi"])
    with_lift = make_unit("un_lift", amenities=["lift"])
    without_aircon = make_unit("un_no_ac", amenities=["wifi"])

    assert claims_missing_amenity("Fitness center included", with_gym) is False
    assert claims_missing_amenity("Fitness center included", without_gym) is True
    assert claims_missing_amenity("Elevator access", with_lift) is False
    assert claims_missing_amenity("Easy access to campus", without_aircon) is False


def test_unknown_roommates_are_dropped() -> None:
    """Test unknown roommates are dropped."""
    profile, units, roommates = _context()
    bundles, _ = validate_bundles(
        profile, units, roommates, [_raw(roommate_ids=["stu_ghost"])]
    )
    assert bundles[0]["roommate_ids"] == []


def test_self_is_never_a_roommate() -> None:
    """Test self is never a roommate."""
    profile, units, roommates = _context()
    bundles, _ = validate_bundles(
        profile, units, roommates, [_raw(roommate_ids=[profile.student_id])]
    )
    assert profile.student_id not in bundles[0]["roommate_ids"]


def test_max_three_bundles() -> None:
    """Test max three bundles."""
    profile, units, roommates = _context()
    raws = [_raw(unit_id) for unit_id in ["un_close", "un_cheap", "un_far", "un_male"]]
    bundles, _ = validate_bundles(profile, units, roommates, raws, max_bundles=3)
    assert len(bundles) == 3


def test_fallback_bundles_pass_validation_unchanged() -> None:
    """Test fallback bundles pass validation unchanged."""
    profile, units, roommates = _context()
    raw = fallback_bundles(profile, units, roommates, 3)
    validated, warnings = validate_bundles(profile, units, roommates, raw, 3)
    assert len(validated) == len(raw)
    assert warnings == []


def test_contains_contact_catches_phone_and_email() -> None:
    """Test contains contact catches phone and email."""
    assert contains_contact("WhatsApp me at +60 12-345 6789")
    assert contains_contact("faizal@example.com")
    assert contains_contact("wa.me/60123")
    assert not contains_contact("RM680, 12 minutes to campus")


def test_claims_missing_amenity_normalizes_and_ignores_negations() -> None:
    with_aliases = make_unit(
        "un_washer", amenities=["washing_machine", "air conditioner"]
    )
    without = make_unit("un_plain", amenities=["wifi"])

    assert claims_missing_amenity("Includes washer and aircon", with_aliases) is False
    assert claims_missing_amenity("Washing machine included", without) is True
    assert claims_missing_amenity("No parking and not aircon", without) is False
    assert claims_missing_amenity("Without washer", without) is False


def test_backfill_bundles_fills_partial_llm_results_without_duplicates() -> None:
    profile, units, roommates = _context()
    validated, _ = validate_bundles(
        profile,
        units,
        roommates,
        [_raw("un_far")],
        max_bundles=3,
    )
    assert len(validated) == 1
    filled = backfill_bundles(profile, units, roommates, validated, max_bundles=3)
    assert len(filled) == 3
    ids = [bundle["unit_id"] for bundle in filled]
    assert len(set(ids)) == 3
    assert "un_far" in ids
    assert [bundle["score"] for bundle in filled] == sorted(
        (bundle["score"] for bundle in filled), reverse=True
    )
