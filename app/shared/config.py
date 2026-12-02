import json
from functools import lru_cache
from typing import Annotated

from pydantic import field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: str = "local"
    database_url: str = "postgresql+asyncpg://rentaja:rentaja@localhost:5432/rentaja"
    clerk_jwks_url: str = ""
    clerk_issuer: str = ""
    cors_origins: Annotated[list[str], NoDecode] = ["http://localhost:3000"]
    free_listing_limit: int = 5

    @field_validator("cors_origins", mode="before")
    @classmethod
    def parse_cors_origins(cls, value: object) -> list[str]:
        if isinstance(value, list):
            return [str(item).strip() for item in value if str(item).strip()]
        if isinstance(value, str):
            raw = value.strip()
            if not raw:
                return []
            if raw.startswith(("[", "{")):
                parsed = json.loads(raw)
                if not isinstance(parsed, list):
                    raise ValueError("Invalid cors_origins JSON array")
                return [str(item).strip() for item in parsed if str(item).strip()]
            return [item.strip() for item in raw.split(",") if item.strip()]
        raise ValueError("Invalid cors_origins value")


@lru_cache
def get_settings() -> Settings:
    return Settings()
