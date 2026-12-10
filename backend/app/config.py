from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    environment: Literal["development", "test", "demo", "production"] = "development"
    database_url: str = "postgresql+psycopg://budget:budget@localhost:5432/student_budget"
    auth_secret: str = Field(default="dev-only-change-me-dev-only-change-me", min_length=32)
    auth_token_ttl_days: int = 30
    demo_mode: bool = False
    allowed_origins: str = "http://localhost:3000"

    # Optional integrations; all disabled unless configured (spec section 10).
    llm_api_key: str | None = None
    # AI meal ideas (an AI suggests recipes; the app checks and prices them). Off unless a key
    # is set. GEMINI_API_KEY wins when both are set.
    gemini_api_key: str | None = None
    gemini_model: str = "gemini-3.8-flash"
    anthropic_api_key: str | None = None
    ai_meals_model: str = "claude-opus-5-5"
    usda_api_key: str | None = None
    enable_authorized_housing_feed: bool = False
    solver_timeout_seconds: int = 15
    # Run a job worker thread inside the API process. Unset means on for development and
    # demo, off for test and production (run `python -m app.cli worker` there instead).
    embedded_worker: bool | None = None

    @model_validator(mode="after")
    def _guard_production(self) -> Settings:
        if self.environment == "production":
            if self.demo_mode:
                raise ValueError(
                    "DEMO_MODE=true is not allowed when ENVIRONMENT=production. "
                    "Use ENVIRONMENT=demo for a designated demo deployment."
                )
            if self.auth_secret.startswith("dev-only"):
                raise ValueError("Set a real AUTH_SECRET in production.")
        if self.enable_authorized_housing_feed:
            raise ValueError(
                "ENABLE_AUTHORIZED_HOUSING_FEED requires documented authorization and is not "
                "implemented in this release."
            )
        return self

    @property
    def run_embedded_worker(self) -> bool:
        if self.embedded_worker is not None:
            return self.embedded_worker
        return self.environment in ("development", "demo")

    @property
    def origins(self) -> list[str]:
        return [o.strip() for o in self.allowed_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
