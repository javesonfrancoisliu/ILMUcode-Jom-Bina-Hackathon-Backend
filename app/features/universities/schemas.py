"""Response shapes for the public universities directory."""

from pydantic import BaseModel, ConfigDict


class UniversityOut(BaseModel):
    """A university option shown in the student onboarding form."""
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    short_name: str | None = None
    type: str


__all__ = ["UniversityOut"]
