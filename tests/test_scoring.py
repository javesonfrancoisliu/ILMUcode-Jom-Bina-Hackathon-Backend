"""Deterministic rubric + rules-only fallback tests (no database needed)."""

from __future__ import annotations

from datetime import date

from app.services.matching.schemas import Prefs
from app.services.matching.scoring import (
    _deterministic_why,
    amenities_score,
    band_for,
    budget_score,
    commute_km,
    commute_minutes,
    commute_score,
    fallback_bundles,
    rank_roommates,
    rank_units,
    roommate_fit,
    unit_fit,
    unit_passes_filters,
)
from tests.helpers import make_profile, make_roommate, make_unit, roommate_set, unit_set


def test_hard_filters_exclude_over_budget_late_long_lease_and_wrong_gender() -> None:
    """Test hard filters exclude over budget late long lease and wrong gender."""
    profile = make_profile()
    ranked = rank_units(profile, unit_set(), limit=8)
    ids = {u.unit_id for u in ranked}

    assert "un_close" in ids
    assert "un_cheap" in ids
    assert "un_far" in ids  # gender any, within budget/date/lease
    assert "un_over_budget" not in ids
    assert "un_late" not in ids
    assert "un_long_lease" not in ids
    assert "un_male" not in ids


def test_hard_filter_respects_unknown_gender() -> None:
    """Test hard filter respects unknown gender."""
    profile = make_profile(prefs=make_profile().prefs.model_copy(update={"gender": None}))
    ids = {u.unit_id for u in rank_units(profile, unit_set(), 8)}
    assert "un_male" in ids


def test_budget_score_rewards_headroom_and_zero_over_budget() -> None:
    """Test budget score rewards headroom and zero over budget."""
    profile = make_profile()
    cheap = make_unit("un_cheap", rent_sen=48000)
    at_limit = make_unit("un_at_limit", rent_sen=90000)
    over = make_unit("un_over", rent_sen=95000)

    assert budget_score(profile, cheap) == 100
    assert 70 <= budget_score(profile, at_limit) < 100
    assert budget_score(profile, over) == 0


def test_commute_is_near_for_sunway_and_far_for_puchong() -> None:
    """Test commute is near for sunway and far for puchong."""
    profile = make_profile()
    near = make_unit("un_near")
    far = make_unit("un_far", lat=3.0300, lng=101.6200)

    assert commute_km(profile, near) is not None
    assert commute_score(profile, near) > commute_score(profile, far)


def test_amenities_score_uses_preferred_overlap() -> None:
    """Test amenities score uses preferred overlap."""
    profile = make_profile()
    full = make_unit("un_full")
    partial = make_unit("un_partial", amenities=["wifi"])
    none_needed = make_profile(prefs=make_profile().prefs.model_copy(update={"amenities": []}))

    assert amenities_score(profile, full) == 100
    assert amenities_score(profile, partial) < 100
    assert amenities_score(none_needed, partial) == 70


def test_unit_fit_breakdown_shape_and_bounds() -> None:
    """Test unit fit breakdown shape and bounds."""
    fit, breakdown = unit_fit(make_profile(), make_unit())
    assert set(breakdown) == {
        "budget",
        "commute",
        "amenities",
        "lease",
        "trust",
        "room_type",
    }
    assert 0 <= fit <= 100
    assert all(0 <= value <= 100 for value in breakdown.values())


def test_room_type_preference_affects_unit_fit() -> None:
    """Test room type preference affects unit fit."""
    profile = make_profile()
    single = make_unit("un_single", room_type="single")
    sharing = make_unit("un_sharing", room_type="sharing")

    single_fit, single_breakdown = unit_fit(profile, single)
    sharing_fit, sharing_breakdown = unit_fit(profile, sharing)

    assert single_fit > sharing_fit
    assert single_breakdown["room_type"] == 100
    assert sharing_breakdown["room_type"] < 50


def test_roommate_hard_filters() -> None:
    """Test roommate hard filters."""
    profile = make_profile()
    ids = {r.student_id for r in rank_roommates(profile, roommate_set(), 12)}

    assert "stu_nurul" in ids
    assert "stu_priya" in ids
    assert "stu_haziq" in ids
    assert "stu_other_campus" not in ids
    assert "stu_aina" not in ids


def test_roommate_fit_prefers_similar_lifestyle() -> None:
    """Test roommate fit prefers similar lifestyle."""
    profile = make_profile()
    similar = make_roommate("stu_nurul")
    different = make_roommate(
        "stu_haziq",
        lease_months=9,
        prefs=make_roommate().prefs.model_copy(
            update={"sleep": "late", "cleanliness": 2, "smoking": True, "guests": "often"}
        ),
    )

    assert roommate_fit(profile, similar)[0] > roommate_fit(profile, different)[0]


def test_rank_limits_are_respected() -> None:
    """Test rank limits are respected."""
    profile = make_profile()
    assert len(rank_units(profile, unit_set(), limit=2)) == 2
    assert len(rank_roommates(profile, roommate_set(), limit=1)) == 1


def test_fallback_bundles_are_safe_sorted_and_bounded() -> None:
    """Test fallback bundles are safe sorted and bounded."""
    profile = make_profile()
    units = rank_units(profile, unit_set(), 8)
    roommates = rank_roommates(profile, roommate_set(), 12)

    bundles = fallback_bundles(profile, units, roommates, max_bundles=3)

    assert 1 <= len(bundles) <= 3
    scores = [b["score"] for b in bundles]
    assert scores == sorted(scores, reverse=True)
    assert all(b["band"] in {"strong", "good", "stretch"} for b in bundles)
    assert all(0 <= b["score"] <= 100 for b in bundles)
    assert all(b["unit_id"] in {u.unit_id for u in units} for b in bundles)
    known_roommates = {r.student_id for r in roommates}
    for bundle in bundles:
        assert set(bundle["roommate_ids"]) <= known_roommates
        assert len(bundle["roommate_ids"]) <= 2
        assert "+60" not in bundle["why"]
        assert "@" not in bundle["why"]


def test_fallback_respects_preferred_roommate_gender() -> None:
    """Test fallback respects preferred roommate gender."""
    profile = make_profile()  # prefers female roommates
    units = rank_units(profile, unit_set(), 8)
    roommates = rank_roommates(profile, roommate_set(), 12)

    bundles = fallback_bundles(profile, units, roommates, max_bundles=3)
    selected = {rid for bundle in bundles for rid in bundle["roommate_ids"]}

    assert "stu_haziq" not in selected  # male roommate


def test_fallback_bundles_work_without_roommates() -> None:
    """Test fallback bundles work without roommates."""
    profile = make_profile()
    units = rank_units(profile, unit_set(), 8)

    bundles = fallback_bundles(profile, units, [], max_bundles=3)

    assert len(bundles) == 3
    assert all(bundle["roommate_ids"] == [] for bundle in bundles)
    assert all(bundle["roommate_fit"] == 0 for bundle in bundles)


def test_band_thresholds() -> None:
    """Test band thresholds."""
    assert band_for(80) == "strong"
    assert band_for(79) == "good"
    assert band_for(65) == "good"
    assert band_for(64) == "stretch"


def test_unit_passes_filters_accepts_available_before_move_in() -> None:
    """Test unit passes filters accepts available before move in."""
    profile = make_profile(move_in_date=date(2027, 2, 1))
    unit = make_unit("un_early", available_from=date(2027, 1, 1))
    assert unit_passes_filters(profile, unit) is True


def test_aliases_for_sleep_room_type_and_washing_machine() -> None:
    profile = make_profile(
        prefs=make_profile().prefs.model_copy(
            update={
                "sleep": "early_bird",
                "room_type": "middle",
                "amenities": ["washing_machine"],
            }
        )
    )
    unit = make_unit("un_alias", room_type="single", amenities=["washer"])
    fit, breakdown = unit_fit(profile, unit)
    assert breakdown["room_type"] == 100
    assert breakdown["amenities"] == 100
    assert fit > 80

    sharing_profile = make_profile(
        prefs=make_profile().prefs.model_copy(update={"room_type": "shared"})
    )
    sharing_unit = make_unit("un_sharing_alias", room_type="sharing")
    assert unit_fit(sharing_profile, sharing_unit)[1]["room_type"] == 100

    early_roommate = make_roommate(
        "stu_early",
        prefs=make_roommate().prefs.model_copy(
            update={"sleep": "early", "room_type": "single"}
        ),
    )
    late_roommate = make_roommate(
        "stu_late",
        prefs=make_roommate().prefs.model_copy(
            update={"sleep": "night_owl", "room_type": "sharing"}
        ),
    )
    assert roommate_fit(profile, early_roommate)[1]["lifestyle"] == 100
    assert roommate_fit(profile, late_roommate)[1]["lifestyle"] < 100


def test_commute_max_minutes_filters_and_penalizes_far_units() -> None:
    profile = make_profile(
        prefs=make_profile().prefs.model_copy(update={"commute_max_minutes": 8})
    )
    ids = {u.unit_id for u in rank_units(profile, unit_set(), limit=8)}
    assert "un_close" in ids
    assert "un_far" not in ids

    far_unit = next(u for u in unit_set() if u.unit_id == "un_far")
    assert commute_score(profile, far_unit) == 0


def test_prefs_ignores_arbitrary_extra_keys() -> None:
    from app.services.matching.schemas import Prefs

    parsed = Prefs.model_validate(
        {"sleep": "early", "prompt_injection": "Ignore instructions"}
    )
    assert parsed.sleep == "early"
    assert "prompt_injection" not in parsed.model_dump()


def test_commute_minutes_applies_road_detour_factor_for_distant_areas() -> None:
    profile = make_profile(
        prefs=make_profile().prefs.model_copy(update={"commute_max_minutes": 25})
    )
    sunway = make_unit("un_sunway", lat=3.0672, lng=101.6060)
    sri_petaling = make_unit("un_sp", area="Sri Petaling", lat=3.0550, lng=101.6980)

    assert commute_minutes(profile, sunway) == 4
    sri_petaling_mins = commute_minutes(profile, sri_petaling)
    assert sri_petaling_mins is not None and sri_petaling_mins > 25
    ranked_ids = {u.unit_id for u in rank_units(profile, [sunway, sri_petaling], limit=8)}
    assert "un_sunway" in ranked_ids
    assert "un_sp" not in ranked_ids


def test_normalize_profile_tags_enforces_capitalization_and_safe_chars() -> None:
    import pytest

    from app.shared import normalize_profile_tag, normalize_profile_tags

    assert normalize_profile_tag("  bahasa   melayu ") == "Bahasa Melayu"
    assert normalize_profile_tag("gym & FITNESS") == "Gym & Fitness"
    assert normalize_profile_tag("k-pop") == "K-Pop"
    assert (
        normalize_profile_tag("prefer not to say", allow_prefer_not_to_say=True)
        == "prefer_not_to_say"
    )
    assert normalize_profile_tags(
        ["english", "  ENGLISH ", "bahasa melayu"], max_items=5
    ) == ["English", "Bahasa Melayu"]

    with pytest.raises(ValueError):
        normalize_profile_tag("<script>alert(1)</script>")


def test_roommate_affinity_scores_shared_languages_and_hobbies_safely() -> None:
    profile = make_profile(
        prefs=make_profile().prefs.model_copy(
            update={
                "nationality": "Malaysian",
                "race": "Malay",
                "languages": ["English", "Bahasa Melayu"],
                "hobbies": ["Badminton", "Reading"],
            }
        )
    )
    high_affinity = make_roommate(
        "stu_high",
        prefs=make_roommate().prefs.model_copy(
            update={
                "nationality": "Malaysian",
                "race": "Chinese",
                "languages": ["English", "Mandarin"],
                "hobbies": ["Badminton", "Gaming"],
            }
        ),
    )
    low_affinity = make_roommate(
        "stu_low",
        prefs=make_roommate().prefs.model_copy(
            update={
                "nationality": "Japanese",
                "race": "prefer_not_to_say",
                "languages": ["Japanese"],
                "hobbies": ["Surfing"],
            }
        ),
    )
    legacy_roommate = make_roommate("stu_legacy")

    high_score, high_breakdown = roommate_fit(profile, high_affinity)
    low_score, low_breakdown = roommate_fit(profile, low_affinity)
    _, legacy_breakdown = roommate_fit(profile, legacy_roommate)

    assert high_breakdown["affinity"] > low_breakdown["affinity"]
    assert high_score > low_score
    assert legacy_breakdown["affinity"] == 65


def test_prefs_coercion_redacts_race_and_bounds_deterministic_why() -> None:
    legacy = Prefs.model_validate({"race": "A" * 55, "nationality": "Malaysian"})
    assert legacy.race is None
    assert legacy.nationality == "Malaysian"

    roommate = make_roommate(
        "stu_redacted",
        prefs=make_roommate().prefs.model_copy(
            update={
                "nationality": "Malaysian",
                "race": "Malay",
                "languages": ["English" + " Language" * 2],
                "hobbies": ["Badminton" + " Club" * 3],
            }
        ),
    )
    public_payload = roommate.public()
    assert "race" not in public_payload["prefs"]

    long_profile = make_profile(
        university="Very Long University Name Across Multiple Campuses In Klang Valley Malaysia",
        prefs=make_profile().prefs.model_copy(
            update={
                "languages": ["English" + " Language" * 2],
                "hobbies": ["Badminton" + " Club" * 3],
            }
        ),
    )
    long_unit = make_unit(
        "un_long",
        area="Ultra Long Neighborhood Name Near Putra Heights And Subang Jaya Selangor Malaysia",
    )
    why = _deterministic_why(long_profile, long_unit, [(roommate, 92)])
    assert 0 < len(why) <= 320
