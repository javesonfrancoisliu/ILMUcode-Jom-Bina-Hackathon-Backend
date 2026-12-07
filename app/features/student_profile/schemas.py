"""Request and response shapes for the student profile."""

from datetime import date, datetime
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.shared import normalize_profile_tag, normalize_profile_tags


class StudentPrefsUpdate(BaseModel):
    """Typed preference fields accepted inside student profile updates."""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    amenities: list[Annotated[str, Field(max_length=40)]] | None = Field(
        default=None, max_length=20
    )
    commute_max_minutes: int | None = Field(default=None, ge=1, le=240)
    gender: Literal["female", "male", "any"] | None = None
    roommate_gender: Literal["female", "male", "any"] | None = None
    sleep: Literal["early", "flexible", "late", "early_bird", "night_owl"] | None = None
    cleanliness: int | None = Field(default=None, ge=1, le=5)
    smoking: bool | None = None
    guests: Literal["rarely", "sometimes", "often"] | None = None
    room_type: Literal["single", "master", "sharing", "middle", "shared", "any"] | None = (
        None
    )
    nationality: str | None = Field(default=None, max_length=60)
    race: str | None = Field(default=None, max_length=48)
    languages: list[Annotated[str, Field(max_length=32)]] | None = Field(
        default=None, max_length=8
    )
    hobbies: list[Annotated[str, Field(max_length=32)]] | None = Field(
        default=None, max_length=10
    )

    @field_validator("nationality")
    @classmethod
    def normalize_nationality(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = " ".join(value.split())
        if not cleaned:
            return None
        return normalize_profile_tag(
            cleaned, max_length=60, allow_prefer_not_to_say=True
        )

    @field_validator("race")
    @classmethod
    def normalize_race(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = " ".join(value.split())
        if not cleaned:
            return None
        return normalize_profile_tag(
            cleaned, max_length=48, allow_prefer_not_to_say=True
        )

    @field_validator("languages")
    @classmethod
    def normalize_languages(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        return normalize_profile_tags(value, max_items=8, max_length=32, strict=True)

    @field_validator("hobbies")
    @classmethod
    def normalize_hobbies(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        return normalize_profile_tags(value, max_items=10, max_length=32, strict=True)


class StudentProfileOut(BaseModel):
    """Student profile returned by the API."""
    model_config = ConfigDict(from_attributes=True)

    user_id: str
    full_name: str | None = None
    university: str | None = None
    budget_min: int | None = None
    budget_max: int | None = None
    move_in_date: date | None = None
    lease_months: int | None = None
    matchable: bool
    phone: str | None = None
    bio: str | None = None
    prefs: dict[str, Any]
    updated_at: datetime


class StudentProfileUpdate(BaseModel):
    """Partial update payload for the student profile."""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    full_name: str | None = Field(default=None, max_length=120)
    university: str | None = Field(default=None, max_length=120)
    budget_min: int | None = Field(default=None, ge=0, le=2_147_483_647)
    budget_max: int | None = Field(default=None, ge=0, le=2_147_483_647)
    move_in_date: date | None = None
    lease_months: int | None = Field(default=None, ge=1, le=120)
    matchable: bool | None = None
    phone: str | None = Field(default=None, max_length=32)
    bio: str | None = Field(default=None, max_length=2000)
    prefs: StudentPrefsUpdate | None = None

    @field_validator("matchable")
    @classmethod
    def reject_explicit_null_matchable(cls, value: bool | None) -> bool:
        """Reject explicit null for non-nullable matchable."""
        if value is None:
            raise ValueError("matchable cannot be null")
        return value

    @model_validator(mode="after")
    def check_budget_range(self) -> Self:
        """Validate that the budget minimum does not exceed the maximum."""
        if (
            self.budget_min is not None
            and self.budget_max is not None
            and self.budget_min > self.budget_max
        ):
            raise ValueError("budget_min must be less than or equal to budget_max")
        return self


class StudentVisibilityUpdate(BaseModel):
    """Payload for toggling whether the student is matchable."""
    matchable: bool


__all__ = [
    "StudentPrefsUpdate",
    "StudentProfileOut",
    "StudentProfileUpdate",
    "StudentVisibilityUpdate",
]
