"""Application settings, loaded from environment variables (and a local .env file)."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Database
    db_host: str = "localhost"
    db_port: int = 5432
    db_name: str = "series_architect"
    db_user: str = "postgres"
    db_pass: SecretStr = SecretStr("")
    db_pool_min: int = 1
    db_pool_max: int = 5

    # External APIs
    tmdb_token: SecretStr = SecretStr("")

    # Web
    secret_key: SecretStr | None = None
    log_level: str = "INFO"

    # PostHog (optional: analytics stay off when no token is configured)
    posthog_project_token: str | None = None
    posthog_host: str = "https://eu.i.posthog.com"


@lru_cache
def get_settings() -> Settings:
    return Settings()
