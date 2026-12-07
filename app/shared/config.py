"""Application settings loaded from environment variables and the root .env file."""

import json
from functools import lru_cache
from typing import Annotated

from fastapi import Request
from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


def _normalize_origin_items(items: list[object]) -> list[str]:
    """Validate and clean a list of CORS origins."""
    origins: list[str] = []
    for item in items:
        if not isinstance(item, str):
            raise ValueError("Each CORS origin must be a string")
        cleaned = item.strip()
        if not cleaned:
            continue
        if cleaned == "*":
            raise ValueError("Wildcard CORS origin '*' is not allowed")
        origins.append(cleaned)
    return origins


class Settings(BaseSettings):
    """Application settings loaded from environment variables and .env."""
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", case_sensitive=False)

    app_env: str = "local"
    database_url: str = "postgresql+psycopg://rentaja:rentaja@localhost:5432/rentaja"

    clerk_jwks_url: str = ""
    clerk_issuer: str = ""
    clerk_audience: str = ""

    cors_origins: Annotated[list[str], NoDecode] = ["http://localhost:3000"]

    free_listing_limit: int = Field(default=5, ge=1)
    free_quote_allowance: int = Field(default=10, ge=1)

    ilmu_api_key: str = ""
    ilmu_base_url: str = "https://api.ilmu.ai/v1"
    ilmu_model: str = "ilmu-glm-5.3"

    deepseek_api_key: str = ""
    deepseek_base_url: str = "https://api.deepseek.com"
    deepseek_model: str = "deepseek-chat"

    match_agent_enabled: bool = True
    match_timeout_seconds: int = 45
    match_max_tool_calls: int = 6
    match_top_units: int = 8
    match_top_roommates: int = 12
    match_max_bundles: int = 3
    match_reuse_hours: int = Field(default=24, ge=0)

    chat_timeout_seconds: int = 30
    chat_max_tool_calls: int = 3
    chat_max_history: int = 12
    chat_max_reply_chars: int = 800
    chat_max_messages_per_session: int = 50
    chat_max_tokens: int = Field(default=900, ge=256)

    contact_requests_enabled: bool = True
    daily_contact_limit: int = Field(default=10, ge=1)

    resend_api_key: str = ""
    notification_from_email: str = "RentAja <notifications@rentaja.app>"

    nominatim_base_url: str = "https://nominatim.openstreetmap.org"
    nominatim_user_agent: str = "RentAja/1.0 (+https://rentaja-web.vercel.app)"
    nominatim_timeout_seconds: float = Field(default=5.0, ge=1.0, le=30.0)
    nominatim_min_interval_seconds: float = Field(default=1.0, ge=0.0, le=10.0)
    photon_base_url: str = "https://photon.komoot.io"
    geocode_stale_ttl_seconds: float = Field(default=86400.0, ge=60.0)
    seed_image_base_url: str = "https://rentaja-web.vercel.app/seed"

    @field_validator("cors_origins", mode="before")
    @classmethod
    def parse_cors_origins(cls, value: object) -> list[str]:
        """Parse a JSON array or comma-separated CORS origin list."""
        if isinstance(value, list):
            return _normalize_origin_items(value)
        if isinstance(value, str):
            raw = value.strip()
            if not raw:
                return []
            if raw.startswith(("[", "{")):
                parsed = json.loads(raw)
                if not isinstance(parsed, list):
                    raise ValueError("Invalid cors_origins JSON array")
                return _normalize_origin_items(parsed)
            return _normalize_origin_items([part for part in raw.split(",")])
        raise ValueError("Invalid cors_origins value")

    @property
    def llm_enabled(self) -> bool:
        """Return whether an LLM provider is enabled and configured."""
        return self.match_agent_enabled and (
            bool(self.ilmu_api_key.strip()) or bool(self.deepseek_api_key.strip())
        )


@lru_cache
def get_settings() -> Settings:
    """Return the cached application settings."""
    return Settings()


def get_app_settings(request: Request) -> Settings:
    """Return settings from app state or the cached defaults."""
    state_settings = getattr(request.app.state, "settings", None)
    if isinstance(state_settings, Settings):
        return state_settings
    return get_settings()
