from datetime import date, datetime
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.shared import GenderPolicy, UnitStatus

AmenityTag = Annotated[str, Field(min_length=1, max_length=64)]
PG_INT4_MAX = 2_147_483_647


class PhotoCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    url: str = Field(min_length=1, max_length=500)
    position: int = Field(default=0, ge=0, le=PG_INT4_MAX)

    @field_validator("url")
    @classmethod
    def validate_http_url(cls, value: str) -> str:
        parsed = urlsplit(value)
        if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
            raise ValueError("Photo url must use http or https scheme with host.")
        return value


class PhotoOut(BaseModel):
    id: str
    unit_id: str
    url: str
    position: int


class PublicAgentSummary(BaseModel):
    name: str | None
    verified: bool


class PublicPropertyOut(BaseModel):
    id: str
    public_address: str | None
    area: str
    lat: float | None
    lng: float | None
    verified: bool


class PublicUnitSummary(BaseModel):
    id: str
    property_id: str
    title: str | None
    rent_sen: int
    deposit_months: int
    available_from: date
    min_lease_months: int
    gender_policy: GenderPolicy
    room_type: str | None
    status: UnitStatus
    amenities: list[str]
    created_at: datetime
    property: PublicPropertyOut
    photos: list[PhotoOut]
    agent: PublicAgentSummary


class PublicUnitDetail(PublicUnitSummary):
    pass


class PropertyCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    area: str = Field(min_length=1, max_length=120)
    public_address: str = Field(min_length=1, max_length=255)
    address_private: str = Field(min_length=1, max_length=255)
    lat: float = Field(ge=-90.0, le=90.0)
    lng: float = Field(ge=-180.0, le=180.0)


class PropertyUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    area: str | None = Field(default=None, min_length=1, max_length=120)
    public_address: str | None = Field(default=None, min_length=1, max_length=255)
    address_private: str | None = Field(default=None, min_length=1, max_length=255)
    lat: float | None = Field(default=None, ge=-90.0, le=90.0)
    lng: float | None = Field(default=None, ge=-180.0, le=180.0)

    @model_validator(mode="after")
    def reject_explicit_nulls(self) -> "PropertyUpdate":
        for field_name in self.model_fields_set:
            if getattr(self, field_name) is None:
                raise ValueError(f"{field_name} cannot be null")
        return self


class PropertyOut(BaseModel):
    id: str
    agent_id: str
    area: str
    public_address: str | None
    address_private: str | None
    lat: float | None
    lng: float | None
    verified: bool
    created_at: datetime


class UnitCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    property_id: str = Field(min_length=1, max_length=48)
    title: str = Field(min_length=1, max_length=160)
    rent_sen: int = Field(gt=0, le=PG_INT4_MAX)
    deposit_months: int = Field(default=2, ge=0, le=PG_INT4_MAX)
    available_from: date
    min_lease_months: int = Field(default=12, ge=1, le=PG_INT4_MAX)
    gender_policy: GenderPolicy = "any"
    room_type: str | None = Field(default=None, max_length=32)
    amenities: list[AmenityTag] = Field(default_factory=list, max_length=32)


class UnitUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    title: str | None = Field(default=None, min_length=1, max_length=160)
    rent_sen: int | None = Field(default=None, gt=0, le=PG_INT4_MAX)
    deposit_months: int | None = Field(default=None, ge=0, le=PG_INT4_MAX)
    available_from: date | None = None
    min_lease_months: int | None = Field(default=None, ge=1, le=PG_INT4_MAX)
    gender_policy: GenderPolicy | None = None
    room_type: str | None = Field(default=None, max_length=32)
    amenities: list[AmenityTag] | None = Field(default=None, max_length=32)

    @model_validator(mode="after")
    def reject_explicit_nulls(self) -> "UnitUpdate":
        for field_name in self.model_fields_set:
            if field_name != "room_type" and getattr(self, field_name) is None:
                raise ValueError(f"{field_name} cannot be null")
        return self


class UnitOut(BaseModel):
    id: str
    property_id: str
    title: str | None
    rent_sen: int
    deposit_months: int
    available_from: date
    min_lease_months: int
    gender_policy: GenderPolicy
    room_type: str | None
    status: UnitStatus
    amenities: list[str]
    photos: list[PhotoOut]
    created_at: datetime


class AgentUnitOut(UnitOut):
    public_address: str | None
    area: str


class AgentDashboardOut(BaseModel):
    published_count: int
    draft_count: int
    listing_limit: int


class UnitRoommateOut(BaseModel):
    student_id: str
    first_name: str | None
    university: str
    same_university: bool
    budget_fits_unit: bool
    passes_strict_filters: bool
    score: int
    band: Literal["strong", "good", "stretch"]
    breakdown: dict[str, int]
    budget_min_sen: int
    budget_max_sen: int
    move_in_date: date
    lease_months: int
    nationality: str | None = None
    languages: list[str] = Field(default_factory=list)
    hobbies: list[str] = Field(default_factory=list)
    shared_languages: list[str] = Field(default_factory=list)
    shared_hobbies: list[str] = Field(default_factory=list)
    sleep: str | None = None
    cleanliness: int | None = None
    smoking: bool | None = None
    match_reasons: list[str] = Field(default_factory=list)


class UnitRoommatesOut(BaseModel):
    unit_id: str
    unit_title: str | None
    gender_policy: GenderPolicy
    profile_ready: bool
    missing_fields: list[str] = Field(default_factory=list)
    total_matches: int = 0
    roommates: list[UnitRoommateOut] = Field(default_factory=list)
