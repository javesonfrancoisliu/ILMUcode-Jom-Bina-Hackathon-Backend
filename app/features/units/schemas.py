from datetime import date, datetime
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.shared import GenderPolicy, UnitStatus


class PhotoCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    url: str = Field(min_length=1, max_length=500)
    position: int = Field(ge=1)

    @field_validator("url")
    @classmethod
    def validate_http_url(cls, value: str) -> str:
        parsed = urlsplit(value)
        if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
            raise ValueError("Photo url must use http or https scheme with host.")
        return value


class PhotoOut(BaseModel):
    id: UUID
    unit_id: UUID
    url: str
    position: int


class PublicAgentSummary(BaseModel):
    name: str
    verified: bool


class PublicPropertyOut(BaseModel):
    id: UUID
    name: str
    area: str
    lat: float
    lng: float
    verified: bool


class PublicUnitSummary(BaseModel):
    id: UUID
    property_id: UUID
    title: str
    rent_sen: int
    deposit_months: int
    available_from: date
    min_lease_months: int
    gender_policy: GenderPolicy
    status: UnitStatus
    amenities: dict[str, object]
    created_at: datetime
    property: PublicPropertyOut
    photos: list[PhotoOut]
    agent: PublicAgentSummary


class PublicUnitDetail(PublicUnitSummary):
    pass


class PropertyCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=160)
    area: str = Field(min_length=1, max_length=120)
    address_private: str = Field(min_length=1, max_length=255)
    lat: float = Field(ge=-90.0, le=90.0)
    lng: float = Field(ge=-180.0, le=180.0)


class PropertyOut(BaseModel):
    id: UUID
    agent_id: UUID
    name: str
    area: str
    address_private: str
    lat: float
    lng: float
    verified: bool
    created_at: datetime


class UnitCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    property_id: UUID
    title: str = Field(min_length=1, max_length=160)
    rent_sen: int = Field(gt=0)
    deposit_months: int = Field(default=2, ge=0)
    available_from: date
    min_lease_months: int = Field(default=6, ge=1)
    gender_policy: GenderPolicy
    amenities: dict[str, object] = Field(default_factory=dict)


class UnitUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    title: str | None = Field(default=None, min_length=1, max_length=160)
    rent_sen: int | None = Field(default=None, gt=0)
    deposit_months: int | None = Field(default=None, ge=0)
    available_from: date | None = None
    min_lease_months: int | None = Field(default=None, ge=1)
    gender_policy: GenderPolicy | None = None
    amenities: dict[str, object] | None = None

    @model_validator(mode="after")
    def reject_explicit_nulls(self) -> "UnitUpdate":
        for field_name in self.model_fields_set:
            if getattr(self, field_name) is None:
                raise ValueError(f"{field_name} cannot be null")
        return self


class UnitOut(BaseModel):
    id: UUID
    property_id: UUID
    title: str
    rent_sen: int
    deposit_months: int
    available_from: date
    min_lease_months: int
    gender_policy: GenderPolicy
    status: UnitStatus
    amenities: dict[str, object]
    photos: list[PhotoOut]
    created_at: datetime


class AgentUnitOut(UnitOut):
    property_name: str
    area: str


class AgentDashboardOut(BaseModel):
    published_count: int
    draft_count: int
    listing_limit: int
