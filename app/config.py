"""Typed application settings loaded from environment / .env."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Database
    database_url: str = "postgresql+psycopg://rentaja:rentaja@localhost:5432/rentaja"

    # DeepSeek (OpenAI-compatible)
    deepseek_api_key: str = ""
    deepseek_base_url: str = "https://api.deepseek.com"
    deepseek_model: str = "deepseek-chat"

    # Matching agent
    match_agent_enabled: bool = True
    match_timeout_seconds: int = 45
    match_max_tool_calls: int = 6
    match_top_units: int = 8
    match_top_roommates: int = 12
    match_max_bundles: int = 3

    # Feature switches
    contact_requests_enabled: bool = True

    cors_origins: str = "http://localhost:3000"

    @property
    def llm_enabled(self) -> bool:
        """True only when the kill switch is on AND a key is configured."""
        return self.match_agent_enabled and bool(self.deepseek_api_key.strip())


@lru_cache
def get_settings() -> Settings:
    return Settings()
