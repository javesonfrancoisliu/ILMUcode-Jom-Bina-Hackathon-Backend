"""Typed contracts shared by scoring, the LLM loop, validation and persistence."""

from __future__ import annotations

from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_validator

from app.shared import normalize_profile_tag, normalize_profile_tags

RunStatus = Literal["queued", "running", "complete", "needs_input", "no_match", "failed"]
Band = Literal["strong", "good", "stretch"]


class Prefs(BaseModel):
    """Lifestyle answers from ``student_profiles.prefs`` (jsonb)."""

    model_config = ConfigDict(extra="ignore")

    amenities: list[str] = Field(default_factory=list, max_length=20)
    commute_max_minutes: int | None = None
    gender: str | None = Field(default=None, max_length=16)
    roommate_gender: str | None = Field(default=None, max_length=16)
    sleep: str | None = Field(default=None, max_length=16)
    cleanliness: int | None = Field(default=None, ge=1, le=5)
    smoking: bool | None = None
    guests: str | None = Field(default=None, max_length=16)
    room_type: str | None = Field(default=None, max_length=16)
    nationality: str | None = Field(default=None, max_length=60)
    race: str | None = Field(default=None, max_length=48)
    languages: list[str] = Field(default_factory=list, max_length=8)
    hobbies: list[str] = Field(default_factory=list, max_length=10)

    @field_validator("nationality", "race", mode="before")
    @classmethod
    def coerce_optional_background(
        cls, value: object, info: ValidationInfo
    ) -> str | None:
        if not isinstance(value, str):
            return None
        cleaned = " ".join(value.split())
        if not cleaned:
            return None
        max_len = 48 if info.field_name == "race" else 60
        try:
            return normalize_profile_tag(
                cleaned, max_length=max_len, allow_prefer_not_to_say=True
            )
        except ValueError:
            return None

    def public(self) -> dict[str, Any]:
        """Return the safe LLM view of preferences without sensitive race metadata."""
        return self.model_dump(mode="json", exclude={"race"})

    @field_validator("languages", "hobbies", mode="before")
    @classmethod
    def coerce_tag_list(cls, value: object, info: ValidationInfo) -> list[str]:
        if not isinstance(value, list):
            return []
        max_items = 8 if info.field_name == "languages" else 10
        return normalize_profile_tags(
            [item for item in value if isinstance(item, str)],
            max_items=max_items,
            max_length=32,
            strict=False,
        )


class StudentProfileView(BaseModel):
    """Student profile as seen by the scoring and LLM layers."""
    student_id: str
    university: str
    campus_lat: float | None = None
    campus_lng: float | None = None
    budget_min_sen: int
    budget_max_sen: int
    move_in_date: date
    lease_months: int
    prefs: Prefs = Field(default_factory=Prefs)
    # Untrusted free text: passed to the model as data inside delimiters only.
    bio: str | None = None


class UnitCandidate(BaseModel):
    """Only safe, fact-checkable unit fields. No agent contact data by design."""

    unit_id: str
    property_id: str
    title: str | None = None
    area: str
    rent_sen: int
    deposit_months: int
    available_from: date
    min_lease_months: int
    gender_policy: str
    room_type: str | None = None
    amenities: list[str] = Field(default_factory=list)
    lat: float | None = None
    lng: float | None = None
    commute_km: float | None = None
    commute_minutes: int | None = None
    property_verified: bool = False
    agent_id: str
    agent_name: str | None = None
    agent_agency: str | None = None
    agent_verified: bool = False
    agent_response_time_minutes: int = 120
    photo_count: int = 0

    def public(self) -> dict[str, Any]:
        """Payload handed to the LLM / tools. Contains no contact fields."""
        return self.model_dump(mode="json")


class RoommateCandidate(BaseModel):
    """Safe roommate view. Never includes phone, email or clerk ids."""

    student_id: str
    first_name: str | None = None
    university: str
    budget_min_sen: int
    budget_max_sen: int
    move_in_date: date
    lease_months: int
    prefs: Prefs = Field(default_factory=Prefs)

    def public(self) -> dict[str, Any]:
        """Return the safe, JSON-ready view of this candidate."""
        return self.model_dump(mode="json", exclude={"prefs"}) | {"prefs": self.prefs.public()}


class AgentSummary(BaseModel):
    """Safe agent summary shown on a bundle."""
    name: str | None = None
    agency: str | None = None
    verified: bool = False
    response_time: str | None = None


class LLMBundle(BaseModel):
    """Schema the model must return (validated before anything is persisted)."""

    unit_id: str
    roommate_ids: list[str] = Field(default_factory=list, max_length=2)
    unit_fit: int = Field(ge=0, le=100)
    roommate_fit: int = Field(ge=0, le=100)
    score: int = Field(ge=0, le=100)
    why: str = Field(min_length=1, max_length=320)
    tradeoffs: list[str] = Field(default_factory=list, max_length=4)
    verify_next: list[str] = Field(default_factory=list, max_length=4)
    score_breakdown: dict[str, int] = Field(default_factory=dict)


class LLMOutput(BaseModel):
    """Top-level JSON schema the model must return."""
    bundles: list[LLMBundle] = Field(default_factory=list, max_length=3)
    missing_info: list[str] = Field(default_factory=list, max_length=5)


class Step(BaseModel):
    """One progress step in a match run."""
    label: str
    state: Literal["pending", "running", "done", "skipped", "failed"] = "done"


class BundleResult(BaseModel):
    """One match bundle returned to the student."""
    bundle_id: str
    unit_id: str
    roommate_ids: list[str] = Field(default_factory=list)
    unit_fit: int
    roommate_fit: int
    score: int
    band: Band
    why: str
    tradeoffs: list[str] = Field(default_factory=list)
    verify_next: list[str] = Field(default_factory=list)
    score_breakdown: dict[str, int] = Field(default_factory=dict)
    agent: AgentSummary = Field(default_factory=AgentSummary)


class MatchResult(BaseModel):
    """Result returned by the matching engine and CLI."""
    run_id: str
    status: RunStatus
    fallback: bool
    steps: list[Step] = Field(default_factory=list)
    bundles: list[BundleResult] = Field(default_factory=list)
    missing_info: list[str] = Field(default_factory=list)
