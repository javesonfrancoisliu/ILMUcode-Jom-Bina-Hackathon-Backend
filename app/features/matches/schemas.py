from datetime import datetime

from pydantic import BaseModel, Field

from app.services.matching.schemas import Band, BundleResult, RunStatus, Step


class MatchRunRequest(BaseModel):
    force_refresh: bool = False


class MatchRunAccepted(BaseModel):
    run_id: str
    status: RunStatus
    reused: bool = False


class MatchRunOut(BaseModel):
    run_id: str
    status: RunStatus
    fallback: bool = False
    steps: list[Step] = Field(default_factory=list)
    bundles: list[BundleResult] = Field(default_factory=list)
    missing_info: list[str] = Field(default_factory=list)
    error: str | None = None
    latency_ms: int | None = None
    created_at: datetime
    finished_at: datetime | None = None


__all__ = [
    "Band",
    "MatchRunAccepted",
    "MatchRunOut",
    "MatchRunRequest",
]
