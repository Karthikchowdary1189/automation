"""
config.py — Application configuration loaded from environment variables.

All settings have sensible defaults so the app starts without a .env file
during local testing; production must supply PSEUDOGRAM_API_KEY.
"""
from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field


class Settings(BaseSettings):
    # ── PseudoGram Mock API ──────────────────────────────────────────────────
    pseudogram_api_key: str = Field("", alias="PSEUDOGRAM_API_KEY")
    pseudogram_base_url: str = Field(
        "https://pseudogram-api.onrender.com", alias="PSEUDOGRAM_BASE_URL"
    )

    # ── Database ─────────────────────────────────────────────────────────────
    database_url: str = Field("sqlite+aiosqlite:///./linkplease.db", alias="DATABASE_URL")

    # ── Security ─────────────────────────────────────────────────────────────
    # Set to "false" in local dev to skip HMAC verification
    verify_signature: bool = Field(True, alias="VERIFY_SIGNATURE")

    # ── Worker tuning ────────────────────────────────────────────────────────
    dm_worker_interval: float = Field(1.0, alias="DM_WORKER_INTERVAL")
    reconciliation_worker_interval: float = Field(5.0, alias="RECONCILIATION_WORKER_INTERVAL")
    dm_max_attempts: int = Field(5, alias="DM_MAX_ATTEMPTS")

    # ── Rate limiting ────────────────────────────────────────────────────────
    rate_limit_requests: int = Field(10, alias="RATE_LIMIT_REQUESTS")
    rate_limit_window: int = Field(60, alias="RATE_LIMIT_WINDOW")

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


# Singleton — imported everywhere
settings = Settings()
